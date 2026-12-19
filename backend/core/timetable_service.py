"""Hybrid TimetableService: precomputed hot corridors + lazy read-through cache."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from backend.core.timetable_repo import (
    DEFAULT_CORRIDORS_PATH,
    TimetableRepo,
    format_hhmm,
)
from backend.core.types import (
    UTC,
    ExceptionRecord,
    PairDeparture,
    RouteMeta,
    RouteResult,
    RunsOnResult,
    StationTier,
    TrainMeta,
)

LOGGER = logging.getLogger(__name__)


@runtime_checkable
class RouteSource(Protocol):
    """Upstream source adapter for lazy (non-hot-corridor) route lookups."""

    def fetch_route(
        self, src: str, dst: str, service_date: date
    ) -> list[PairDeparture]:
        """Return scheduled departures for (src, dst) on `service_date`, or [] if none."""
        ...


@dataclass(frozen=True)
class TimetableServiceConfig:
    """TTL, negative-cache, stampede-lock, and promotion thresholds."""

    lazy_ttl_sec: int = 7 * 86400
    negative_ttl_sec: int = 3600
    lock_ttl_sec: int = 15
    lock_wait_sec: float = 0.05
    lock_wait_attempts: int = 6
    promote_threshold: int = 3
    promote_window_sec: int = 7 * 86400
    corridors_path: Path = DEFAULT_CORRIDORS_PATH


def _parse_hhmm_minutes(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if ":" not in text:
        return None
    parts = text.split(":", 1)
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        return None


class NTESRouteSource:
    """RouteSource adapter backed by ntes-client==0.1.3 trains_between()."""

    def __init__(self, ntes_client: Any | None = None) -> None:
        self._ntes_client = ntes_client

    def _get_client(self) -> Any | None:
        if self._ntes_client is not None:
            return self._ntes_client
        try:
            from ntes import NTESClient  # type: ignore[import-not-found]

            self._ntes_client = NTESClient()
            return self._ntes_client
        except Exception:
            return None

    def fetch_route(
        self, src: str, dst: str, service_date: date
    ) -> list[PairDeparture]:
        client = self._get_client()
        if client is None:
            return []
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        raw = client.trains_between(src_u, dst_u)
        rows = raw.get("Trains", raw.get("trains", raw)) if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise ValueError("unexpected NTES route response")

        departures: list[PairDeparture] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            if "TrainNumber" in item:
                from backend.providers.ntes_schedule import parse_days_of_run
                if item.get("FromStation", src_u) != src_u or item.get("toStation", dst_u) != dst_u:
                    continue
                days = parse_days_of_run(item.get("DayOfRun"))
                if not days:
                    continue
                item = dict(
                    item, train_no=item["TrainNumber"], name=item.get("TrainName"),
                    train_type=item.get("TrainType"), dep=item.get("DepTimeFrom"),
                    arr=item.get("ArrTimeTo"), runs_on=days,
                )
            train_no = str(item.get("train_no") or item.get("trainNo") or "").strip()
            name = str(item.get("name") or item.get("trainName") or "").strip()
            train_type = str(item.get("train_type") or item.get("trainType") or "EXP").upper()
            dep_min = _parse_hhmm_minutes(item.get("dep") or item.get("departure"))
            arr_min = _parse_hhmm_minutes(item.get("arr") or item.get("arrival"))
            if not train_no or dep_min is None or arr_min is None:
                continue
            duration = _parse_hhmm_minutes(item.get("TravelTime"))
            if duration and duration > 0:
                arr_min = dep_min + duration
            elif arr_min <= dep_min:
                arr_min += 1440
            runs_on = item.get("runs_on")
            if not isinstance(runs_on, (list, tuple)) or len(runs_on) != 7:
                runs_on = [True] * 7
            departures.append(
                PairDeparture(
                    src=src_u,
                    dst=dst_u,
                    train_no=train_no,
                    name=name or f"Train {train_no}",
                    train_type=train_type,
                    dep_hhmm=format_hhmm(dep_min),
                    dep_min=dep_min,
                    arr_min=arr_min,
                    travel_min=arr_min - dep_min,
                    runs_on=tuple(bool(x) for x in runs_on),
                    day_offset=int(item.get("day_offset", 0)),
                    origin="lazy",
                )
            )
        departures.sort(key=lambda d: (d.dep_hhmm, d.train_no))
        return departures


def load_hot_corridor_pairs(corridors_path: Path = DEFAULT_CORRIDORS_PATH) -> set[tuple[str, str]]:
    """Load precomputed hot (src, dst) pairs from data/corridors.json."""
    if not corridors_path.exists():
        return set()
    try:
        data = json.loads(corridors_path.read_text(encoding="utf-8"))
        return {
            (str(c["src"]).strip().upper(), str(c["dst"]).strip().upper())
            for c in data.get("corridors", [])
            if c.get("src") and c.get("dst")
        }
    except (OSError, json.JSONDecodeError, KeyError) as exc:
        LOGGER.warning("Failed to read corridors.json (%s): %s", corridors_path, exc)
        return set()


class TimetableService:
    """Unified timetable facade combining precomputed corridors and lazy RouteSource."""

    def __init__(
        self,
        repo: TimetableRepo,
        route_sources: list[RouteSource] | None = None,
        config: TimetableServiceConfig = TimetableServiceConfig(),
        *,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.stored_timetable: TimetableRepo | None = None
        self._repo = repo
        self._route_sources = list(route_sources) if route_sources is not None else []
        self._config = config
        self._clock = clock
        self._sleeper = sleeper
        self._hot_pairs = load_hot_corridor_pairs(config.corridors_path)
        self._process_lock = threading.Lock()

    def get_train(self, train_no: str) -> TrainMeta | None:
        return self._repo.get_train(train_no)

    def get_exceptions(
        self, train_no: str, service_date: date
    ) -> list[ExceptionRecord]:
        return self._repo.get_exceptions(train_no, service_date)

    def get_station_tier(self, station_code: str) -> StationTier | None:
        return self._repo.get_station_tier(station_code)

    def runs_on(
        self, train_no: str, boarding_station: str, service_date: date
    ) -> RunsOnResult:
        return self._repo.runs_on(train_no, boarding_station, service_date)

    def promote_candidates(self) -> list[str]:
        """Return lazy routes that crossed the hit-count promotion threshold."""
        list_fn = getattr(self._repo, "list_promote_candidates", None)
        if callable(list_fn):
            return list(list_fn())
        return []

    def resolve_route(
        self, src: str, dst: str, service_date: date
    ) -> RouteResult:
        """Resolve departures for (src, dst) using precomputed or lazy read-through cache."""
        src_u = src.strip().upper()
        dst_u = dst.strip().upper()
        s_date = service_date.isoformat()
        now_ts = self._clock()
        now_dt = datetime.fromtimestamp(now_ts, tz=UTC)
        now_iso = now_dt.isoformat()

        if not src_u or not dst_u or src_u == dst_u:
            return RouteResult(
                src=src_u,
                dst=dst_u,
                service_date=s_date,
                status="NOT_FOUND",
                departures=(),
                origin="precomputed",
                source="not_found_cache",
                cache_hit=False,
                fetched_at=None,
                detail="Invalid or identical src/dst stations",
            )

        # 1. Check precomputed effective day view or PairIndex cache
        cached = self._check_repo_cache(src_u, dst_u, service_date, now_ts, now_dt, now_iso)
        if cached is not None:
            return cached

        # 2. Stampede-protected lazy fetch (in-process lock + repo distributed lock)
        with self._process_lock:
            cached_again = self._check_repo_cache(
                src_u, dst_u, service_date, self._clock(), datetime.fromtimestamp(self._clock(), tz=UTC), datetime.fromtimestamp(self._clock(), tz=UTC).isoformat()
            )
            if cached_again is not None:
                return cached_again

            acquire_fn = getattr(self._repo, "acquire_route_lock", None)
            release_fn = getattr(self._repo, "release_route_lock", None)
            acquired = True
            if callable(acquire_fn):
                acquired = bool(
                    acquire_fn(
                        src_u,
                        dst_u,
                        ttl_sec=self._config.lock_ttl_sec,
                        now_ts=now_ts,
                    )
                )

            if not acquired:
                for _ in range(self._config.lock_wait_attempts):
                    self._sleeper(self._config.lock_wait_sec)
                    ts_retry = self._clock()
                    dt_retry = datetime.fromtimestamp(ts_retry, tz=UTC)
                    winner_result = self._check_repo_cache(
                        src_u, dst_u, service_date, ts_retry, dt_retry, dt_retry.isoformat()
                    )
                    if winner_result is not None:
                        return winner_result

            try:
                return self._fetch_from_sources_and_cache(
                    src_u, dst_u, service_date, now_ts, now_dt, now_iso
                )
            finally:
                if acquired and callable(release_fn):
                    release_fn(src_u, dst_u)

    def _check_repo_cache(
        self,
        src_u: str,
        dst_u: str,
        service_date: date,
        now_ts: float,
        now_dt: datetime,
        now_iso: str,
    ) -> RouteResult | None:
        s_date = service_date.isoformat()

        get_eff = getattr(self._repo, "get_effective_departures", None)
        if callable(get_eff):
            eff_deps, eff_checked_at = get_eff(src_u, dst_u, service_date)
            if eff_deps:
                return RouteResult(
                    src=src_u,
                    dst=dst_u,
                    service_date=s_date,
                    status="OK",
                    departures=tuple(eff_deps),
                    origin="precomputed",
                    source="precomputed",
                    cache_hit=True,
                    fetched_at=None,
                    exceptions_checked_at=eff_checked_at,
                    detail="Loaded from precomputed effective timetable",
                )

        get_pair = getattr(self._repo, "get_pair_departures", None)
        if callable(get_pair):
            pair_deps = get_pair(src_u, dst_u, now_ts=now_ts)
        else:
            pair_deps = self._repo.get_departures(src_u, dst_u)

        if pair_deps:
            is_precomputed = (src_u, dst_u) in self._hot_pairs or all(
                d.origin in ("seed", "precomputed") for d in pair_deps
            )
            if is_precomputed:
                return RouteResult(
                    src=src_u,
                    dst=dst_u,
                    service_date=s_date,
                    status="OK",
                    departures=tuple(pair_deps),
                    origin="precomputed",
                    source="precomputed",
                    cache_hit=True,
                    fetched_at=pair_deps[0].fetched_at,
                    exceptions_checked_at=pair_deps[0].exceptions_checked_at,
                    detail="Loaded from precomputed hot corridor PairIndex",
                )
            self._record_hit(src_u, dst_u, now_ts, now_dt, now_iso, last_lazy_fetch_at=pair_deps[0].fetched_at)
            return RouteResult(
                src=src_u,
                dst=dst_u,
                service_date=s_date,
                status="OK",
                departures=tuple(pair_deps),
                origin="lazy",
                source="cache",
                cache_hit=True,
                fetched_at=pair_deps[0].fetched_at,
                exceptions_checked_at=pair_deps[0].exceptions_checked_at,
                detail="Loaded from cached lazy route entry",
            )

        get_meta = getattr(self._repo, "get_route_meta", None)
        if callable(get_meta):
            meta = get_meta(src_u, dst_u)
            if meta is not None and meta.negative_until:
                try:
                    neg_dt = datetime.fromisoformat(meta.negative_until)
                    if neg_dt > now_dt:
                        return RouteResult(
                            src=src_u,
                            dst=dst_u,
                            service_date=s_date,
                            status="NOT_FOUND",
                            departures=(),
                            origin="lazy",
                            source="not_found_cache",
                            cache_hit=True,
                            fetched_at=meta.last_lazy_fetch_at,
                            detail=f"Negative cache hit until {meta.negative_until}",
                        )
                except ValueError:
                    pass

        return None

    def _fetch_from_sources_and_cache(
        self,
        src_u: str,
        dst_u: str,
        service_date: date,
        now_ts: float,
        now_dt: datetime,
        now_iso: str,
    ) -> RouteResult:
        s_date = service_date.isoformat()
        had_error = False
        last_error = ""
        found: list[PairDeparture] = []

        for source in self._route_sources:
            try:
                deps = source.fetch_route(src_u, dst_u, service_date)
                if deps:
                    found = list(deps)
                    break
            except Exception as exc:
                had_error = True
                last_error = str(exc) or exc.__class__.__name__
                LOGGER.warning(
                    "RouteSource %s failed for %s->%s: %s",
                    source.__class__.__name__,
                    src_u,
                    dst_u,
                    last_error,
                )

        if found:
            expires_at = int(now_ts) + self._config.lazy_ttl_sec
            tagged = [
                replace(
                    d,
                    src=src_u,
                    dst=dst_u,
                    origin="lazy",
                    fetched_at=now_iso,
                    expires_at=expires_at,
                )
                for d in found
            ]
            save_lazy = getattr(self._repo, "save_lazy_departures", None)
            if callable(save_lazy):
                save_lazy(src_u, dst_u, tagged)
            self._record_hit(src_u, dst_u, now_ts, now_dt, now_iso, last_lazy_fetch_at=now_iso)
            return RouteResult(
                src=src_u,
                dst=dst_u,
                service_date=s_date,
                status="OK",
                departures=tuple(tagged),
                origin="lazy",
                source="lazy",
                cache_hit=False,
                fetched_at=now_iso,
                detail="Resolved lazily from upstream RouteSource and cached",
            )

        if had_error and not self._route_sources:
            pass
        if had_error:
            return RouteResult(
                src=src_u,
                dst=dst_u,
                service_date=s_date,
                status="ERROR",
                departures=(),
                origin="lazy",
                source="lazy",
                cache_hit=False,
                fetched_at=now_iso,
                detail=f"Upstream RouteSource error: {last_error}",
            )

        # Honest NOT_FOUND -> negative cache briefly
        neg_until = (now_dt + timedelta(seconds=self._config.negative_ttl_sec)).isoformat()
        self._save_negative_meta(src_u, dst_u, now_iso, neg_until)
        return RouteResult(
            src=src_u,
            dst=dst_u,
            service_date=s_date,
            status="NOT_FOUND",
            departures=(),
            origin="lazy",
            source="lazy",
            cache_hit=False,
            fetched_at=now_iso,
            detail=f"No route found upstream; negative-cached until {neg_until}",
        )

    def _record_hit(
        self,
        src_u: str,
        dst_u: str,
        now_ts: float,
        now_dt: datetime,
        now_iso: str,
        *,
        last_lazy_fetch_at: str | None,
    ) -> None:
        get_meta = getattr(self._repo, "get_route_meta", None)
        save_meta = getattr(self._repo, "save_route_meta", None)
        if not callable(get_meta) or not callable(save_meta):
            return

        existing = get_meta(src_u, dst_u)
        window_reset = existing is None or not existing.window_start
        if not window_reset and existing is not None and existing.window_start:
            try:
                win_dt = datetime.fromisoformat(existing.window_start)
                if (now_dt - win_dt).total_seconds() > self._config.promote_window_sec:
                    window_reset = True
            except ValueError:
                window_reset = True

        if window_reset:
            hit_count = 1
            window_start = now_iso
            already_candidate = existing.promote_candidate if existing else False
        else:
            assert existing is not None
            hit_count = existing.hit_count + 1
            window_start = existing.window_start
            already_candidate = existing.promote_candidate

        promote = already_candidate or (hit_count >= self._config.promote_threshold)
        save_meta(
            RouteMeta(
                src=src_u,
                dst=dst_u,
                hit_count=hit_count,
                window_start=window_start,
                last_lazy_fetch_at=last_lazy_fetch_at or now_iso,
                negative_until=None,
                promote_candidate=promote,
            )
        )

    def _save_negative_meta(
        self, src_u: str, dst_u: str, now_iso: str, neg_until: str
    ) -> None:
        get_meta = getattr(self._repo, "get_route_meta", None)
        save_meta = getattr(self._repo, "save_route_meta", None)
        if not callable(get_meta) or not callable(save_meta):
            return
        existing = get_meta(src_u, dst_u)
        save_meta(
            RouteMeta(
                src=src_u,
                dst=dst_u,
                hit_count=existing.hit_count if existing else 0,
                window_start=existing.window_start if existing else now_iso,
                last_lazy_fetch_at=now_iso,
                negative_until=neg_until,
                promote_candidate=existing.promote_candidate if existing else False,
            )
        )
