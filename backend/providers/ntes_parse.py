"""Pure parsers for ntes-client 0.1.3 responses (no network here).

Person 1 calls these right after each NTES call so every quirk is handled in
one tested place:

  board  = parse_station_board(client.station_live(code, 4), code, fetched_at)
  obs    = parse_live_status(client.live_status(no, "20-Dec-2026"), code, fetched_at, route)
  report = parse_exceptions(no, checked_at, response=...)         # or, on NTESError:
  report = parse_exceptions(no, checked_at, error_message=str(e))

WHERE THE FIELD NAMES COME FROM (verification status):
  * Used against the live API by RailPull's poller (most trustworthy):
      TrainsAtStation, TrainNumber, STA/STD ("15:08 10-Jul"), DelayArr/DelayDep
      ("HH:MM"), Cancel, ArrCancelFlag, DepCancelFlag.
  * Documented in ntes-client's README example (may be illustrative):
      ETA/ETD ("16:30"), Platform, DelayArr = "On Time"; live_status:
      CurrentStation, LastUpdate ("Train has arrived at ..."), DelayDep, Platform.
  * Named in the CRIS LiveStation spec (different, authorised API): isArrived,
      isDeparted - accepted here in case the app API uses them too.
  Neither source was verified by us against a real response. Run
  scripts/capture_ntes_samples.py once and the fixture tests will check the
  parsers against what NTES actually returns.

Rules: unknown stays None (never False/0), text like "On Time" is 0, every
value we can't read becomes a warning on the board instead of a crash.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from backend.core.models import StationBoard, TrainObservation
from backend.core.timeutil import IST, parse_hhmm_delay

JUNK_DELAY_MIN = 720
PLATFORM_KEYS = ("Platform", "PlatformNo", "PfNo", "PF")
ARRIVED_KEYS = ("isArrived", "IsArrived", "HasArrived", "Arrived")
DEPARTED_KEYS = ("isDeparted", "IsDeparted", "HasDeparted", "Departed")
NO_EXCEPTIONS_MARKER = "no exceptional details"
ON_TIME_TEXT = {"on time", "ontime", "rt", "right time", "no delay", "00:00", "0"}
UNKNOWN_TEXT = {"", "-", "--", "na", "n/a", "null", "none", "nil"}
_MIN_RE = re.compile(r"(\d+)\s*(?:min|mins|minute|minutes)\b")
_HM_RE = re.compile(r"(\d+)\s*(?:h|hr|hrs|hour|hours)\s*(\d+)?\s*(?:m|min|mins|minutes)?\b")
_LATE_RE = re.compile(r"late by\s+(\d+)\s*(?:min|mins|minute|minutes)")


def parse_flag(v) -> Optional[bool]:
    """Cancellation-type flags: True / False / None. NTES flags may be bools,
    "Y"/"N", "1"/"0", "true"/"false" (bool("N") is True in Python, so never
    use bool() on them). Absent OR unreadable -> None, never False: an unknown
    cancel flag must not silently mean "running". Use parse_flag_checked() to
    also get a warning for unreadable values."""
    return parse_tristate(v)


def parse_flag_checked(v) -> tuple[Optional[bool], bool]:
    """(value, unreadable). unreadable=True when a value WAS present but isn't a recognised flag."""
    t = parse_tristate(v)
    present = v is not None and str(v).strip() != ""
    return t, (present and t is None)


def parse_tristate(v) -> Optional[bool]:
    """True / False / None (absent or unreadable). For has_arrived etc."""
    if isinstance(v, bool):
        return v
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v != 0
    s = str(v).strip().lower()
    if s in ("y", "yes", "1", "true", "t"):
        return True
    if s in ("n", "no", "0", "false", "f"):
        return False
    return None


def parse_delay_text(v) -> tuple[Optional[float], Optional[str]]:
    """Delay field -> (minutes or None, warning code or None).
    Warning codes: UNREADABLE_DELAY, JUNK_DELAY."""
    if v is None:
        return None, None
    s = str(v).strip().lower()
    if s in UNKNOWN_TEXT:
        return None, None
    if s in ON_TIME_TEXT:
        return 0.0, None
    d = parse_hhmm_delay(s)
    if d is None:
        m = _HM_RE.search(s)
        if m:
            d = int(m.group(1)) * 60 + int(m.group(2) or 0)
        else:
            m = _MIN_RE.search(s)
            d = int(m.group(1)) if m else None
    if d is None:
        return None, "UNREADABLE_DELAY"
    if abs(d) > JUNK_DELAY_MIN:
        return None, "JUNK_DELAY"
    return float(d), None


def parse_board_time(s: Optional[str], ref_epoch: int) -> Optional[int]:
    """'15:08 10-Jul' -> epoch (IST), picking the year closest to ref (Dec/Jan safe).
    'HH:MM' without a date -> the calendar day (ref-1, ref, ref+1) closest to ref."""
    if not s or not str(s).strip():
        return None
    s = str(s).strip()
    ref = datetime.fromtimestamp(ref_epoch, tz=IST)
    cands = []
    if re.fullmatch(r"\d{1,2}:\d{2}", s):
        h, m = map(int, s.split(":"))
        if h > 23 or m > 59:
            return None
        for dd in (-1, 0, 1):
            day = (ref + timedelta(days=dd)).date()
            cands.append(datetime(day.year, day.month, day.day, h, m, tzinfo=IST))
    else:
        for year in (ref.year - 1, ref.year, ref.year + 1):
            try:   # try EVERY candidate year: "29-Feb" is valid only in leap years
                cands.append(datetime.strptime(f"{s}-{year}", "%H:%M %d-%b-%Y").replace(tzinfo=IST))
            except ValueError:
                continue
        if not cands:
            return None
    best = min(cands, key=lambda dt: abs(dt.timestamp() - ref_epoch))
    return int(best.timestamp())


def _first(t: dict, keys) -> Optional[object]:
    for k in keys:
        if k in t and t[k] not in (None, ""):
            return t[k]
    return None


def parse_station_board(raw: Optional[dict], station_code: str, fetched_at: int,
                        error: Optional[str] = None) -> StationBoard:
    """One station_live() response -> StationBoard. raw=None or error -> ok=False.
    A successful response with no trains is ok=True with an empty list."""
    if raw is None or error:
        return StationBoard(station_code=station_code, fetched_at=fetched_at, ok=False,
                            error=error or "no response")
    # Only an EXPLICIT list counts as a successful board. A missing/null field or
    # any other shape (e.g. {"message": "Service temporarily unavailable"}) is a
    # failed poll. This is the safe side: the engine never concludes anything
    # from a failed poll, whereas a fake "empty board" would look like success.
    # (If real captures show NTES omits the field for genuinely empty boards,
    # nothing breaks: those polls just count as POLL_FAILED.)
    if not isinstance(raw, dict):
        return StationBoard(station_code=station_code, fetched_at=fetched_at, ok=False,
                            error="unexpected response shape")
    if "TrainsAtStation" not in raw:
        return StationBoard(station_code=station_code, fetched_at=fetched_at, ok=False,
                            error="missing TrainsAtStation field")
    if not isinstance(raw["TrainsAtStation"], list):
        return StationBoard(station_code=station_code, fetched_at=fetched_at, ok=False,
                            error="TrainsAtStation must be a list")
    obs, warns = [], []

    def warn(code, no="", fld="", val=None):
        warns.append({"code": code, "train_no": no, "field": fld,
                      "value": None if val is None else str(val)[:80]})

    for t in raw["TrainsAtStation"]:
        if not isinstance(t, dict):
            warn("BAD_ENTRY", val=t)
            continue
        no = str(t.get("TrainNumber", "")).strip()
        if not no:
            warn("MISSING_TRAIN_NUMBER")
            continue
        sched_arr = parse_board_time(t.get("STA"), fetched_at)
        sched_dep = parse_board_time(t.get("STD"), fetched_at)
        eta = parse_board_time(t.get("ETA"), sched_arr or fetched_at)
        etd = parse_board_time(t.get("ETD"), sched_dep or fetched_at)
        d_arr, w1 = parse_delay_text(t.get("DelayArr"))
        d_dep, w2 = parse_delay_text(t.get("DelayDep"))
        if w1:
            warn(w1, no, "DelayArr", t.get("DelayArr"))
        if w2:
            warn(w2, no, "DelayDep", t.get("DelayDep"))
        flags = {}
        for fld, key in (("cancelled", "Cancel"), ("arr_cancelled", "ArrCancelFlag"),
                         ("dep_cancelled", "DepCancelFlag")):
            flags[fld], bad = parse_flag_checked(t.get(key))
            if bad:
                warn("UNREADABLE_CANCEL_FLAG", no, key, t.get(key))
        for fld, keys in (("has_arrived", ARRIVED_KEYS), ("has_departed", DEPARTED_KEYS)):
            raw_v = _first(t, keys)
            flags[fld], bad = parse_flag_checked(raw_v)
            if bad:
                warn("UNREADABLE_STATUS_FLAG", no, fld, raw_v)
        if any(t.get(k) not in (None, "") for k in ("STA", "STD")) and sched_arr is None and sched_dep is None:
            warn("UNREADABLE_SCHEDULE", no, "STA/STD", t.get("STA") or t.get("STD"))
        # Fall back to expected-minus-scheduled when the delay text is missing.
        if d_arr is None and eta is not None and sched_arr is not None:
            d = (eta - sched_arr) / 60.0
            d_arr = d if -120 <= d <= JUNK_DELAY_MIN else None
        if d_dep is None and etd is not None and sched_dep is not None:
            d = (etd - sched_dep) / 60.0
            d_dep = d if -120 <= d <= JUNK_DELAY_MIN else None
        pf = _first(t, PLATFORM_KEYS)
        platform = None if pf is None or str(pf).strip() in ("-", "0", "--") else str(pf).strip()
        obs.append(TrainObservation(
            train_no=no, station_code=station_code, observed_at=fetched_at, received_at=fetched_at,
            source="ntes_live", sched_arr=sched_arr, sched_dep=sched_dep, eta=eta, etd=etd,
            delay_arr_min=d_arr, delay_dep_min=d_dep, platform=platform, **flags))
    return StationBoard(station_code=station_code, fetched_at=fetched_at, ok=True,
                        observations=obs, warnings=warns)


def warning_counts(board: StationBoard) -> dict:
    """{code: count} for CloudWatch metrics (Person 3: put_metric_data per sweep)."""
    out: dict = {}
    for w in board.warnings:
        code = w["code"] if isinstance(w, dict) else str(w)
        out[code] = out.get(code, 0) + 1
    if not board.ok:
        out["POLL_FAILED"] = out.get("POLL_FAILED", 0) + 1
    return out


def parse_live_status(raw: Optional[dict], station_code: str, fetched_at: int,
                      route: Optional[list] = None, train_no: Optional[str] = None
                      ) -> Optional[TrainObservation]:
    """live_status() (one call per train - use sparingly, e.g. to confirm that
    leg 1 has ARRIVED or leg 2 has DEPARTED near the connection time).

    Turns CurrentStation + LastUpdate into arrived/departed facts about
    `station_code`. With `route` (the train's station codes in order) a train
    seen at a station AFTER the interchange has arrived and departed, and one
    seen BEFORE it has not arrived yet. Anything unclear stays None.
    """
    if not isinstance(raw, dict):
        return None
    no = str(raw.get("TrainNo") or train_no or "").strip()
    cur = str(raw.get("CurrentStation") or "").strip().upper()
    msg = str(raw.get("LastUpdate") or "").strip().lower()
    arrived = departed = None
    if "yet to start" in msg:
        arrived, departed = False, False
    elif cur and cur == station_code:
        if "departed" in msg:
            arrived, departed = True, True
        elif "arrived" in msg:
            arrived, departed = True, False
    elif cur and route and cur in route and station_code in route:
        if route.index(cur) > route.index(station_code):
            arrived, departed = True, True
        elif "departed" in msg or "arrived" in msg or "running" in msg:
            arrived, departed = False, False
    delay, _ = parse_delay_text(raw.get("DelayDep") if raw.get("DelayDep") not in (None, "") else raw.get("DelayArr"))
    m = _LATE_RE.search(msg)
    if m:
        delay = float(m.group(1))
    platform = str(raw.get("Platform")).strip() if (cur == station_code and raw.get("Platform")) else None
    if not no:
        return None
    return TrainObservation(train_no=no, station_code=station_code, observed_at=fetched_at,
                            received_at=fetched_at, source="ntes_live_status",
                            delay_arr_min=delay, delay_dep_min=delay,
                            has_arrived=arrived, has_departed=departed, platform=platform)


@dataclass
class ExceptionReport:
    train_no: str
    checked_at: int
    ok: bool                                   # False = lookup failed, learn nothing
    entries: list = field(default_factory=list)  # [(iso_date, TYPE), ...]
    error: Optional[str] = None

    def types_on(self, start_date: str) -> list:
        return [t for d, t in self.entries if d == start_date]

    def cancelled_on(self, start_date: str, span_days: int = 1,
                     station_date: Optional[str] = None) -> Optional[bool]:
        """start_date = the train's START date (ASSUMPTION: NTES ExceptionDate
        is the start date - verify with one real cancelled train).
        True = fully cancelled that date; False = no exception that date;
        None = can't tell (lookup failed, or a partial cancellation /
        diversion / reschedule that may or may not affect the interchange:
        let the live board decide, and show note_on() to the user)."""
        if not self.ok:
            return None
        if station_date and station_date != start_date:
            # Overnight run: if NTES dates exceptions by the STATION date, a cancel
            # listed on start_date could be the PREVIOUS night's run. Confirm only
            # when both readings agree; disagreement = unknown (live board decides).
            a = self.cancelled_on(start_date, span_days)
            b = self.cancelled_on(station_date, 0)
            if a is True and b is True:
                return True
            if a is False and b is False:
                return False
            return None
        types = self.types_on(start_date)
        if not types:
            # Conservative while the date meaning is unverified: an exception on a
            # day this run is still travelling (overnight) might be THIS run.
            from datetime import date as _date, timedelta as _td
            d0 = _date.fromisoformat(start_date)
            if any(self.types_on((d0 + _td(days=k)).isoformat()) for k in range(1, span_days + 1)):
                return None
            return False
        if any("PARTIAL" in t for t in types):
            return None
        if any("CANCEL" in t for t in types):
            return True
        return None

    def note_on(self, start_date: str) -> Optional[str]:
        """Human note for exceptions that are NOT a clear full cancellation."""
        types = self.types_on(start_date) if self.ok else []
        other = [t for t in types if "CANCEL" not in t or "PARTIAL" in t]
        if not other:
            return None
        return (f"NTES lists '{', '.join(sorted(set(other)))}' for train {self.train_no} on this date: "
                f"check that it still serves your station")


def parse_exceptions(train_no: str, checked_at: int, response: Optional[dict] = None,
                     error_message: Optional[str] = None) -> ExceptionReport:
    """ntes-client raises NTESError("request failed: No Exceptional Details found
    for train 12301 !!!") when a train has NO exceptions. That is a normal,
    successful answer, not a failure. Anything we can't read = ok False
    (never turned into "not cancelled")."""
    if error_message is not None:
        if NO_EXCEPTIONS_MARKER in error_message.lower():
            return ExceptionReport(train_no, checked_at, ok=True)
        return ExceptionReport(train_no, checked_at, ok=False, error=error_message)
    if not isinstance(response, dict):
        return ExceptionReport(train_no, checked_at, ok=False, error="no response")
    alert = response.get("AlertMsg") or response.get("alertMsg") or ""
    if alert and NO_EXCEPTIONS_MARKER in str(alert).lower():
        return ExceptionReport(train_no, checked_at, ok=True)
    entries = []
    for e in response.get("Exceptions") or []:
        if not isinstance(e, dict):
            continue
        raw_d = str(e.get("ExceptionDate", "")).strip()
        try:
            iso = datetime.strptime(raw_d, "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
        entries.append((iso, str(e.get("ExceptionType", "")).strip().upper()))
    if not entries:
        return ExceptionReport(train_no, checked_at, ok=False, error="unrecognised response")
    return ExceptionReport(train_no, checked_at, ok=True, entries=entries)


def stop_report_from_live_status(raw, schedule, start_date: str, fetched_at: int):
    """live_status() -> StopReport, ONLY for an explicit "Train has arrived at X"
    (a genuine arrival report, like the training data's arrival_reported rows).
    "departed from"/"running late" messages give no arrival time: None.
    schedule: backend.timetable.schedule.TrainSchedule of this train (for sched_arr)."""
    from backend.core.models import StopReport
    if not isinstance(raw, dict):
        return None
    cur = str(raw.get("CurrentStation") or "").strip().upper()
    msg = str(raw.get("LastUpdate") or "").strip().lower()
    if not cur or "arrived" not in msg:
        return None
    sched = schedule.arr_epoch(cur, start_date) if schedule is not None else None
    if sched is None:
        return None
    d, _ = parse_delay_text(raw.get("DelayArr") if raw.get("DelayArr") not in (None, "") else None)
    m = _LATE_RE.search(msg)
    if m:
        d = float(m.group(1))
    if d is None:
        return None
    return StopReport(station_code=cur, sched_arr=sched, actual_arr=int(sched + d * 60),
                      arrival_delay_min=float(d), reported_at=int(fetched_at), service_date=start_date)
