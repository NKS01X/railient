"""Timetable repository protocol and JSON / DynamoDB implementations."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from backend.core.types import (
    IST,
    ExceptionRecord,
    PairDeparture,
    RouteMeta,
    RunsOnResult,
    StationTier,
    TrainMeta,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_TRAINS_PATH = Path("data/corridor_trains.json")
DEFAULT_TIERS_PATH = Path("data/station_tiers.json")
DEFAULT_CORRIDORS_PATH = Path("data/corridors.json")
DEFAULT_TIMETABLE_TABLE = "fog_mode_timetable"


@runtime_checkable
class TimetableRepo(Protocol):
    """Read/store interface for timetable, exceptions, station tiers, and route metadata."""

    def get_train(self, train_no: str) -> TrainMeta | None: ...

    def get_departures(
        self,
        src: str,
        dst: str,
        after: datetime | None = None,
        service_date: date | None = None,
    ) -> list[PairDeparture]: ...

    def get_exceptions(
        self, train_no: str, service_date: date
    ) -> list[ExceptionRecord]: ...

    def get_station_tier(self, station_code: str) -> StationTier | None: ...

    def runs_on(
        self, train_no: str, boarding_station: str, service_date: date
    ) -> RunsOnResult: ...

    def list_stations(self) -> list[StationTier]: ...


def format_hhmm(minutes_from_origin: int) -> str:
    """Format origin-relative minutes as local 4-digit HHMM string."""
    tod = minutes_from_origin % 1440
    return f"{tod // 60:02d}{tod % 60:02d}"


def format_hh_colon_mm(minutes_from_origin: int) -> str:
    """Format origin-relative minutes as local HH:MM string."""
    tod = minutes_from_origin % 1440
    return f"{tod // 60:02d}:{tod % 60:02d}"


def build_pair_departures(
    trains: list[TrainMeta],
    *,
    origin: str = "seed",
    fetched_at: str | None = None,
    expires_at: int | None = None,
) -> dict[str, list[PairDeparture]]:
    """Build directed SRC#DST departure index from TrainMeta entries."""
    pairs: dict[str, list[PairDeparture]] = {}
    for train in trains:
        stops = train.stops
        for i, src_stop in enumerate(stops):
            if src_stop.dep_min is None:
                continue
            for dst_stop in stops[i + 1 :]:
                if dst_stop.arr_min is None:
                    continue
                pair_key = f"{src_stop.station_code}#{dst_stop.station_code}"
                entry = PairDeparture(
                    src=src_stop.station_code,
                    dst=dst_stop.station_code,
                    train_no=train.train_no,
                    name=train.name,
                    train_type=train.train_type,
                    dep_hhmm=format_hhmm(src_stop.dep_min),
                    dep_min=src_stop.dep_min,
                    arr_min=dst_stop.arr_min,
                    travel_min=dst_stop.arr_min - src_stop.dep_min,
                    runs_on=train.runs_on,
                    day_offset=src_stop.day_offset,
                    origin=origin,
                    fetched_at=fetched_at,
                    expires_at=expires_at,
                )
                pairs.setdefault(pair_key, []).append(entry)

    for entries in pairs.values():
        entries.sort(key=lambda item: (item.dep_hhmm, item.train_no))
    return pairs


def _evaluate_runs_on(
    train: TrainMeta | None,
    train_no: str,
    boarding_station: str,
    service_date: date,
    exceptions: list[ExceptionRecord],
    checked_at: str | None,
) -> RunsOnResult:
    """Compute effective run status using base schedule, day_offset, and exceptions."""
    st_u = boarding_station.strip().upper()
    s_date = service_date.isoformat()

    if train is None:
        return RunsOnResult(
            train_no=train_no,
            station_code=st_u,
            service_date=s_date,
            runs=False,
            reason=f"unknown train {train_no}",
            status="NOT_FOUND",
            exceptions_checked_at=checked_at,
        )

    stop = next((s for s in train.stops if s.station_code == st_u), None)
    if stop is None:
        return RunsOnResult(
            train_no=train_no,
            station_code=st_u,
            service_date=s_date,
            runs=False,
            reason=f"train {train_no} does not stop at {st_u}",
            status="NOT_FOUND",
            exceptions_checked_at=checked_at,
        )

    origin_date = service_date - timedelta(days=stop.day_offset)
    if len(train.runs_on) != 7 or not train.runs_on[origin_date.weekday()]:
        return RunsOnResult(
            train_no=train_no,
            station_code=st_u,
            service_date=s_date,
            runs=False,
            reason=f"does not run on {service_date.strftime('%a')} (origin {origin_date.isoformat()})",
            status="OK",
            exceptions_checked_at=checked_at,
        )

    for exc in exceptions:
        if exc.type in ("CANCELLED", "PARTIAL_CANCELLED"):
            return RunsOnResult(
                train_no=train_no,
                station_code=st_u,
                service_date=s_date,
                runs=False,
                reason=f"cancelled on {s_date}: {exc.detail}",
                status="OK",
                exceptions_checked_at=checked_at or exc.fetched_at,
            )
        if exc.type == "DIVERTED" and f"skips {st_u}" in exc.detail.lower():
            return RunsOnResult(
                train_no=train_no,
                station_code=st_u,
                service_date=s_date,
                runs=False,
                reason=f"diverted skipping {st_u} on {s_date}: {exc.detail}",
                status="OK",
                exceptions_checked_at=checked_at or exc.fetched_at,
            )

    for exc in exceptions:
        if exc.type == "RESCHEDULED":
            return RunsOnResult(
                train_no=train_no,
                station_code=st_u,
                service_date=s_date,
                runs=True,
                reason=f"rescheduled on {s_date}: {exc.detail}",
                status="OK",
                exceptions_checked_at=checked_at or exc.fetched_at,
            )
        if exc.type == "DIVERTED":
            return RunsOnResult(
                train_no=train_no,
                station_code=st_u,
                service_date=s_date,
                runs=True,
                reason=f"diverted on {s_date} (still serves {st_u}): {exc.detail}",
                status="OK",
                exceptions_checked_at=checked_at or exc.fetched_at,
            )

    return RunsOnResult(
        train_no=train_no,
        station_code=st_u,
        service_date=s_date,
        runs=True,
        reason="runs normally",
        status="OK",
        exceptions_checked_at=checked_at,
    )


def _filter_after_and_date(
    departures: list[PairDeparture],
    after: datetime | None,
    service_date: date | None,
) -> list[PairDeparture]:
    if after is None or service_date is None:
        return departures
    after_ist = after.replace(tzinfo=IST) if after.tzinfo is None else after.astimezone(IST)
    kept: list[PairDeparture] = []
    for dep in departures:
        origin_date = service_date - timedelta(days=dep.day_offset)
        origin_mid = datetime(origin_date.year, origin_date.month, origin_date.day, tzinfo=IST)
        dep_dt = origin_mid + timedelta(minutes=dep.dep_min)
        if dep_dt >= after_ist:
            kept.append(dep)
    return kept


class JsonTimetableRepo:
    """Offline TimetableRepo backed by JSON seeds and optional local cache file."""

    def __init__(
        self,
        trains_path: str | Path = DEFAULT_TRAINS_PATH,
        tiers_path: str | Path = DEFAULT_TIERS_PATH,
        cache_path: str | Path | None = None,
    ) -> None:
        self._trains_path = Path(trains_path)
        self._tiers_path = Path(tiers_path)
        self._cache_path = Path(cache_path) if cache_path is not None else None

        raw_trains = json.loads(self._trains_path.read_text(encoding="utf-8"))
        trains = [TrainMeta.from_dict(t) for t in raw_trains.get("trains", [])]
        self._trains_by_no: dict[str, TrainMeta] = {t.train_no: t for t in trains}
        self._pair_index: dict[str, list[PairDeparture]] = build_pair_departures(trains)

        raw_tiers = json.loads(self._tiers_path.read_text(encoding="utf-8"))
        tiers = [StationTier.from_dict(s) for s in raw_tiers.get("stations", [])]
        self._tiers_by_code: dict[str, StationTier] = {s.station_code: s for s in tiers}

        self._exceptions_by_train: dict[str, list[ExceptionRecord]] = {}
        self._exceptions_checked_at: dict[str, str] = {}
        self._effective_index: dict[tuple[str, str], list[PairDeparture]] = {}
        self._effective_checked_at: dict[tuple[str, str], str | None] = {}
        self._route_meta: dict[str, RouteMeta] = {}
        self._locks: dict[str, float] = {}

        if self._cache_path is not None and self._cache_path.exists():
            self._load_local_cache()

    def _load_local_cache(self) -> None:
        assert self._cache_path is not None
        try:
            data = json.loads(self._cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for key, items in data.get("lazy_pairs", {}).items():
            self._pair_index[key] = [PairDeparture.from_dict(i) for i in items]
        for key, meta in data.get("route_meta", {}).items():
            self._route_meta[key] = RouteMeta.from_dict(meta)
        for key, items in data.get("exceptions", {}).items():
            self._exceptions_by_train[key] = [ExceptionRecord.from_dict(i) for i in items]
        self._exceptions_checked_at.update(data.get("exceptions_checked_at", {}))

    def _persist_local_cache(self) -> None:
        if self._cache_path is None:
            return
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        lazy_pairs = {
            k: [d.to_dict() for d in v]
            for k, v in self._pair_index.items()
            if any(d.origin == "lazy" for d in v)
        }
        payload = {
            "lazy_pairs": lazy_pairs,
            "route_meta": {k: v.to_dict() for k, v in self._route_meta.items()},
            "exceptions": {
                k: [e.to_dict() for e in v]
                for k, v in self._exceptions_by_train.items()
            },
            "exceptions_checked_at": self._exceptions_checked_at,
        }
        self._cache_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def get_train(self, train_no: str) -> TrainMeta | None:
        return self._trains_by_no.get(str(train_no).strip())

    def list_trains(self) -> list[TrainMeta]:
        return list(self._trains_by_no.values())

    def get_departures(
        self,
        src: str,
        dst: str,
        after: datetime | None = None,
        service_date: date | None = None,
        *,
        now_ts: float | None = None,
    ) -> list[PairDeparture]:
        pair_key = f"{src.strip().upper()}#{dst.strip().upper()}"
        ts = now_ts if now_ts is not None else time.time()
        if service_date is not None:
            eff_key = (pair_key, service_date.isoformat())
            if eff_key in self._effective_index:
                deps = list(self._effective_index[eff_key])
                return _filter_after_and_date(deps, after, service_date)
        deps = [
            d
            for d in self._pair_index.get(pair_key, [])
            if d.expires_at is None or d.expires_at > ts
        ]
        return _filter_after_and_date(deps, after, service_date)

    def get_effective_departures(
        self, src: str, dst: str, service_date: date
    ) -> tuple[list[PairDeparture], str | None]:
        pair_key = f"{src.strip().upper()}#{dst.strip().upper()}"
        eff_key = (pair_key, service_date.isoformat())
        if eff_key in self._effective_index:
            return list(self._effective_index[eff_key]), self._effective_checked_at.get(eff_key)
        return [], None

    def get_pair_departures(
        self, src: str, dst: str, *, now_ts: float | None = None
    ) -> list[PairDeparture]:
        pair_key = f"{src.strip().upper()}#{dst.strip().upper()}"
        ts = now_ts if now_ts is not None else time.time()
        return [
            d
            for d in self._pair_index.get(pair_key, [])
            if d.expires_at is None or d.expires_at > ts
        ]

    def get_exceptions(
        self, train_no: str, service_date: date
    ) -> list[ExceptionRecord]:
        t_no = str(train_no).strip()
        s_date = service_date.isoformat()
        return [
            exc
            for exc in self._exceptions_by_train.get(t_no, [])
            if exc.date == s_date
        ]

    def get_exceptions_checked_at(self, train_no: str) -> str | None:
        return self._exceptions_checked_at.get(str(train_no).strip())

    def get_station_tier(self, station_code: str) -> StationTier | None:
        return self._tiers_by_code.get(station_code.strip().upper())

    def list_stations(self) -> list[StationTier]:
        return list(self._tiers_by_code.values())

    def runs_on(
        self, train_no: str, boarding_station: str, service_date: date
    ) -> RunsOnResult:
        t_no = str(train_no).strip()
        return _evaluate_runs_on(
            self.get_train(t_no),
            t_no,
            boarding_station,
            service_date,
            self.get_exceptions(t_no, service_date),
            self.get_exceptions_checked_at(t_no),
        )

    def save_exceptions(
        self,
        train_no: str,
        records: list[ExceptionRecord],
        exceptions_checked_at: str,
        *,
        expires_at_days: int = 7,
    ) -> None:
        t_no = str(train_no).strip()
        self._exceptions_by_train[t_no] = list(records)
        self._exceptions_checked_at[t_no] = exceptions_checked_at
        self._persist_local_cache()

    def save_effective_departures(
        self,
        src: str,
        dst: str,
        service_date: date,
        departures: list[PairDeparture],
        exceptions_checked_at: str,
        *,
        expires_at: int | None = None,
    ) -> None:
        pair_key = f"{src.strip().upper()}#{dst.strip().upper()}"
        eff_key = (pair_key, service_date.isoformat())
        self._effective_index[eff_key] = list(departures)
        self._effective_checked_at[eff_key] = exceptions_checked_at

    def save_lazy_departures(
        self,
        src: str,
        dst: str,
        departures: list[PairDeparture],
    ) -> None:
        pair_key = f"{src.strip().upper()}#{dst.strip().upper()}"
        self._pair_index[pair_key] = sorted(
            departures, key=lambda d: (d.dep_hhmm, d.train_no)
        )
        self._persist_local_cache()

    def get_route_meta(self, src: str, dst: str) -> RouteMeta | None:
        return self._route_meta.get(f"{src.strip().upper()}#{dst.strip().upper()}")

    def save_route_meta(self, meta: RouteMeta) -> None:
        self._route_meta[f"{meta.src}#{meta.dst}"] = meta
        self._persist_local_cache()

    def list_promote_candidates(self) -> list[str]:
        return sorted(
            key
            for key, meta in self._route_meta.items()
            if meta.promote_candidate
        )

    def acquire_route_lock(
        self, src: str, dst: str, *, ttl_sec: int = 15, now_ts: float | None = None
    ) -> bool:
        key = f"{src.strip().upper()}#{dst.strip().upper()}"
        ts = now_ts if now_ts is not None else time.time()
        existing = self._locks.get(key)
        if existing is not None and existing > ts:
            return False
        self._locks[key] = ts + ttl_sec
        return True

    def release_route_lock(self, src: str, dst: str) -> None:
        self._locks.pop(f"{src.strip().upper()}#{dst.strip().upper()}", None)


def _normalize_ddb_value(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal numbers into ints/floats."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, list):
        return [_normalize_ddb_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize_ddb_value(v) for k, v in value.items()}
    return value


class DynamoTimetableRepo:
    """AWS DynamoDB implementation of TimetableRepo."""

    def __init__(
        self,
        table_name: str | None = None,
        *,
        table: Any = None,
        region_name: str | None = None,
        endpoint_url: str | None = None,
    ) -> None:
        self._table_name = table_name or os.environ.get(
            "TIMETABLE_TABLE", DEFAULT_TIMETABLE_TABLE
        )
        if table is not None:
            self._table = table
        else:
            import boto3  # lazy import so offline JSON mode never requires boto3

            resource = boto3.resource(
                "dynamodb",
                region_name=region_name or os.environ.get("AWS_REGION"),
                endpoint_url=endpoint_url,
            )
            self._table = resource.Table(self._table_name)

    def get_train(self, train_no: str) -> TrainMeta | None:
        t_no = str(train_no).strip()
        resp = self._table.get_item(Key={"PK": f"TRAIN#{t_no}", "SK": "META"})
        raw = resp.get("Item")
        if not raw:
            return None
        return TrainMeta.from_dict(_normalize_ddb_value(raw))

    def get_departures(
        self,
        src: str,
        dst: str,
        after: datetime | None = None,
        service_date: date | None = None,
        *,
        now_ts: float | None = None,
    ) -> list[PairDeparture]:
        if service_date is not None:
            eff, _ = self.get_effective_departures(src, dst, service_date)
            if eff:
                return _filter_after_and_date(eff, after, service_date)
        pair_deps = self.get_pair_departures(src, dst, now_ts=now_ts)
        return _filter_after_and_date(pair_deps, after, service_date)

    def get_effective_departures(
        self, src: str, dst: str, service_date: date
    ) -> tuple[list[PairDeparture], str | None]:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        pk = f"EFFECTIVE#{src_u}#{dst_u}"
        prefix = f"{service_date.isoformat()}#"
        items = self._query_pk(pk, sk_prefix=prefix)
        results: list[PairDeparture] = []
        checked_at: str | None = None
        for raw in items:
            item = _normalize_ddb_value(raw)
            checked_at = checked_at or item.get("exceptions_checked_at")
            results.append(self._item_to_pair_departure(src_u, dst_u, item, is_effective=True))
        results.sort(key=lambda d: (d.dep_hhmm, d.train_no))
        return results, checked_at

    def get_pair_departures(
        self, src: str, dst: str, *, now_ts: float | None = None
    ) -> list[PairDeparture]:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        ts = now_ts if now_ts is not None else time.time()
        items = self._query_pk(f"{src_u}#{dst_u}")
        results: list[PairDeparture] = []
        for raw in items:
            item = _normalize_ddb_value(raw)
            exp = item.get("expires_at")
            if exp is not None and int(exp) <= ts:
                continue
            results.append(self._item_to_pair_departure(src_u, dst_u, item, is_effective=False))
        results.sort(key=lambda d: (d.dep_hhmm, d.train_no))
        return results

    def get_exceptions(
        self, train_no: str, service_date: date
    ) -> list[ExceptionRecord]:
        t_no = str(train_no).strip()
        prefix = f"EXC#{service_date.isoformat()}#"
        items = self._query_pk(f"TRAIN#{t_no}", sk_prefix=prefix)
        return [
            ExceptionRecord.from_dict(_normalize_ddb_value(i))
            for i in items
            if str(i.get("SK", "")).startswith(prefix)
        ]

    def get_exceptions_checked_at(self, train_no: str) -> str | None:
        t_no = str(train_no).strip()
        resp = self._table.get_item(Key={"PK": f"TRAIN#{t_no}", "SK": "EXC_META"})
        item = resp.get("Item")
        return item.get("exceptions_checked_at") if item else None

    def get_station_tier(self, station_code: str) -> StationTier | None:
        code = station_code.strip().upper()
        resp = self._table.get_item(Key={"PK": f"STATION#{code}", "SK": "TIER"})
        raw = resp.get("Item")
        if not raw:
            return None
        return StationTier.from_dict(_normalize_ddb_value(raw))

    def list_stations(self) -> list[StationTier]:
        items: list[dict[str, Any]] = []
        scan_kwargs: dict[str, Any] = {
            "FilterExpression": "begins_with(#pk, :prefix) AND #sk = :sk",
            "ExpressionAttributeNames": {"#pk": "PK", "#sk": "SK"},
            "ExpressionAttributeValues": {":prefix": "STATION#", ":sk": "TIER"},
        }
        while True:
            resp = self._table.scan(**scan_kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
            scan_kwargs["ExclusiveStartKey"] = last_key
        tiers = [StationTier.from_dict(_normalize_ddb_value(i)) for i in items]
        tiers.sort(key=lambda s: s.station_code)
        return tiers

    def runs_on(
        self, train_no: str, boarding_station: str, service_date: date
    ) -> RunsOnResult:
        t_no = str(train_no).strip()
        return _evaluate_runs_on(
            self.get_train(t_no),
            t_no,
            boarding_station,
            service_date,
            self.get_exceptions(t_no, service_date),
            self.get_exceptions_checked_at(t_no),
        )

    def save_exceptions(
        self,
        train_no: str,
        records: list[ExceptionRecord],
        exceptions_checked_at: str,
        *,
        expires_at_days: int = 7,
    ) -> None:
        t_no = str(train_no).strip()
        self._table.put_item(
            Item={
                "PK": f"TRAIN#{t_no}",
                "SK": "EXC_META",
                "train_no": t_no,
                "exceptions_checked_at": exceptions_checked_at,
            }
        )
        with self._table.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
            for rec in records:
                d = date.fromisoformat(rec.date) + timedelta(days=expires_at_days)
                ttl = int(datetime(d.year, d.month, d.day, tzinfo=IST).timestamp())
                batch.put_item(
                    Item={
                        "PK": f"TRAIN#{t_no}",
                        "SK": f"EXC#{rec.date}#{rec.type}",
                        "exceptions_checked_at": exceptions_checked_at,
                        "expires_at": ttl,
                        **rec.to_dict(),
                    }
                )

    def save_effective_departures(
        self,
        src: str,
        dst: str,
        service_date: date,
        departures: list[PairDeparture],
        exceptions_checked_at: str,
        *,
        expires_at: int | None = None,
    ) -> None:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        s_date = service_date.isoformat()
        with self._table.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
            for dep in departures:
                item: dict[str, Any] = {
                    "PK": f"EFFECTIVE#{src_u}#{dst_u}",
                    "SK": f"{s_date}#{dep.dep_hhmm}#{dep.train_no}",
                    "item_type": "EFFECTIVE_DAY",
                    "src": src_u,
                    "dst": dst_u,
                    "train_no": dep.train_no,
                    "name": dep.name,
                    "train_type": dep.train_type,
                    "dep": format_hh_colon_mm(dep.dep_min),
                    "arr": format_hh_colon_mm(dep.arr_min),
                    "dep_hhmm": dep.dep_hhmm,
                    "dep_min": dep.dep_min,
                    "arr_min": dep.arr_min,
                    "travel_min": dep.travel_min,
                    "runs_on": list(dep.runs_on),
                    "day_offset": dep.day_offset,
                    "origin": "precomputed",
                    "exceptions_checked_at": exceptions_checked_at,
                }
                if expires_at is not None:
                    item["expires_at"] = expires_at
                batch.put_item(Item=item)

    def save_lazy_departures(
        self,
        src: str,
        dst: str,
        departures: list[PairDeparture],
    ) -> None:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        with self._table.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
            for dep in departures:
                item: dict[str, Any] = {
                    "PK": f"{src_u}#{dst_u}",
                    "SK": f"{dep.dep_hhmm}#{dep.train_no}",
                    "item_type": "PAIR_INDEX",
                    "src": src_u,
                    "dst": dst_u,
                    "train_no": dep.train_no,
                    "name": dep.name,
                    "train_type": dep.train_type,
                    "dep": format_hh_colon_mm(dep.dep_min),
                    "arr": format_hh_colon_mm(dep.arr_min),
                    "dep_hhmm": dep.dep_hhmm,
                    "dep_min": dep.dep_min,
                    "arr_min": dep.arr_min,
                    "travel_min": dep.travel_min,
                    "runs_on": list(dep.runs_on),
                    "day_offset": dep.day_offset,
                    "origin": "lazy",
                    "fetched_at": dep.fetched_at,
                }
                if dep.expires_at is not None:
                    item["expires_at"] = dep.expires_at
                batch.put_item(Item=item)

    def get_route_meta(self, src: str, dst: str) -> RouteMeta | None:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        resp = self._table.get_item(Key={"PK": f"ROUTE#{src_u}#{dst_u}", "SK": "META"})
        raw = resp.get("Item")
        if not raw:
            return None
        return RouteMeta.from_dict(_normalize_ddb_value(raw))

    def save_route_meta(self, meta: RouteMeta) -> None:
        self._table.put_item(
            Item={
                "PK": f"ROUTE#{meta.src}#{meta.dst}",
                "SK": "META",
                **meta.to_dict(),
            }
        )

    def list_promote_candidates(self) -> list[str]:
        items: list[dict[str, Any]] = []
        scan_kwargs: dict[str, Any] = {
            "FilterExpression": "begins_with(#pk, :prefix) AND #sk = :sk",
            "ExpressionAttributeNames": {"#pk": "PK", "#sk": "SK"},
            "ExpressionAttributeValues": {":prefix": "ROUTE#", ":sk": "META"},
        }
        while True:
            resp = self._table.scan(**scan_kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
            scan_kwargs["ExclusiveStartKey"] = last_key
        candidates = []
        for raw in items:
            item = _normalize_ddb_value(raw)
            if item.get("promote_candidate"):
                candidates.append(f"{item['src']}#{item['dst']}")
        return sorted(candidates)

    def acquire_route_lock(
        self, src: str, dst: str, *, ttl_sec: int = 15, now_ts: float | None = None
    ) -> bool:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        ts = int(now_ts if now_ts is not None else time.time())
        try:
            self._table.put_item(
                Item={
                    "PK": f"LOCK#ROUTE#{src_u}#{dst_u}",
                    "SK": "LOCK",
                    "expires_at": ts + ttl_sec,
                },
                ConditionExpression="attribute_not_exists(PK) OR expires_at < :now",
                ExpressionAttributeValues={":now": ts},
            )
            return True
        except Exception as exc:
            err_code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if err_code == "ConditionalCheckFailedException":
                return False
            raise

    def release_route_lock(self, src: str, dst: str) -> None:
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        try:
            self._table.delete_item(
                Key={"PK": f"LOCK#ROUTE#{src_u}#{dst_u}", "SK": "LOCK"}
            )
        except Exception as exc:
            LOGGER.debug("Ignoring release_route_lock error: %s", exc)

    def _item_to_pair_departure(
        self, src_u: str, dst_u: str, item: dict[str, Any], *, is_effective: bool
    ) -> PairDeparture:
        sk = str(item.get("SK", ""))
        parts = sk.split("#")
        if is_effective and len(parts) >= 2:
            dep_hhmm = parts[1]
        elif "#" in sk:
            dep_hhmm = parts[0]
        else:
            dep_hhmm = str(item.get("dep_hhmm", ""))

        exp = item.get("expires_at")
        return PairDeparture(
            src=src_u,
            dst=dst_u,
            train_no=str(item["train_no"]),
            name=str(item["name"]),
            train_type=str(item["train_type"]).upper(),
            dep_hhmm=dep_hhmm,
            dep_min=int(item["dep_min"]),
            arr_min=int(item["arr_min"]),
            travel_min=int(item["travel_min"]),
            runs_on=tuple(bool(x) for x in item["runs_on"]),
            day_offset=int(item["day_offset"]),
            origin=str(item.get("origin", "precomputed" if is_effective else "seed")),
            fetched_at=item.get("fetched_at"),
            expires_at=int(exp) if exp is not None else None,
            exceptions_checked_at=item.get("exceptions_checked_at"),
        )

    def _query_pk(self, pk: str, sk_prefix: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        expr = "#pk = :pk"
        names = {"#pk": "PK"}
        values: dict[str, Any] = {":pk": pk}
        if sk_prefix is not None:
            expr = "#pk = :pk AND begins_with(#sk, :sk_prefix)"
            names["#sk"] = "SK"
            values[":sk_prefix"] = sk_prefix
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": expr,
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
        }
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        return items
