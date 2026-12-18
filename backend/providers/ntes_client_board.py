"""Live DelayProvider on the transport KNOWN to work against NTES: ntes-client's
station_live() (the encrypted mobile-app API that RailPull uses), parsed by our
shared, tested parser (ntes_parse.parse_station_board).

Why this exists next to Person 1's ntes_live.py: his provider calls
.../mntes/q?opt=StationBoard and expects JSON keys "trains"/"train_no"/
"delay_min". We could not find evidence that this endpoint or schema exists;
RailPull and ntes-client both talk to crisns/AppServAnd and receive
"TrainsAtStation"/"TrainNumber"/"DelayArr". Until a real capture proves
otherwise, this is the safer live path. Person 1's request policy (rate cap,
retries, caching, robots) can wrap `client` without changing anything here.

Guarantees (the StationBoard contract):
  * any transport/NTES error  -> StationBoard(ok=False, error=...)   (never [])
  * explicit empty list        -> StationBoard(ok=True, observations=[])
  * one polite request per call, minimum gap between calls (default 1.2 s)
  * hours snapped to NTES's accepted windows {2, 4, 8}
"""
from __future__ import annotations

import random
import time
from typing import Callable, Optional

from backend.core.models import StationBoard
from backend.providers.ntes_parse import parse_station_board

VALID_HOURS = (2, 4, 8)


def snap_hours(h: float) -> int:
    for v in VALID_HOURS:
        if h <= v:
            return v
    return VALID_HOURS[-1]


class NTESClientBoardProvider:
    mode = "live"

    def __init__(self, client=None, min_interval_s: float = 1.2, jitter_s: float = 0.3,
                 clock: Callable[[], float] = time.time, sleeper: Callable[[float], None] = time.sleep):
        if client is None:
            from ntes import NTESClient          # pip install ntes-client==0.1.3
            client = NTESClient(timeout=10, retries=0)
        self.client = client
        self.min_interval_s, self.jitter_s = min_interval_s, jitter_s
        self.clock, self.sleeper = clock, sleeper
        self._last: Optional[float] = None

    def _pace(self) -> None:
        if self._last is not None:
            wait = self.min_interval_s + random.uniform(0, self.jitter_s) - (self.clock() - self._last)
            if wait > 0:
                self.sleeper(wait)
        self._last = self.clock()

    def station_board(self, station_code: str, now: int, window_hours: int = 4) -> StationBoard:
        self._pace()
        fetched_at = int(self.clock())
        try:
            raw = self.client.station_live(station_code, snap_hours(window_hours))
        except Exception as e:    # NTESError, timeouts, decode errors: all = failed poll
            return parse_station_board(None, station_code, fetched_at, error=f"{type(e).__name__}: {e}")
        return parse_station_board(raw, station_code, fetched_at)
