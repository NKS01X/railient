"""TEMPORARY - replace with imports from models.py when Person 2 publishes it.

Defines JSON-serializable dataclasses shared across FOG MODE module boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta, timezone
from typing import Any, Literal

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
UTC = timezone.utc

DelayStatus = Literal["OK", "STALE", "MISSING", "ERROR"]
DelaySource = Literal["ntes_live", "replay"]
ExceptionType = Literal[
    "CANCELLED", "DIVERTED", "RESCHEDULED", "PARTIAL_CANCELLED", "OTHER"
]
ExceptionStatus = Literal["OK", "STALE", "ERROR"]
ExceptionOutcome = Literal["NONE", "FOUND", "ERROR"]
RouteOrigin = Literal["precomputed", "lazy"]
RouteSourceTag = Literal["precomputed", "lazy", "cache", "not_found_cache"]
RouteStatus = Literal["OK", "STALE", "NOT_FOUND", "ERROR"]


@dataclass(frozen=True)
class DelayReading:
    """Single point-in-time running-status reading for a train at a station."""

    train_no: str
    station_code: str
    service_date: str
    sched_arr: str | None
    sched_dep: str | None
    exp_arr: str | None
    exp_dep: str | None
    delay_min: int | None
    platform: str | None
    status: DelayStatus
    observed_at: str | None
    fetched_at: str
    source: DelaySource
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "station_code": self.station_code,
            "service_date": self.service_date,
            "sched_arr": self.sched_arr,
            "sched_dep": self.sched_dep,
            "exp_arr": self.exp_arr,
            "exp_dep": self.exp_dep,
            "delay_min": self.delay_min,
            "platform": self.platform,
            "status": self.status,
            "observed_at": self.observed_at,
            "fetched_at": self.fetched_at,
            "source": self.source,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DelayReading:
        delay = data.get("delay_min")
        return cls(
            train_no=str(data["train_no"]),
            station_code=str(data["station_code"]).upper(),
            service_date=str(data["service_date"]),
            sched_arr=data.get("sched_arr"),
            sched_dep=data.get("sched_dep"),
            exp_arr=data.get("exp_arr"),
            exp_dep=data.get("exp_dep"),
            delay_min=int(delay) if delay is not None else None,
            platform=str(data["platform"]) if data.get("platform") is not None else None,
            status=data["status"],
            observed_at=data.get("observed_at"),
            fetched_at=str(data["fetched_at"]),
            source=data["source"],
            detail=data.get("detail"),
        )


@dataclass(frozen=True)
class ExceptionRecord:
    """Operational exception (cancellation, diversion, reschedule) for a train."""

    train_no: str
    date: str
    type: ExceptionType
    detail: str
    new_dep: str | None
    new_arr: str | None
    announced_at: str | None
    fetched_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "date": self.date,
            "type": self.type,
            "detail": self.detail,
            "new_dep": self.new_dep,
            "new_arr": self.new_arr,
            "announced_at": self.announced_at,
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExceptionRecord:
        return cls(
            train_no=str(data["train_no"]),
            date=str(data["date"]),
            type=str(data["type"]).upper(),  # type: ignore[arg-type]
            detail=str(data.get("detail", "")),
            new_dep=data.get("new_dep"),
            new_arr=data.get("new_arr"),
            announced_at=data.get("announced_at"),
            fetched_at=str(data["fetched_at"]),
        )


@dataclass(frozen=True)
class ExceptionsResult:
    """Status-bearing wrapper returned by NTESLiveProvider.exceptions()."""

    train_no: str
    status: ExceptionStatus
    outcome: ExceptionOutcome
    records: tuple[ExceptionRecord, ...]
    exceptions_checked_at: str
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "status": self.status,
            "outcome": self.outcome,
            "records": [r.to_dict() for r in self.records],
            "exceptions_checked_at": self.exceptions_checked_at,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExceptionsResult:
        return cls(
            train_no=str(data["train_no"]),
            status=data["status"],
            outcome=data["outcome"],
            records=tuple(ExceptionRecord.from_dict(r) for r in data.get("records", [])),
            exceptions_checked_at=str(data["exceptions_checked_at"]),
            detail=data.get("detail"),
        )


@dataclass(frozen=True)
class RunsOnResult:
    """Effective run check combining base schedule, day_offset, and exceptions."""

    train_no: str
    station_code: str
    service_date: str
    runs: bool
    reason: str
    status: Literal["OK", "STALE", "NOT_FOUND", "ERROR"] = "OK"
    exceptions_checked_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "station_code": self.station_code,
            "service_date": self.service_date,
            "runs": self.runs,
            "reason": self.reason,
            "status": self.status,
            "exceptions_checked_at": self.exceptions_checked_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunsOnResult:
        return cls(
            train_no=str(data["train_no"]),
            station_code=str(data["station_code"]).upper(),
            service_date=str(data["service_date"]),
            runs=bool(data["runs"]),
            reason=str(data["reason"]),
            status=data.get("status", "OK"),
            exceptions_checked_at=data.get("exceptions_checked_at"),
        )


@dataclass(frozen=True)
class FallbackConfig:
    """Configuration controlling fallback train filtering and lookahead."""

    exclude_types: tuple[str, ...] = ("PEXP",)
    max_lookahead_days: int = 2
    min_board_buffer_min: int = 0


@dataclass(frozen=True)
class FallbackOption:
    """Ranked alternative connecting train option for a missed or at-risk leg."""

    train_no: str
    name: str
    train_type: str
    dep_at_src: str
    arr_at_dst: str
    wait_min: int
    travel_min: int
    runs_on_date: bool
    rank: int
    reason: str
    origin: RouteOrigin = "precomputed"
    exceptions_checked_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "name": self.name,
            "train_type": self.train_type,
            "dep_at_src": self.dep_at_src,
            "arr_at_dst": self.arr_at_dst,
            "wait_min": self.wait_min,
            "travel_min": self.travel_min,
            "runs_on_date": self.runs_on_date,
            "rank": self.rank,
            "reason": self.reason,
            "origin": self.origin,
            "exceptions_checked_at": self.exceptions_checked_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FallbackOption:
        return cls(
            train_no=str(data["train_no"]),
            name=str(data["name"]),
            train_type=str(data["train_type"]),
            dep_at_src=str(data["dep_at_src"]),
            arr_at_dst=str(data["arr_at_dst"]),
            wait_min=int(data["wait_min"]),
            travel_min=int(data["travel_min"]),
            runs_on_date=bool(data["runs_on_date"]),
            rank=int(data["rank"]),
            reason=str(data["reason"]),
            origin=data.get("origin", "precomputed"),
            exceptions_checked_at=data.get("exceptions_checked_at"),
        )


@dataclass(frozen=True)
class TrainStop:
    """Single stop along a train's corridor route."""

    station_code: str
    seq: int
    arr_min: int | None
    dep_min: int | None
    day_offset: int
    platform_hint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "station_code": self.station_code,
            "seq": self.seq,
            "arr_min": self.arr_min,
            "dep_min": self.dep_min,
            "day_offset": self.day_offset,
        }
        if self.platform_hint is not None:
            data["platform_hint"] = self.platform_hint
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrainStop:
        arr = data.get("arr_min")
        dep = data.get("dep_min")
        return cls(
            station_code=str(data["station_code"]).upper(),
            seq=int(data["seq"]),
            arr_min=int(arr) if arr is not None else None,
            dep_min=int(dep) if dep is not None else None,
            day_offset=int(data["day_offset"]),
            platform_hint=(
                str(data["platform_hint"])
                if data.get("platform_hint") is not None
                else None
            ),
        )


@dataclass(frozen=True)
class TrainMeta:
    """Full timetable metadata and corridor stops for one train."""

    train_no: str
    name: str
    train_type: str
    runs_on: tuple[bool, ...]
    stops: tuple[TrainStop, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_no": self.train_no,
            "name": self.name,
            "train_type": self.train_type,
            "runs_on": list(self.runs_on),
            "stops": [s.to_dict() for s in self.stops],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TrainMeta:
        return cls(
            train_no=str(data["train_no"]),
            name=str(data["name"]),
            train_type=str(data["train_type"]).upper(),
            runs_on=tuple(bool(x) for x in data["runs_on"]),
            stops=tuple(TrainStop.from_dict(s) for s in data["stops"]),
        )


@dataclass(frozen=True)
class PairDeparture:
    """Denormalized PairIndex or Effective day departure entry for (src, dst)."""

    src: str
    dst: str
    train_no: str
    name: str
    train_type: str
    dep_hhmm: str
    dep_min: int
    arr_min: int
    travel_min: int
    runs_on: tuple[bool, ...]
    day_offset: int
    origin: str = "seed"
    fetched_at: str | None = None
    expires_at: int | None = None
    exceptions_checked_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "train_no": self.train_no,
            "name": self.name,
            "train_type": self.train_type,
            "dep_hhmm": self.dep_hhmm,
            "dep_min": self.dep_min,
            "arr_min": self.arr_min,
            "travel_min": self.travel_min,
            "runs_on": list(self.runs_on),
            "day_offset": self.day_offset,
            "origin": self.origin,
            "fetched_at": self.fetched_at,
            "expires_at": self.expires_at,
            "exceptions_checked_at": self.exceptions_checked_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PairDeparture:
        exp = data.get("expires_at")
        return cls(
            src=str(data["src"]).upper(),
            dst=str(data["dst"]).upper(),
            train_no=str(data["train_no"]),
            name=str(data["name"]),
            train_type=str(data["train_type"]).upper(),
            dep_hhmm=str(data["dep_hhmm"]),
            dep_min=int(data["dep_min"]),
            arr_min=int(data["arr_min"]),
            travel_min=int(data["travel_min"]),
            runs_on=tuple(bool(x) for x in data["runs_on"]),
            day_offset=int(data["day_offset"]),
            origin=str(data.get("origin", "seed")),
            fetched_at=data.get("fetched_at"),
            expires_at=int(exp) if exp is not None else None,
            exceptions_checked_at=data.get("exceptions_checked_at"),
        )


@dataclass(frozen=True)
class RouteMeta:
    """Lazy-route telemetry, negative-cache expiry, and promotion status."""

    src: str
    dst: str
    hit_count: int = 0
    window_start: str | None = None
    last_lazy_fetch_at: str | None = None
    negative_until: str | None = None
    promote_candidate: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "hit_count": self.hit_count,
            "window_start": self.window_start,
            "last_lazy_fetch_at": self.last_lazy_fetch_at,
            "negative_until": self.negative_until,
            "promote_candidate": self.promote_candidate,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RouteMeta:
        return cls(
            src=str(data["src"]).upper(),
            dst=str(data["dst"]).upper(),
            hit_count=int(data.get("hit_count", 0)),
            window_start=data.get("window_start"),
            last_lazy_fetch_at=data.get("last_lazy_fetch_at"),
            negative_until=data.get("negative_until"),
            promote_candidate=bool(data.get("promote_candidate", False)),
        )


@dataclass(frozen=True)
class RouteResult:
    """Status-bearing result returned by TimetableService.resolve_route()."""

    src: str
    dst: str
    service_date: str
    status: RouteStatus
    departures: tuple[PairDeparture, ...]
    origin: RouteOrigin
    source: RouteSourceTag
    cache_hit: bool
    fetched_at: str | None
    exceptions_checked_at: str | None = None
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "service_date": self.service_date,
            "status": self.status,
            "departures": [d.to_dict() for d in self.departures],
            "origin": self.origin,
            "source": self.source,
            "cache_hit": self.cache_hit,
            "fetched_at": self.fetched_at,
            "exceptions_checked_at": self.exceptions_checked_at,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RouteResult:
        return cls(
            src=str(data["src"]).upper(),
            dst=str(data["dst"]).upper(),
            service_date=str(data["service_date"]),
            status=data["status"],
            departures=tuple(
                PairDeparture.from_dict(d) for d in data.get("departures", [])
            ),
            origin=data["origin"],
            source=data.get("source", data["origin"]),
            cache_hit=bool(data.get("cache_hit", False)),
            fetched_at=data.get("fetched_at"),
            exceptions_checked_at=data.get("exceptions_checked_at"),
            detail=data.get("detail"),
        )


@dataclass(frozen=True)
class StationTier:
    """Platform-change transfer buffer metadata for a station."""

    station_code: str
    name: str
    tier: str
    min_transfer_min: int
    typical_transfer_min: int
    worst_case_transfer_min: int
    same_platform_possible: bool
    source: str = "estimate"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "station_code": self.station_code,
            "name": self.name,
            "tier": self.tier,
            "min_transfer_min": self.min_transfer_min,
            "typical_transfer_min": self.typical_transfer_min,
            "worst_case_transfer_min": self.worst_case_transfer_min,
            "same_platform_possible": self.same_platform_possible,
            "source": self.source,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StationTier:
        return cls(
            station_code=str(data["station_code"]).upper(),
            name=str(data["name"]),
            tier=str(data["tier"]).upper(),
            min_transfer_min=int(data["min_transfer_min"]),
            typical_transfer_min=int(data["typical_transfer_min"]),
            worst_case_transfer_min=int(data["worst_case_transfer_min"]),
            same_platform_possible=bool(data["same_platform_possible"]),
            source=str(data.get("source", "estimate")),
            notes=str(data.get("notes", "")),
        )
