"""Calibrate the DELAY forecasts from logged station boards - no passengers needed.

Person 3 logs every board poll (StationBoard.to_dict(), one JSON per line) to
S3. For every train run seen at a station we know, at the end, roughly when it
really arrived. We then replay what the engine would have forecast at each
poll and score it:

  coverage80  share of true arrivals inside the predicted 10-90 % band (want ~0.80)
  pit         histogram of predicted CDF at the true value (flat = calibrated;
              U-shape = too confident; hump = too cautious)
  pinball     proper scoring loss for the 10/50/90 % quantiles (lower = better)
  mae / bias  of the median forecast
split by horizon (minutes to arrival) and by data trust (FRESH/AGING/STALE).

fit_propagation() grid-searches the uncertainty parameters in config.py
(diffusion, blind penalty, skew, observation noise) to minimise pinball loss,
and reports the coverage it reaches. Paste the suggested values into config.

Ground truth: an explicit actual arrival / has_arrived reading if the provider
gives one; otherwise the delay reported by the last reading taken within
[-15, +5] min of the arrival it implies (NTES's own estimate at the doorstep).
The second is a proxy and is labelled as such in the report.
"""
from __future__ import annotations

import copy
import itertools
import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional

from backend.core.config import EngineConfig
from backend.core.models import StationBoard, TrainHistory, TrainObservation
from backend.core.observations import LEG1, ingest
from backend.core.propagation import project_leg1

Q = (0.1, 0.5, 0.9)


@dataclass
class Run:
    train_no: str
    station: str
    sched_arr: int
    boards: list                       # StationBoards in this run's time window (time order)
    actual_delay: Optional[float] = None
    truth: str = ""                    # "actual" | "proxy"
    polls: list = field(default_factory=list)   # [(fetched_at, ok, this train's reading or None)]


def load_boards(lines: Iterable[str]) -> list[StationBoard]:
    out = []
    for ln in lines:
        ln = ln.strip()
        if ln:
            out.append(StationBoard.from_dict(json.loads(ln)))
    out.sort(key=lambda b: b.fetched_at)
    return out


def extract_runs(boards: list[StationBoard]) -> list[Run]:
    """Group readings into (train, station, scheduled arrival) runs and find the truth."""
    runs: dict = {}
    for b in boards:
        for o in b.observations if b.ok else []:
            if o.sched_arr is None:
                continue
            key = (o.train_no, b.station_code, o.sched_arr)
            runs.setdefault(key, Run(o.train_no, b.station_code, o.sched_arr, []))
    by_station: dict = defaultdict(list)
    for b in boards:
        by_station[b.station_code].append(b)          # boards are time-sorted
    import bisect
    for key, run in runs.items():
        # Only boards that can matter for this run: from 8 h before the scheduled
        # arrival (widest board window) to 13 h after it (12 h junk limit + slack).
        sb = by_station[run.station]
        times = [b.fetched_at for b in sb]
        lo = bisect.bisect_left(times, run.sched_arr - 8 * 3600)
        hi = bisect.bisect_right(times, run.sched_arr + 13 * 3600)
        run.boards = sb[lo:hi]
        for b in run.boards:
            o = b.for_train(run.train_no, run.sched_arr) if b.ok else None
            run.polls.append((b.fetched_at, b.ok, o))
        readings = [o for b in run.boards if b.ok for o in b.observations
                    if o.train_no == run.train_no and o.sched_arr == run.sched_arr]
        actual = [o for o in readings if o.has_arrived is True]
        if actual:
            o = actual[0]
            if o.actual_arr:
                run.actual_delay, run.truth = (o.actual_arr - run.sched_arr) / 60.0, "actual"
            elif o.delay_arr_min is not None:
                run.actual_delay, run.truth = o.delay_arr_min, "actual"
            continue
        near = [o for o in readings if o.delay_arr_min is not None and
                -15 * 60 <= o.observed_at - (run.sched_arr + o.delay_arr_min * 60) <= 5 * 60]
        if near:
            run.actual_delay, run.truth = near[-1].delay_arr_min, "proxy"
    return [r for r in runs.values() if r.actual_delay is not None]


@dataclass
class Score:
    n: int = 0
    covered: int = 0
    pinball: float = 0.0
    abs_err: float = 0.0
    err: float = 0.0
    pit: list = field(default_factory=lambda: [0] * 10)

    def add(self, qs, cdf_at_truth, truth):
        self.n += 1
        self.covered += qs[0] <= truth <= qs[2]
        for q, v in zip(Q, qs):
            self.pinball += max(q * (truth - v), (q - 1) * (truth - v))
        self.abs_err += abs(qs[1] - truth)
        self.err += qs[1] - truth
        self.pit[min(9, int(cdf_at_truth * 10))] += 1

    def summary(self) -> dict:
        if not self.n:
            return {"n": 0}
        return {"n": self.n, "coverage80": round(self.covered / self.n, 3),
                "pinball": round(self.pinball / self.n / len(Q), 3),
                "mae_median": round(self.abs_err / self.n, 2), "bias_median": round(self.err / self.n, 2),
                "pit": [round(c / self.n, 3) for c in self.pit]}


def _bucket(h: float) -> str:
    return "0-30" if h < 30 else "30-60" if h < 60 else "60-120" if h < 120 else "120+"


def evaluate(runs: list[Run], cfg: EngineConfig, min_lead_min: float = 1.0) -> dict:
    total, by_h, by_t = Score(), defaultdict(Score), defaultdict(Score)
    for run in runs:
        h = TrainHistory(train_no=run.train_no, station_code=run.station)
        actual_t = run.sched_arr + run.actual_delay * 60
        for t, ok, o in run.polls:
            if t > actual_t - min_lead_min * 60:
                break
            if o is not None:   # only polls that list the train change its history
                h = ingest(h, StationBoard(run.station, t, ok, [o]), LEG1, cfg, expected_sched=run.sched_arr)
            if not h.points:
                continue        # a forecast is still made at EVERY poll, including blind ones
            p = project_leg1(h, run.train_no, run.sched_arr, t, None, cfg)
            if p.fixed_delay is not None:
                continue
            qs = [p.q(q) for q in Q]
            c = p.dist.cdf(run.actual_delay)
            horizon = (actual_t - t) / 60.0
            for sc in (total, by_h[_bucket(horizon)], by_t[p.trust.value]):
                sc.add(qs, c, run.actual_delay)
    return {"overall": total.summary(),
            "by_horizon_min": {k: v.summary() for k, v in sorted(by_h.items())},
            "by_trust": {k: v.summary() for k, v in sorted(by_t.items())},
            "runs": len(runs), "truth": {t: sum(r.truth == t for r in runs) for t in ("actual", "proxy")}}


DEFAULT_GRID = {
    "diffusion_min2_per_min": [0.1, 0.25, 0.5, 1.0, 2.0],
    "blind_k": [0.1, 0.25, 0.5],
    "right_skew": [1.0, 1.3, 1.6, 2.0],
    "obs_sd_min": [1.0, 2.0, 4.0],
}


def fit_propagation(runs: list[Run], base: EngineConfig | None = None, grid: dict | None = None) -> dict:
    """Grid search over propagation uncertainty parameters, minimising pinball loss."""
    base = base or EngineConfig()
    grid = grid or DEFAULT_GRID
    keys = list(grid)
    best = None
    for values in itertools.product(*(grid[k] for k in keys)):
        cfg = copy.deepcopy(base)
        for k, v in zip(keys, values):
            setattr(cfg.propagation, k, v)
        rep = evaluate(runs, cfg)["overall"]
        if not rep.get("n"):
            continue
        cand = (rep["pinball"], abs(rep["coverage80"] - 0.8), dict(zip(keys, values)), rep)
        if best is None or cand[:2] < best[:2]:
            best = cand
    if best is None:
        return {"error": "no scorable forecasts"}
    return {"best_params": best[2], "score": best[3],
            "config_snippet": {"propagation": best[2]}}
