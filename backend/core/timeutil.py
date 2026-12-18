"""Time helpers. Everything inside the engine is UTC epoch SECONDS (int).

IST is used only at the edges: parsing timetable "HH:MM" strings and formatting
messages for people. Keeping one internal unit removes a whole class of bugs
(mixed minutes/seconds, naive datetimes, the arrival-before-midnight problem).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
MIN = 60  # seconds per minute


def ist_epoch(travel_date: str | date, hhmm: str, day_offset: int = 0) -> int:
    """Convert a timetable time to epoch seconds.

    travel_date: the date the train STARTS its journey from its origin
                 ("YYYY-MM-DD" or a date).
    hhmm:        "HH:MM" as printed in the timetable (IST).
    day_offset:  0 if the event happens on the start date, 1 on the next day,
                 and so on (RailPull's `day` is 1-based: pass day - 1).

    Note (from RailPull's README): NTES's `Day` is the day the train LEAVES a
    stop. A train arriving 23:55 and leaving 00:05 arrived on the PREVIOUS day,
    so for that stop the arrival day_offset is (Day - 1) - 1. Person 1 handles
    this when building the timetable; this function just does the arithmetic.
    """
    if isinstance(travel_date, str):
        travel_date = date.fromisoformat(travel_date)
    hh, mm = hhmm.strip().split(":")[:2]
    t = time(int(hh), int(mm))
    dt = datetime.combine(travel_date + timedelta(days=day_offset), t, tzinfo=IST)
    return int(dt.timestamp())


def fmt_ist(epoch: int | float | None, with_date: bool = False) -> str:
    if epoch is None:
        return "—"
    dt = datetime.fromtimestamp(int(epoch), tz=IST)
    return dt.strftime("%d %b %H:%M" if with_date else "%H:%M")


def parse_hhmm_delay(value) -> float | None:
    """NTES board delays look like "01:25" (1 h 25 min). Returns minutes or None.

    Returns None (unknown), NOT 0, for empty/garbled input: treating "no value"
    as "on time" is exactly the optimistic error Fog Mode must not make.
    """
    if value is None:
        return None
    s = str(value).strip()
    if not s or ":" not in s:
        return None
    try:
        h, m = s.split(":")[:2]
        sign = -1 if h.startswith("-") else 1
        return sign * (abs(int(h)) * 60 + int(m))
    except ValueError:
        return None


def minute_of_day_ist(epoch: int) -> int:
    dt = datetime.fromtimestamp(int(epoch), tz=IST)
    return dt.hour * 60 + dt.minute


def in_quiet_hours(epoch: int, quiet: tuple[int, int] | None) -> bool:
    """quiet = (start_minute, end_minute) of the IST day; may wrap midnight,
    e.g. (23*60, 6*60) means 23:00-06:00. start == end means 'no quiet hours'."""
    if not quiet:
        return False
    start, end = quiet
    if start == end:
        return False
    m = minute_of_day_ist(epoch)
    if start < end:
        return start <= m < end
    return m >= start or m < end


def fmt_pct(p: float) -> str:
    """Human percentage that never claims certainty it doesn't have."""
    if p < 0.01:
        return "<1%"
    if p > 0.99:
        return ">99%"
    return f"{p * 100:.0f}%"
