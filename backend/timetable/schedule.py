"""Train schedules and the date arithmetic that turns them into a Trip.

This is where the classic bugs live (midnight, multi-day trains, the wrong run
date), so it is pure Python and fully tested. Person 1 fills TrainSchedule from
RailPull/NTES; Person 3 calls resolve_connection() in POST /trips.

NTES day semantics (from RailPull's README): a stop's `day` is the day the
train LEAVES that stop (1 = the start date). A train arriving 23:55 and leaving
00:05 arrived on the PREVIOUS day. For the final stop (no departure) `day` is
the arrival day.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from backend.core.timeutil import IST, ist_epoch


def _mins(hhmm: Optional[str]) -> Optional[int]:
    if not hhmm or ":" not in str(hhmm):
        return None
    h, m = str(hhmm).strip().split(":")[:2]
    return int(h) * 60 + int(m)


@dataclass
class Stop:
    code: str
    seq: int
    day: int                    # NTES/RailPull day (1-based): day the train LEAVES this stop
    arr: Optional[str] = None   # "HH:MM" IST; None/"" at the origin
    dep: Optional[str] = None   # "HH:MM" IST; None/"" at the destination
    halt_min: Optional[float] = None
    distance_km: Optional[float] = None
    name: str = ""

    @property
    def arr_day_offset(self) -> Optional[int]:
        """0-based day offset of the ARRIVAL from the start date."""
        a, d = _mins(self.arr), _mins(self.dep)
        if a is None:
            return None
        if d is None:                     # final stop: day is the arrival day
            return self.day - 1
        return self.day - 1 - (1 if a > d else 0)   # arrived before midnight, left after

    @property
    def dep_day_offset(self) -> Optional[int]:
        return None if _mins(self.dep) is None else self.day - 1


@dataclass
class TrainSchedule:
    number: str
    name: str = ""
    type_code: str = ""
    type_label: str = ""
    run_dates: list = field(default_factory=list)   # ISO start dates (RailPull run_dates); [] = unknown
    weekdays: list = field(default_factory=list)    # 7 bools, Mon..Sun, for the START date; [] = unknown
    stops: list = field(default_factory=list)       # list[Stop] in route order
    source: str = "corridor"                        # "corridor" | "ntes_lookup"
    version: int = 0                                # monotonically increasing (e.g. crawl epoch)
    fetched_at: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "TrainSchedule":
        d = dict(d)
        d["stops"] = [s if isinstance(s, Stop) else Stop(**s) for s in d.get("stops", [])]
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    @classmethod
    def from_railpull(cls, rec: dict, fetched_at: int = 0, version: int = 0,
                      source: str = "corridor") -> "TrainSchedule":
        """From one line of RailPull's schedules.jsonl."""
        stops = []
        for st in rec.get("stops", []):
            stops.append(Stop(code=st.get("code", ""), seq=int(st.get("seq") or 0),
                              day=int(st.get("day") or 1), arr=st.get("arr") or None,
                              dep=st.get("dep") or None, name=st.get("name", ""),
                              halt_min=_num(st.get("halt_min")), distance_km=_num(st.get("distance_km"))))
        return cls(number=str(rec.get("number")), name=rec.get("name", ""), type_code=rec.get("type", ""),
                   type_label=rec.get("type_label", ""), run_dates=list(rec.get("run_dates", [])),
                   stops=stops, source=source, version=version, fetched_at=fetched_at)

    # ------------------------------------------------------------------ queries
    def stop_at(self, code: str) -> Optional[Stop]:
        for s in self.stops:
            if s.code == code:
                return s
        return None

    def runs_on(self, start_date: str) -> Optional[bool]:
        """True/False if we know; None if run dates are unknown or the date is
        outside the ~10-week window NTES publishes."""
        if not self.run_dates:
            if len(self.weekdays) == 7:
                return bool(self.weekdays[date.fromisoformat(start_date).weekday()])
            return None
        if start_date in self.run_dates:
            return True
        if start_date < min(self.run_dates) or start_date > max(self.run_dates):
            return None
        return False

    def arr_epoch(self, code: str, start_date: str) -> Optional[int]:
        s = self.stop_at(code)
        if s is None or s.arr_day_offset is None:
            return None
        return ist_epoch(start_date, s.arr, s.arr_day_offset)

    def dep_epoch(self, code: str, start_date: str) -> Optional[int]:
        s = self.stop_at(code)
        if s is None or s.dep_day_offset is None:
            return None
        return ist_epoch(start_date, s.dep, s.dep_day_offset)

    def validate(self) -> list[str]:
        """Return a list of problems (empty = OK). Times must never run backwards."""
        problems, last, last_code = [], None, None
        start = "2026-01-05"   # any date: we only compare relative times
        for s in self.stops:
            for kind, t in (("arr", self.arr_epoch(s.code, start)), ("dep", self.dep_epoch(s.code, start))):
                if t is None:
                    continue
                if last is not None and t < last:
                    problems.append(f"{self.number}: {kind} at {s.code} is before previous event at {last_code}")
                last, last_code = t, s.code
        if self.stops and self.stops[0].dep is None:
            problems.append(f"{self.number}: origin has no departure time")
        return problems


def _num(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


# ====================================================================== resolver
@dataclass
class ConnectionOption:
    interchange: str
    leg1_sched_arr: int
    leg2_sched_dep: int
    leg2_start_date: str
    buffer_min: float
    leg1_runs: Optional[bool]
    leg2_runs: Optional[bool]
    warnings: list = field(default_factory=list)


class ConnectionError_(ValueError):
    """User-facing problem with the requested connection."""


def resolve_connection(leg1: TrainSchedule, leg2: TrainSchedule, leg1_start_date: str,
                       interchange: Optional[str] = None, max_gap_h: float = 24.0,
                       min_gap_min: float = 0.0) -> list[ConnectionOption]:
    """All valid places to change from leg1 to leg2, best (shortest wait) first.

    * leg1 must ARRIVE at the station (not its origin), leg2 must DEPART from it
      (not its destination).
    * leg2's own start date is found by search: the run of leg2 that departs the
      interchange after leg1 arrives (within max_gap_h), preferring dates it
      actually runs on. This handles overnight and multi-day trains.
    Raises ConnectionError_ with a clear message when nothing fits.
    """
    leg1_runs = leg1.runs_on(leg1_start_date)
    if leg1_runs is False:
        raise ConnectionError_(f"Train {leg1.number} does not start on {leg1_start_date}")
    l1_codes = [s.code for s in leg1.stops[1:] if s.arr_day_offset is not None]
    l2_codes = {s.code for s in leg2.stops[:-1] if s.dep_day_offset is not None}
    common = [c for c in l1_codes if c in l2_codes]
    if interchange:
        if interchange not in common:
            raise ConnectionError_(f"Trains {leg1.number} and {leg2.number} don't connect at {interchange}"
                                   + (f"; they meet at {', '.join(common)}" if common else ""))
        common = [interchange]
    if not common:
        raise ConnectionError_(f"Trains {leg1.number} and {leg2.number} have no station where you could change")

    out: list[ConnectionOption] = []
    for code in common:
        a1 = leg1.arr_epoch(code, leg1_start_date)
        s2 = leg2.stop_at(code)
        arr_date = datetime.fromtimestamp(a1, tz=IST).date()
        best = None
        for k in range(-1, 3):   # leg-2 start dates around the arrival date
            start2 = (arr_date - timedelta(days=s2.dep_day_offset) + timedelta(days=k)).isoformat()
            d2 = leg2.dep_epoch(code, start2)
            gap = (d2 - a1) / 60.0
            if gap < min_gap_min or gap > max_gap_h * 60:
                continue
            runs = leg2.runs_on(start2)
            if runs is False:
                continue
            cand = (gap, start2, d2, runs)
            if best is None or cand[0] < best[0]:
                best = cand
        if best is None:
            continue
        gap, start2, d2, runs2 = best
        warn = []
        if leg1_runs is None:
            warn.append(f"Couldn't confirm that {leg1.number} runs on {leg1_start_date}")
        if runs2 is None:
            warn.append(f"Couldn't confirm that {leg2.number} runs on {start2}")
        out.append(ConnectionOption(code, a1, d2, start2, round(gap, 1), leg1_runs, runs2, warn))
    if not out:
        raise ConnectionError_(f"No run of {leg2.number} leaves within {max_gap_h:.0f} h after "
                               f"{leg1.number} arrives at {', '.join(common)}")
    out.sort(key=lambda o: o.buffer_min)
    return out
