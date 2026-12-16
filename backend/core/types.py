"""Single import adapter for shared domain types.

Imports from Person 2's `backend.core.models` when available, falling back to
`_person1_types_stub` until `models.py` is published.
"""

from __future__ import annotations

try:
    from backend.core.models import (  # type: ignore[import-not-found]
        IST,
        UTC,
        DelayReading,
        DelaySource,
        DelayStatus,
        ExceptionOutcome,
        ExceptionRecord,
        ExceptionsResult,
        ExceptionStatus,
        ExceptionType,
        FallbackConfig,
        FallbackOption,
        PairDeparture,
        RouteMeta,
        RouteOrigin,
        RouteResult,
        RouteSourceTag,
        RouteStatus,
        RunsOnResult,
        StationTier,
        TrainMeta,
        TrainStop,
    )
except ImportError:
    from backend.core._person1_types_stub import (
        IST,
        UTC,
        DelayReading,
        DelaySource,
        DelayStatus,
        ExceptionOutcome,
        ExceptionRecord,
        ExceptionsResult,
        ExceptionStatus,
        ExceptionType,
        FallbackConfig,
        FallbackOption,
        PairDeparture,
        RouteMeta,
        RouteOrigin,
        RouteResult,
        RouteSourceTag,
        RouteStatus,
        RunsOnResult,
        StationTier,
        TrainMeta,
        TrainStop,
    )

__all__ = [
    "IST",
    "UTC",
    "DelayReading",
    "DelaySource",
    "DelayStatus",
    "ExceptionOutcome",
    "ExceptionRecord",
    "ExceptionsResult",
    "ExceptionStatus",
    "ExceptionType",
    "FallbackConfig",
    "FallbackOption",
    "PairDeparture",
    "RouteMeta",
    "RouteOrigin",
    "RouteResult",
    "RouteSourceTag",
    "RouteStatus",
    "RunsOnResult",
    "StationTier",
    "TrainMeta",
    "TrainStop",
]
