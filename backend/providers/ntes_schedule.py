"""Parse NTES schedule and route responses."""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from backend.core.alternatives import normalize_type_code
from backend.core.config import DEFAULT_CONFIG, EngineConfig
from backend.core.models import FallbackOption
from backend.core.timeutil import ist_epoch
from backend.timetable.schedule import Stop, TrainSchedule
from backend.timetable.service import FetchFailed, TrainNotFound

_DAY_NAMES = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def parse_days_of_run(text: Optional[str]) -> list[bool]:
    """'Daily' or 'Mon,Tue,Wed,Fri,Sat' -> [bool x 7] (Mon=0..Sun=6), or []."""
    if not text or not str(text).strip():
        return []
    s = str(text).strip().lower()
    if s == "daily":
        return [True] * 7
    days = [False] * 7
    matched = False
    for tok in s.replace("/", ",").split(","):
        k = tok.strip()[:3]
        if k in _DAY_NAMES:
            days[_DAY_NAMES[k]] = True
            matched = True
    return days if matched else []


def _parse_vstart_dates(raw_list) -> list[str]:
    out = []
    for item in raw_list or []:
        try:
            out.append(datetime.strptime(str(item).strip(), "%d-%b-%Y").date().isoformat())
        except ValueError:
            continue
    return sorted(set(out))


def _hhmm_to_min(hhmm: Optional[str]) -> Optional[int]:
    if not hhmm or ":" not in str(hhmm):
        return None
    try:
        h, m = str(hhmm).strip().split(":")[:2]
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _num(v) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def schedule_from_ntes(
    raw: dict,
    fetched_at: int = 0,
    version: int = 0,
    source: str = "ntes_lookup",
    cfg: EngineConfig = DEFAULT_CONFIG,
) -> TrainSchedule:
    """Parse real NTESClient.schedule(train_no) dict into a canonical TrainSchedule."""
    if not isinstance(raw, dict) or not raw.get("TrainNumber") or not isinstance(raw.get("stations"), list):
        raise FetchFailed("unexpected NTES schedule response")
    stops = []
    for st in raw["stations"]:
        if not isinstance(st, dict):
            continue
        code = str(st.get("StationCode") or "").strip().upper()
        if not code:
            continue
        arr = str(st.get("STA") or "").strip() or None
        dep = str(st.get("STD") or "").strip() or None
        stops.append(
            Stop(
                code=code,
                seq=int(st.get("Sr") or len(stops) + 1),
                day=int(st.get("Day") or 1),
                arr=arr,
                dep=dep,
                halt_min=_num(st.get("Halt")),
                distance_km=_num(st.get("Distance")),
                name=str(st.get("StationName") or "").strip(),
            )
        )
    if not stops:
        raise TrainNotFound(f"Train {raw.get('TrainNumber')} has no stops")
    label = str(raw.get("TrainType") or raw.get("TrainTypeDesc") or "").strip()
    return TrainSchedule(
        number=str(raw["TrainNumber"]).strip(),
        name=str(raw.get("TrainName") or "").strip(),
        type_code=normalize_type_code(label, cfg),
        type_label=str(raw.get("TrainTypeDesc") or label).strip(),
        run_dates=_parse_vstart_dates(raw.get("vStartDateList")),
        weekdays=parse_days_of_run(raw.get("DaysOfRun")),
        stops=stops,
        source=source,
        version=version or fetched_at,
        fetched_at=fetched_at,
    )


def fallback_options_from_ntes(
    raw: dict,
    dep_date_iso: str,
    dest_code: str,
    cfg: EngineConfig = DEFAULT_CONFIG,
    filter_running: bool = True,
) -> list[FallbackOption]:
    """Convert NTESClient.trains_between(src, dst) response into FallbackOption list.

    Uses `DepTimeFrom` + `TravelTime` on `dep_date_iso` (IST) so overnight
    destination arrivals are dated accurately without extra schedule calls.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("Trains"), list):
        return []
    wd = date.fromisoformat(dep_date_iso).weekday()
    dst_upper = str(dest_code).strip().upper()
    out: list[FallbackOption] = []
    for t in raw["Trains"]:
        if not isinstance(t, dict):
            continue
        no = str(t.get("TrainNumber") or "").strip()
        dep_hm = str(t.get("DepTimeFrom") or "").strip()
        if not no or not dep_hm or ":" not in dep_hm:
            continue
        days = parse_days_of_run(t.get("DayOfRun"))
        if filter_running and days and not days[wd]:
            continue
        sched_dep = ist_epoch(dep_date_iso, dep_hm)
        dur_min = _hhmm_to_min(t.get("TravelTime"))
        if dur_min is not None and dur_min > 0:
            sched_arr = sched_dep + dur_min * 60
        else:
            arr_hm = str(t.get("ArrTimeTo") or "").strip()
            if not arr_hm or ":" not in arr_hm:
                continue
            sched_arr = ist_epoch(dep_date_iso, arr_hm)
            if sched_arr <= sched_dep:
                sched_arr += 86400
        label = str(t.get("TrainType") or t.get("TrainTypeDesc") or "").strip()
        out.append(
            FallbackOption(
                train_no=no,
                train_name=str(t.get("TrainName") or "").strip(),
                type_label=str(t.get("TrainTypeDesc") or label).strip(),
                type_code=normalize_type_code(label, cfg),
                sched_dep=sched_dep,
                sched_arr_dest=sched_arr,
                dest_code=str(t.get("toStation") or dst_upper).strip().upper(),
            )
        )
    return out


class NTESClientScheduleFetcher:
    """ScheduleFetcher backed by ntes-client's `schedule()` and `trains_between()`."""

    def __init__(self, client=None, cfg: EngineConfig = DEFAULT_CONFIG):
        if client is None:
            from ntes import NTESClient

            client = NTESClient(timeout=8, retries=1)
        self.client = client
        self.cfg = cfg

    def fetch_schedule(self, number: str) -> TrainSchedule:
        try:
            raw = self.client.schedule(str(number).strip())
        except Exception as e:
            msg = str(e).lower()
            if "not found" in msg or "invalid train" in msg or "no data" in msg:
                raise TrainNotFound(f"Train {number} not found on NTES: {e}") from e
            raise FetchFailed(f"NTES schedule({number}) failed: {e}") from e
        return schedule_from_ntes(raw, cfg=self.cfg)

    def trains_between(self, src: str, dst: str) -> list[str]:
        try:
            raw = self.client.trains_between(src.strip().upper(), dst.strip().upper())
        except Exception as e:
            raise FetchFailed(f"NTES trains_between({src}, {dst}) failed: {e}") from e
        trains = raw.get("Trains") if isinstance(raw, dict) else None
        if not isinstance(trains, list):
            return []
        return [str(t["TrainNumber"]).strip() for t in trains if isinstance(t, dict) and t.get("TrainNumber")]

    def fallback_candidates(
        self, src: str, dst: str, dep_date_iso: str, filter_running: bool = True
    ) -> list[FallbackOption]:
        try:
            raw = self.client.trains_between(src.strip().upper(), dst.strip().upper())
        except Exception as e:
            raise FetchFailed(f"NTES trains_between({src}, {dst}) failed: {e}") from e
        return fallback_options_from_ntes(raw, dep_date_iso, dst, cfg=self.cfg, filter_running=filter_running)
