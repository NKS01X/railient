"""Next-service fallback train ranker backed by hybrid TimetableService."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from backend.core.timetable_service import TimetableService
from backend.core.types import (
    IST,
    FallbackConfig,
    FallbackOption,
    PairDeparture,
)

LOGGER = logging.getLogger(__name__)


def _to_ist(dt: datetime) -> datetime:
    """Normalize a naive or tz-aware datetime to IST (+05:30)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _train_runs_on_boarding_date(dep: PairDeparture, boarding_date: date) -> bool:
    """Check whether `dep` operates on `boarding_date` at `dep.src`."""
    if len(dep.runs_on) != 7:
        return False
    origin_date = boarding_date - timedelta(days=dep.day_offset)
    return bool(dep.runs_on[origin_date.weekday()])


class FallbackFinder:
    """Finds and ranks alternative trains via TimetableService (precomputed + lazy)."""

    def __init__(
        self,
        timetable_service: TimetableService,
        config: FallbackConfig = FallbackConfig(),
    ) -> None:
        self._service = timetable_service
        self._config = config

    def find(
        self,
        src: str,
        dst: str,
        after: datetime,
        service_date: date,
        max_results: int = 3,
        exclude_train_nos: set[str] | frozenset[str] = frozenset(),
    ) -> list[FallbackOption]:
        """Return up to `max_results` fallback options ranked by earliest arrival."""
        if max_results <= 0:
            return []

        try:
            src_u = src.strip().upper()
            dst_u = dst.strip().upper()
            if not src_u or not dst_u or src_u == dst_u:
                return []

            after_ist = _to_ist(after)
            min_board_dt = after_ist + timedelta(
                minutes=max(0, self._config.min_board_buffer_min)
            )
            excluded_types = {t.strip().upper() for t in self._config.exclude_types}
            excluded_trains = {str(t).strip() for t in exclude_train_nos}

            candidates: list[
                tuple[datetime, int, str, PairDeparture, datetime, datetime, int, str, str, str | None]
            ] = []
            lookahead = max(0, self._config.max_lookahead_days)

            for day_shift in range(lookahead + 1):
                boarding_date = service_date + timedelta(days=day_shift)
                route_res = self._service.resolve_route(src_u, dst_u, boarding_date)
                if route_res.status in ("NOT_FOUND", "ERROR") or not route_res.departures:
                    if day_shift == 0 and route_res.status == "NOT_FOUND":
                        return []
                    continue

                for dep in route_res.departures:
                    if dep.train_no in excluded_trains:
                        continue
                    if dep.train_type.upper() in excluded_types:
                        continue
                    if not _train_runs_on_boarding_date(dep, boarding_date):
                        continue

                    origin_date = boarding_date - timedelta(days=dep.day_offset)
                    origin_midnight = datetime(
                        origin_date.year,
                        origin_date.month,
                        origin_date.day,
                        tzinfo=IST,
                    )
                    dep_dt = origin_midnight + timedelta(minutes=dep.dep_min)
                    arr_dt = origin_midnight + timedelta(minutes=dep.arr_min)
                    travel_min = dep.travel_min
                    note_suffix = ""

                    excs = self._service.get_exceptions(dep.train_no, boarding_date)
                    skip_train = False
                    checked_at = route_res.exceptions_checked_at or dep.exceptions_checked_at
                    for exc in excs:
                        checked_at = checked_at or exc.fetched_at
                        if exc.type in ("CANCELLED", "PARTIAL_CANCELLED"):
                            skip_train = True
                            break
                        if exc.type == "DIVERTED":
                            detail_l = exc.detail.lower()
                            if (
                                f"skips {src_u.lower()}" in detail_l
                                or f"skips {dst_u.lower()}" in detail_l
                            ):
                                skip_train = True
                                break
                            note_suffix = f"; diverted ({exc.detail})"
                        elif exc.type == "RESCHEDULED":
                            if exc.new_dep:
                                dep_dt = _to_ist(datetime.fromisoformat(exc.new_dep))
                            if exc.new_arr:
                                arr_dt = _to_ist(datetime.fromisoformat(exc.new_arr))
                            elif exc.new_dep:
                                arr_dt = dep_dt + timedelta(minutes=travel_min)
                            travel_min = max(
                                1, int((arr_dt - dep_dt).total_seconds() // 60)
                            )
                            note_suffix = "; rescheduled"

                    if skip_train or dep_dt < min_board_dt:
                        continue

                    wait_min = int((dep_dt - after_ist).total_seconds() // 60)
                    candidates.append(
                        (
                            arr_dt,
                            wait_min,
                            dep.train_no,
                            dep,
                            dep_dt,
                            arr_dt,
                            travel_min,
                            note_suffix,
                            route_res.origin,
                            checked_at,
                        )
                    )

            candidates.sort(key=lambda item: (item[0], item[1], item[2]))

            options: list[FallbackOption] = []
            for rank, (
                _,
                wait_min,
                _,
                dep,
                dep_dt,
                arr_dt,
                travel_min,
                note_suffix,
                origin,
                checked_at,
            ) in enumerate(candidates[:max_results], start=1):
                reason = (
                    f"{dep.train_type} arriving {arr_dt.strftime('%d %b %H:%M')} IST "
                    f"(wait {wait_min}m, travel {travel_min}m){note_suffix}"
                )
                options.append(
                    FallbackOption(
                        train_no=dep.train_no,
                        name=dep.name,
                        train_type=dep.train_type,
                        dep_at_src=dep_dt.isoformat(),
                        arr_at_dst=arr_dt.isoformat(),
                        wait_min=wait_min,
                        travel_min=travel_min,
                        runs_on_date=True,
                        rank=rank,
                        reason=reason,
                        origin=origin,  # type: ignore[arg-type]
                        exceptions_checked_at=checked_at,
                    )
                )
            return options
        except Exception as exc:  # pragma: no cover - defensive boundary guard
            LOGGER.warning("FallbackFinder.find failed safely: %s", exc)
            return []
