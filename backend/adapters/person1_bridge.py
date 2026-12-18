"""The ONE conversion boundary between Person 1's timetable/provider types and
the engine's contracts (backend/core/models.py stays canonical, unchanged).

    Person 1                         ->  Engine (Person 2)
    list[DelayReading] (ISO strings)  ->  StationBoard + TrainObservation (epoch s)
    FallbackOption (dep_at_src, ...)  ->  FallbackOption (sched_dep, type_code, ...)  [candidates]
    ExceptionsResult                  ->  (cancelled_on_date, note) for apply_exception_check
    TrainMeta / TrainStop (abs. min)  ->  TrainSchedule / Stop  (resolve_connection)
    StationTier                       ->  StationProfile (station-level transfer estimate)

Duck-typed: accepts Person 1's frozen dataclasses OR their to_dict() dicts, so
this module never imports his code (no circular imports, no competing model
registry). Every lossy or suspicious conversion leaves a structured warning.

Known gaps in Person 1's types that this boundary cannot fill (see README):
  * DelayReading has no cancellation flags  -> cancel flags stay None (unknown);
    use NTESClientBoardProvider or exceptions() for cancellations.
  * get_station_board() returns [] for BOTH "failed" and "empty"   -> treated as
    a failed poll unless the caller passes call_succeeded=True.
  * one delay_min for arrival AND departure -> split using exp_*/sched_* when present.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Iterable, Optional

from backend.core.config import DEFAULT_CONFIG, EngineConfig
from backend.core.models import FallbackOption, StationBoard, TrainObservation
from backend.core.timeutil import IST
from backend.core.transfer import StationProfile, StationRegistry
from backend.timetable.schedule import Stop, TrainSchedule

JUNK_DELAY_MIN = 720
MIN_DELAY_MIN = -120
FUTURE_TOLERANCE_S = 120     # observed_at may exceed received_at by at most this (clock jitter)
DAY = 86400
TIER_TO_NSG = {"A": "NSG1", "B": "NSG2", "C": "NSG4"}


def _g(obj: Any, name: str, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def iso_to_epoch(s: Optional[str]) -> Optional[int]:
    """ISO-8601 with an explicit offset -> epoch seconds. A naive timestamp is a
    contract violation (a silent 5 h 30 min error waiting to happen): ValueError."""
    if s is None or str(s).strip() == "":
        return None
    dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError(f"naive timestamp {s!r}: an explicit timezone offset is required")
    return int(dt.timestamp())


def delay_value(v) -> tuple[Optional[float], Optional[str]]:
    """Person 1's delay_min may be a number OR (because of his parser) an NTES
    string like "01:25". Never crash: (minutes or None, warning code or None).
    "57:18" is 3,438 min -> rejected as JUNK_DELAY, not read as 57."""
    import math
    from backend.providers.ntes_parse import parse_delay_text
    if v is None:
        return None, None
    if isinstance(v, bool):
        return None, "UNREADABLE_DELAY"
    if isinstance(v, (int, float)):
        x = float(v)
        if not math.isfinite(x):
            return None, "UNREADABLE_DELAY"
    elif isinstance(v, str):
        x, code = parse_delay_text(v)
        if x is None:
            return None, code
    else:
        return None, "UNREADABLE_DELAY"
    if not (MIN_DELAY_MIN <= x <= JUNK_DELAY_MIN):
        return None, "JUNK_DELAY"
    return x, None


def parse_delay_value(v) -> tuple[Optional[float], Optional[str]]:
    """Person 1's delay_min should be an int. Strings (his parser's input leaking
    through, e.g. "01:25") are parsed with the SHARED NTES parser - "01:25" is 85,
    never 1 - and flagged. Never raises."""
    from backend.providers.ntes_parse import parse_delay_text
    if v is None:
        return None, None
    if isinstance(v, bool):
        return None, "DELAY_NOT_NUMERIC"
    if isinstance(v, (int, float)):
        x = float(v)
        if x != x or abs(x) > JUNK_DELAY_MIN or x < -120:
            return None, "JUNK_DELAY"
        return x, None
    d, code = parse_delay_text(v)
    if code:
        return None, code
    if d is not None and d < -120:
        return None, "JUNK_DELAY"
    return d, "DELAY_NOT_NUMERIC"


def _near(epoch: Optional[int], ref: int) -> tuple[Optional[int], bool]:
    """Move a board time by whole days so it lies within 12 h of the fetch time.
    Repairs 'HH:MM dated with the fetch date' (a train due 00:30 seen at 23:50)."""
    if epoch is None:
        return None, False
    k = round((ref - epoch) / DAY)
    return (epoch + k * DAY, k != 0)


def board_from_delay_readings(readings: Iterable[Any], station_code: str,
                              fetched_at: Optional[int] = None,
                              call_succeeded: Optional[bool] = None) -> StationBoard:
    """Person 1's get_station_board() output -> StationBoard.

    call_succeeded: pass True ONLY if you know the request succeeded (e.g. you
    changed the provider to tell you). An empty list without it is a FAILED poll,
    because Person 1's provider returns [] on errors too.
    """
    station_code = station_code.strip().upper()
    readings = list(readings)
    fetch = fetched_at
    if fetch is None:
        stamps = []
        for r in readings:
            try:
                stamps.append(iso_to_epoch(_g(r, "fetched_at")))
            except ValueError:
                pass
        stamps = [x for x in stamps if x is not None]
        fetch = max(stamps) if stamps else int(time.time())
    if not readings:
        if call_succeeded is True:
            return StationBoard(station_code=station_code, fetched_at=fetch, ok=True, observations=[])
        return StationBoard(station_code=station_code, fetched_at=fetch, ok=False,
                            error="empty list from Person 1 provider (failure and empty board are "
                                  "indistinguishable; treated as a failed poll)")
    obs, warns = [], []

    def warn(code, no="", fld="", val=None):
        warns.append({"code": code, "train_no": no, "field": fld,
                      "value": None if val is None else str(val)[:80]})

    errors = 0
    for r in readings:
        try:
            o = _convert_reading(r, station_code, fetch, warn)
        except Exception as e:   # one malformed reading never breaks the board
            warn("CONVERSION_ERROR", str(_g(r, "train_no", "")), "", f"{type(e).__name__}: {e}")
            continue
        if o == "ERROR":
            errors += 1
        elif o is not None:
            obs.append(o)
    if not obs and errors:
        return StationBoard(station_code=station_code, fetched_at=fetch, ok=False,
                            error="all readings had status ERROR", warnings=warns)
    warn("NO_CANCELLATION_INFO", "", "DelayReading", "cancel flags unknown for this source")
    return StationBoard(station_code=station_code, fetched_at=fetch, ok=True, observations=obs, warnings=warns)


def _convert_reading(r, station_code: str, fetch: int, warn):
    """One DelayReading -> TrainObservation | None (dropped, warned) | "ERROR"."""
    no = str(_g(r, "train_no", "")).strip()
    status = str(_g(r, "status", "")).upper()
    if status == "ERROR":
        warn("PROVIDER_ERROR", no, "status", _g(r, "detail"))
        return "ERROR"
    if str(_g(r, "station_code", station_code)).upper() != station_code:
        warn("WRONG_STATION", no, "station_code", _g(r, "station_code"))
        return None
    try:
        t = {k: iso_to_epoch(_g(r, k)) for k in
             ("sched_arr", "sched_dep", "exp_arr", "exp_dep", "observed_at", "fetched_at")}
    except ValueError as e:
        warn("BAD_TIMESTAMP", no, "", e)
        return None
    received = t["fetched_at"] or fetch
    observed = t["observed_at"] or received
    if observed > received + FUTURE_TOLERANCE_S:
        warn("FUTURE_OBSERVATION_TIME", no, "observed_at", f"{observed - received}s after fetch")
        return None
    if observed > received:
        warn("FUTURE_OBSERVATION_CLAMPED", no, "observed_at", f"{observed - received}s")
        observed = received
    repaired = False
    for k in ("sched_arr", "sched_dep", "exp_arr", "exp_dep"):
        t[k], moved = _near(t[k], received)
        repaired |= moved
    if repaired:
        warn("DATE_REPAIRED", no, "sched/exp", "moved to the day nearest the fetch time")
    d, code = parse_delay_value(_g(r, "delay_min"))
    if code:
        warn(code, no, "delay_min", _g(r, "delay_min"))

    def from_times(exp, sched):
        if exp is not None and sched is not None:
            x = (exp - sched) / 60.0
            return x if -120 <= x <= JUNK_DELAY_MIN else None
        return None
    # Timestamps first. delay_min is only a fallback, and only for the side it can be
    # attributed to: DelayReading has ONE delay for arrival AND departure.
    d_arr, d_dep = from_times(t["exp_arr"], t["sched_arr"]), from_times(t["exp_dep"], t["sched_dep"])
    if d is not None and d_arr is None and d_dep is None:
        if t["sched_arr"] is not None and t["sched_dep"] is None:
            d_arr = d
        elif t["sched_dep"] is not None and t["sched_arr"] is None:
            d_dep = d
        elif t["sched_arr"] is not None:
            d_arr = d   # both listed: board delay is the arrival delay; departure stays unknown
            warn("AMBIGUOUS_DELAY_SIDE", no, "delay_min", "used for arrival only")
        else:
            warn("DELAY_WITHOUT_SCHEDULE", no, "delay_min", d)   # can't be re-based: unusable
    o = TrainObservation(
        train_no=no, station_code=station_code, observed_at=observed, received_at=received,
        source=f"person1:{_g(r, 'source', 'ntes_live')}",
        sched_arr=t["sched_arr"], sched_dep=t["sched_dep"], eta=t["exp_arr"], etd=t["exp_dep"],
        delay_arr_min=d_arr, delay_dep_min=d_dep,
        platform=(str(_g(r, "platform")).strip() or None) if _g(r, "platform") is not None else None,
        cancelled=None, arr_cancelled=None, dep_cancelled=None,      # not in DelayReading: unknown
        has_arrived=None, has_departed=None)
    if status == "MISSING":
        o.delay_arr_min = o.delay_dep_min = None
    return o


def fallbacks_from_candidates(cands: Iterable[Any], cfg: EngineConfig = DEFAULT_CONFIG) -> list[FallbackOption]:
    """Person 1's FallbackFinder output (timetable candidates) -> engine FallbackOptions,
    which rank_alternatives() then scores with live status and catch probability."""
    from backend.core.alternatives import normalize_type_code
    out = []
    for c in cands:
        if _g(c, "runs_on_date") is False:
            continue
        try:
            dep, arr = iso_to_epoch(_g(c, "dep_at_src")), iso_to_epoch(_g(c, "arr_at_dst"))
        except ValueError:
            continue
        if dep is None or arr is None or arr <= dep:
            continue
        label = str(_g(c, "train_type", "") or "")
        out.append(FallbackOption(train_no=str(_g(c, "train_no")), train_name=str(_g(c, "name", "") or ""),
                                  type_label=label, type_code=normalize_type_code(label, cfg),
                                  sched_dep=dep, sched_arr_dest=arr))
    return out


def exception_check_from_result(result: Any, start_date: str, span_days: int = 1,
                                station_date: Optional[str] = None) -> tuple[Optional[bool], Optional[str]]:
    """Person 1's ExceptionsResult -> (cancelled_on_date, note) for apply_exception_check().
    ASSUMPTION shared with ntes_parse: the record date is the train's START date.
    Conservative while unverified: an exception dated on a later day this run is
    still travelling (start_date+1 .. +span_days; overnight trains) might be THIS
    run -> unknown (None) with a note, never "not cancelled"."""
    if str(_g(result, "status", "")).upper() == "ERROR" or str(_g(result, "outcome", "")).upper() == "ERROR":
        return None, None
    if str(_g(result, "outcome", "")).upper() == "NONE":
        return False, None
    if station_date and station_date != start_date:
        # Overnight run (same rule as ntes_parse): confirm only if start-date AND
        # station-date readings both say cancelled; any disagreement -> unknown + note.
        a, _ = exception_check_from_result(result, start_date, span_days)
        c, _ = exception_check_from_result(result, station_date, 0)
        if a is True and c is True:
            return True, None
        if a is False and c is False:
            return False, None
        return None, (f"NTES lists an exception for train {_g(result, 'train_no')} around this overnight "
                      f"run; whether it is THIS run is unverified, so we're watching the live board")
    from datetime import date as _date, timedelta as _td
    recs = list(_g(result, "records") or [])
    types = [str(_g(r, "type", "")).upper() for r in recs if str(_g(r, "date")) == start_date]
    if not types:
        d0 = _date.fromisoformat(start_date)
        nearby = sorted({str(_g(r, "date")) for r in recs
                         if str(_g(r, "date")) in {(d0 + _td(days=k)).isoformat() for k in range(1, span_days + 1)}})
        if nearby:
            return None, (f"NTES lists an exception for train {_g(result, 'train_no')} on {', '.join(nearby)}; "
                          f"it may concern this run (date meaning unverified): please check")
        return False, None
    if "CANCELLED" in types and not any("PARTIAL" in t for t in types):
        return True, None
    other = sorted(set(t for t in types if t != "CANCELLED"))
    return None, (f"NTES lists '{', '.join(other)}' for train {_g(result, 'train_no')} on this date: "
                  f"check that it still serves your station")


def _hhmm(m: Optional[int]) -> Optional[str]:
    if m is None:
        return None
    m %= 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def schedule_from_train_meta(meta: Any, cfg: EngineConfig = DEFAULT_CONFIG, fetched_at: int = 0,
                             version: int = 0) -> TrainSchedule:
    """Person 1's TrainMeta (stop times in ABSOLUTE minutes from the origin day's
    midnight) -> TrainSchedule (NTES day semantics: the day the train LEAVES)."""
    from backend.core.alternatives import normalize_type_code
    stops = []
    for s in _g(meta, "stops") or []:
        a, d = _g(s, "arr_min"), _g(s, "dep_min")
        anchor = d if d is not None else a
        stops.append(Stop(code=str(_g(s, "station_code")).upper(), seq=int(_g(s, "seq")),
                          day=int(anchor // 1440) + 1, arr=_hhmm(a), dep=_hhmm(d)))
    label = str(_g(meta, "train_type", "") or "")
    return TrainSchedule(number=str(_g(meta, "train_no")), name=str(_g(meta, "name", "") or ""),
                         type_code=normalize_type_code(label, cfg), type_label=label,
                         weekdays=[bool(x) for x in (_g(meta, "runs_on") or [])], stops=stops,
                         source="corridor", version=version, fetched_at=fetched_at)


def profile_from_tier(tier: Any, base: Optional[StationProfile] = None) -> StationProfile:
    """Person 1's StationTier -> StationProfile, keeping any platform data we already have."""
    code = str(_g(tier, "station_code")).upper()
    import copy
    p = copy.deepcopy(base) if base is not None else StationProfile(code=code)
    p.code = code
    p.name = p.name or str(_g(tier, "name", "") or "")
    p.tier = p.tier or TIER_TO_NSG.get(str(_g(tier, "tier", "")).upper())
    p.min_transfer_min = _g(tier, "min_transfer_min")
    p.typical_transfer_min = _g(tier, "typical_transfer_min")
    p.worst_case_transfer_min = _g(tier, "worst_case_transfer_min")
    # A tier NEVER marks a station verified (Person 1's are all source='estimate').
    # Verification only happens through transfer.verify_station() with real measurements;
    # a 'verified' flag without that provenance is dropped.
    p.verified = bool(p.verified and p.verification)
    return p


def registry_with_tiers(base: StationRegistry, tiers: Iterable[Any]) -> StationRegistry:
    profiles = dict(base.profiles())
    for t in tiers:
        code = str(_g(t, "station_code")).upper()
        profiles[code] = profile_from_tier(t, profiles.get(code))
    return StationRegistry(profiles)
