"""Nightly exceptions refresh job (00:00 IST / 18:30 UTC) building 7-day effective view."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from backend.core.timetable_repo import (
    DEFAULT_CORRIDORS_PATH,
    DEFAULT_TIERS_PATH,
    DEFAULT_TIMETABLE_TABLE,
    DEFAULT_TRAINS_PATH,
    DynamoTimetableRepo,
    JsonTimetableRepo,
    format_hhmm,
)
from backend.core.types import IST, UTC, ExceptionRecord, PairDeparture
from backend.providers.ntes_live import NTESConfig, NTESLiveProvider

LOGGER = logging.getLogger(__name__)


def _apply_exceptions_to_departure(
    dep: PairDeparture,
    boarding_date: date,
    exceptions: list[ExceptionRecord],
    checked_at: str,
) -> PairDeparture | None:
    """Apply exceptions for `boarding_date` to a candidate PairDeparture.

    Returns None if the train does not run or is cancelled/diverted away from src/dst.
    """
    origin_date = boarding_date - timedelta(days=dep.day_offset)
    if len(dep.runs_on) != 7 or not dep.runs_on[origin_date.weekday()]:
        return None

    origin_midnight = datetime(
        origin_date.year, origin_date.month, origin_date.day, tzinfo=IST
    )
    updated = replace(dep, origin="precomputed", exceptions_checked_at=checked_at)

    for exc in exceptions:
        if exc.type in ("CANCELLED", "PARTIAL_CANCELLED"):
            return None
        if exc.type == "DIVERTED":
            detail_l = exc.detail.lower()
            if (
                f"skips {dep.src.lower()}" in detail_l
                or f"skips {dep.dst.lower()}" in detail_l
            ):
                return None
        elif exc.type == "RESCHEDULED":
            dep_dt = origin_midnight + timedelta(minutes=updated.dep_min)
            arr_dt = origin_midnight + timedelta(minutes=updated.arr_min)
            if exc.new_dep:
                dep_dt = datetime.fromisoformat(exc.new_dep).astimezone(IST)
            if exc.new_arr:
                arr_dt = datetime.fromisoformat(exc.new_arr).astimezone(IST)
            elif exc.new_dep:
                arr_dt = dep_dt + timedelta(minutes=updated.travel_min)
            new_dep_min = int((dep_dt - origin_midnight).total_seconds() // 60)
            new_arr_min = int((arr_dt - origin_midnight).total_seconds() // 60)
            updated = replace(
                updated,
                dep_hhmm=format_hhmm(new_dep_min),
                dep_min=new_dep_min,
                arr_min=new_arr_min,
                travel_min=max(1, new_arr_min - new_dep_min),
            )
    return updated


def run(event: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fetch exceptions for hot-corridor trains and build the 7-day effective view.

    Partial-failure tolerant: one failing train logs a warning, increments ERROR,
    and preserves last-known exceptions in the repository without aborting the job.
    """
    cfg = event or {}
    t0 = time.monotonic()
    dry_run = bool(cfg.get("dry_run", False))
    local = bool(cfg.get("local", False))
    days = int(cfg.get("days", 7))
    sleep_sec = float(cfg.get("sleep_sec", 0.0 if (dry_run or local) else 0.5))
    sleeper: Callable[[float], None] = cfg.get("sleeper", time.sleep)

    trains_path = Path(cfg.get("trains_path", DEFAULT_TRAINS_PATH))
    tiers_path = Path(cfg.get("tiers_path", DEFAULT_TIERS_PATH))
    corridors_path = Path(cfg.get("corridors_path", DEFAULT_CORRIDORS_PATH))

    start_date_raw = cfg.get("start_date")
    start_date = (
        date.fromisoformat(start_date_raw)
        if isinstance(start_date_raw, str)
        else (start_date_raw if isinstance(start_date_raw, date) else datetime.now(IST).date())
    )

    repo = cfg.get("repo")
    if repo is None:
        if dry_run or local:
            repo = JsonTimetableRepo(trains_path=trains_path, tiers_path=tiers_path)
        else:
            repo = DynamoTimetableRepo(
                table_name=cfg.get("timetable_table") or os.environ.get("TIMETABLE_TABLE", DEFAULT_TIMETABLE_TABLE),
                endpoint_url=cfg.get("endpoint_url"),
            )

    provider = cfg.get("provider")
    owns_provider = False
    if provider is None:
        provider = NTESLiveProvider(
            config=NTESConfig(min_interval_sec=0.0 if (dry_run or local) else 1.0)
        )
        owns_provider = True

    try:
        corridors_data = json.loads(corridors_path.read_text(encoding="utf-8"))
        corridors = [
            (str(c["src"]).strip().upper(), str(c["dst"]).strip().upper())
            for c in corridors_data.get("corridors", [])
        ]

        # Collect all unique train numbers serving the hot corridors.
        hot_train_nos: set[str] = set()
        pair_departures: dict[tuple[str, str], list[PairDeparture]] = {}
        for src, dst in corridors:
            deps = repo.get_departures(src, dst)
            pair_departures[(src, dst)] = deps
            for d in deps:
                hot_train_nos.add(d.train_no)

        checked = 0
        none_count = 0
        found_count = 0
        error_count = 0
        checked_at_by_train: dict[str, str] = {}
        now_iso = datetime.now(UTC).isoformat()

        sorted_trains = sorted(hot_train_nos)
        for idx, train_no in enumerate(sorted_trains):
            if idx > 0 and sleep_sec > 0:
                sleeper(sleep_sec)
            checked += 1
            try:
                res = provider.exceptions(train_no)
            except Exception as exc:
                LOGGER.warning("Unexpected exception checking train %s: %s", train_no, exc)
                error_count += 1
                continue

            if res.status == "ERROR" or res.outcome == "ERROR":
                error_count += 1
                LOGGER.warning(
                    "Exceptions check failed for %s (%s); keeping last-known DynamoDB exceptions",
                    train_no,
                    res.detail,
                )
                continue

            checked_at_by_train[train_no] = res.exceptions_checked_at
            if res.outcome == "NONE":
                none_count += 1
            else:
                found_count += 1

            if not dry_run:
                save_exc = getattr(repo, "save_exceptions", None)
                if callable(save_exc):
                    save_exc(train_no, list(res.records), res.exceptions_checked_at)

        # Build 7-day effective view per hot corridor pair and date.
        effective_items = 0
        for day_offset in range(max(1, days)):
            target_date = start_date + timedelta(days=day_offset)
            ttl_ts = int(
                (
                    datetime(target_date.year, target_date.month, target_date.day, tzinfo=IST)
                    + timedelta(days=3)
                ).timestamp()
            )
            for (src, dst), base_deps in pair_departures.items():
                eff_deps: list[PairDeparture] = []
                for dep in base_deps:
                    excs = repo.get_exceptions(dep.train_no, target_date)
                    chk = checked_at_by_train.get(dep.train_no) or now_iso
                    eff = _apply_exceptions_to_departure(dep, target_date, excs, chk)
                    if eff is not None:
                        eff_deps.append(eff)
                effective_items += len(eff_deps)
                if not dry_run:
                    save_eff = getattr(repo, "save_effective_departures", None)
                    if callable(save_eff):
                        save_eff(
                            src,
                            dst,
                            target_date,
                            eff_deps,
                            now_iso,
                            expires_at=ttl_ts,
                        )

        promote_candidates: list[str] = []
        list_prom = getattr(repo, "list_promote_candidates", None)
        if callable(list_prom):
            promote_candidates = list(list_prom())
            if promote_candidates:
                LOGGER.info("Promotion candidates: %s", promote_candidates)

        duration_ms = int((time.monotonic() - t0) * 1000)
        summary = {
            "job": "nightly_exceptions",
            "status": "PARTIAL_ERROR" if error_count > 0 else "OK",
            "dry_run": dry_run,
            "checked": checked,
            "NONE": none_count,
            "FOUND": found_count,
            "ERROR": error_count,
            "effective_days": days,
            "effective_items": effective_items,
            "promote_candidates": promote_candidates,
            "duration_ms": duration_ms,
        }
        LOGGER.info(
            "Job nightly summary: checked=%d NONE=%d FOUND=%d ERROR=%d effective_days=%d effective_items=%d",
            summary["checked"],
            summary["NONE"],
            summary["FOUND"],
            summary["ERROR"],
            summary["effective_days"],
            summary["effective_items"],
        )
        return summary
    finally:
        if owns_provider and hasattr(provider, "close"):
            provider.close()


def lambda_handler(event: dict[str, Any] | None, context: Any) -> dict[str, Any]:
    """AWS Lambda entrypoint for 00:00 IST (18:30 UTC) nightly EventBridge schedule."""
    return run(event)
