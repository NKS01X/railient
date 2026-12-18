"""DelayProvider protocol: the only thing the engine needs from a data source.

Live (Person 1, backend/providers/ntes_live.py) and replay (Person 2,
backend/providers/replay.py) both implement it, and the poller Lambda switches
with DATA_MODE=live|replay.

Mapping notes for the live implementation (from ntes-client 0.1.3 / RailPull):
  client.station_live(code, hours) with hours in {2, 4, 8}
  -> r["TrainsAtStation"]: each item has TrainNumber, STA/STD ("15:08 10-Jul"),
     DelayArr/DelayDep ("HH:MM"), Cancel, ArrCancelFlag, DepCancelFlag, ...
  * Parse "HH:MM" delays with timeutil.parse_hhmm_delay -> None when blank.
    Do NOT turn blank into 0, and do NOT reuse RailPull's delays.json for risk:
    it drops every train under 5 min late, so "missing" there means "unknown".
  * Reject delays > 720 min (stale board junk) -> treat as None.
  * The board has no "last updated" time: set observed_at = fetch time.
  * has_arrived / has_departed: set True/False ONLY if NTES actually says so;
    leave None when unknown. An explicit False is used as a hard fact
    ("had not arrived at time t"), so a wrong default False would push the
    projected arrival later and later and cause false MISSED alerts.
  * A failed poll must return StationBoard(ok=False) - never an empty ok board,
    or a network blip looks like "train vanished from the board".
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.core.models import StationBoard


@runtime_checkable
class DelayProvider(Protocol):
    mode: str  # "live" | "replay"

    def station_board(self, station_code: str, now: int, window_hours: int = 4) -> StationBoard:
        """Return every train the board lists at `station_code` as seen at `now`."""
        ...
