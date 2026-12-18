"""The calibration tools must recover a KNOWN truth from synthetic logs before we
trust them on real NTES logs."""
import random

from backend.calibration.connection_eval import score
from backend.calibration.delay_eval import evaluate, extract_runs, fit_propagation, load_boards
from backend.core.config import EngineConfig
from backend.core.models import StationBoard, TrainObservation
from tests.helpers import T0, M


def synth_boards(q_true=1.0, n_runs=80, seed=7, drop=0.2):
    """Delay = random walk with variance q_true per minute; patchy 5-min polls."""
    rng = random.Random(seed)
    boards = {}
    for k in range(n_runs):
        no = f"{40000 + k}"
        sched = T0 + (200 + 7 * k) * M
        d = rng.uniform(0, 30)
        t = sched - 180 * M
        while True:
            arrival = sched + d * 60
            if t >= arrival:
                o = TrainObservation(train_no=no, station_code="CNB", observed_at=int(t), received_at=int(t),
                                     sched_arr=sched, delay_arr_min=round(d, 1), has_arrived=True,
                                     actual_arr=int(arrival))
                boards.setdefault(int(t), []).append(o)
                break
            if rng.random() > drop:
                o = TrainObservation(train_no=no, station_code="CNB", observed_at=int(t), received_at=int(t),
                                     sched_arr=sched, delay_arr_min=round(d + rng.gauss(0, 1.0), 1),
                                     has_arrived=False)
                boards.setdefault(int(t), []).append(o)
            d += rng.gauss(0, (q_true * 5) ** 0.5)
            t += 5 * M
    times = sorted(set(list(boards) + [T0 + i * 5 * M for i in range(0, 1400)]))
    return [StationBoard(station_code="CNB", fetched_at=t, ok=True, observations=boards.get(t, []))
            for t in times]


def test_fit_recovers_known_diffusion_and_reaches_nominal_coverage():
    boards = synth_boards(q_true=1.0)
    lines = [__import__("json").dumps(b.to_dict()) for b in boards]
    runs = extract_runs(load_boards(lines))
    assert len(runs) == 80 and all(r.truth == "actual" for r in runs)
    grid = {"diffusion_min2_per_min": [0.1, 0.25, 0.5, 1.0, 2.0, 4.0], "blind_k": [0.25],
            "right_skew": [1.0], "obs_sd_min": [1.0]}
    fit = fit_propagation(runs, grid=grid)
    assert fit["best_params"]["diffusion_min2_per_min"] in (0.5, 1.0, 2.0)
    assert 0.72 <= fit["score"]["coverage80"] <= 0.88
    # a badly over-confident setting must be visibly mis-calibrated
    cfg = EngineConfig()
    cfg.propagation.diffusion_min2_per_min, cfg.propagation.right_skew = 0.1, 1.0
    cfg.propagation.obs_sd_min = 1.0
    bad = evaluate(runs, cfg)["overall"]
    assert bad["coverage80"] < 0.65 and bad["pit"][0] + bad["pit"][-1] > 0.3   # U-shaped PIT


def test_proxy_truth_when_no_arrival_flag():
    o1 = TrainObservation(train_no="40001", station_code="CNB", observed_at=T0, received_at=T0,
                          sched_arr=T0 + 60 * M, delay_arr_min=20)
    o2 = TrainObservation(train_no="40001", station_code="CNB", observed_at=T0 + 70 * M,
                          received_at=T0 + 70 * M, sched_arr=T0 + 60 * M, delay_arr_min=22)
    runs = extract_runs([StationBoard("CNB", T0, True, [o1]), StationBoard("CNB", T0 + 70 * M, True, [o2])])
    assert runs[0].actual_delay == 22 and runs[0].truth == "proxy"


def test_connection_scoring():
    perfect = [{"p_miss": 1.0, "missed": True}, {"p_miss": 0.0, "missed": False}] * 10
    assert score(perfect)["brier"] == 0 and score(perfect)["brier_skill"] == 1
    coin = [{"p_miss": 0.5, "missed": i % 2 == 0} for i in range(100)]
    s = score(coin)
    assert s["brier"] == 0.25 and s["brier_skill"] == 0
    assert s["reliability"][0]["observed_rate"] == 0.5
