"""Shared DelayProvider protocol implemented by NTES live and replay providers."""

from __future__ import annotations

from datetime import date
from typing import Protocol, runtime_checkable

from backend.core.types import DelayReading


@runtime_checkable
class DelayProvider(Protocol):
    """Contract for live and simulated railway delay sources."""

    def get_delay(
        self, train_no: str, station_code: str, service_date: date
    ) -> DelayReading:
        """Return delay reading for `train_no` at `station_code` for origin `service_date`."""
        ...

    def get_station_board(
        self, station_code: str, hours: int = 2
    ) -> list[DelayReading]:
        """Return current arrival/departure readings at `station_code` within `hours`."""
        ...
