"""Weekly full refresh job for base hot-corridor timetable in DynamoDB."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from backend.core.timetable_repo import (
    DEFAULT_CORRIDORS_PATH,
    DEFAULT_TIERS_PATH,
    DEFAULT_TIMETABLE_TABLE,
    DEFAULT_TRAINS_PATH,
    DynamoTimetableRepo,
    JsonTimetableRepo,
    build_pair_departures,
    format_hh_colon_mm,
)
from backend.core.types import UTC, StationTier, TrainMeta

LOGGER = logging.getLogger(__name__)


def run(event: dict[str, Any] | None = None) -> dict[str, Any]:
    """Refresh base TrainMeta, PairIndex, and StationTier items for hot corridors.

    No AWS-specific APIs are called inside `run()` when `dry_run=True` or when a
    `repo` is injected in `event`.
    """
    cfg = event or {}
    t0 = time.monotonic()
    dry_run = bool(cfg.get("dry_run", False))
    local = bool(cfg.get("local", False))
    trains_path = Path(cfg.get("trains_path", DEFAULT_TRAINS_PATH))
    tiers_path = Path(cfg.get("tiers_path", DEFAULT_TIERS_PATH))
    corridors_path = Path(cfg.get("corridors_path", DEFAULT_CORRIDORS_PATH))

    raw_corridors = json.loads(corridors_path.read_text(encoding="utf-8"))
    corridors = raw_corridors.get("corridors", [])

    raw_trains = json.loads(trains_path.read_text(encoding="utf-8"))
    trains = [TrainMeta.from_dict(t) for t in raw_trains.get("trains", [])]

    raw_tiers = json.loads(tiers_path.read_text(encoding="utf-8"))
    tiers = [StationTier.from_dict(s) for s in raw_tiers.get("stations", [])]

    pair_map = build_pair_departures(trains, origin="seed")
    hot_keys = {f"{c['src'].upper()}#{c['dst'].upper()}" for c in corridors}
    hot_pair_items = sum(len(pair_map.get(k, [])) for k in hot_keys)

    repo = cfg.get("repo")
    if repo is None:
        if dry_run:
            repo = JsonTimetableRepo(trains_path=trains_path, tiers_path=tiers_path)
        else:
            endpoint_url = (
                cfg.get("endpoint_url")
                or (os.environ.get("DYNAMODB_ENDPOINT_URL", "http://localhost:8000") if local else None)
            )
            repo = DynamoTimetableRepo(
                table_name=cfg.get("timetable_table") or os.environ.get("TIMETABLE_TABLE", DEFAULT_TIMETABLE_TABLE),
                endpoint_url=endpoint_url,
            )

    promote_candidates: list[str] = []
    list_prom = getattr(repo, "list_promote_candidates", None)
    if callable(list_prom):
        promote_candidates = list(list_prom())
        if promote_candidates:
            LOGGER.info("Promotion candidates ready for hot_corridors review: %s", promote_candidates)

    if not dry_run and isinstance(repo, DynamoTimetableRepo):
        table = repo._table
        with table.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
            for pair_key, deps in pair_map.items():
                for dep in deps:
                    batch.put_item(
                        Item={
                            "PK": pair_key,
                            "SK": f"{dep.dep_hhmm}#{dep.train_no}",
                            "item_type": "PAIR_INDEX",
                            "src": dep.src,
                            "dst": dep.dst,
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
                            "origin": "seed",
                        }
                    )
            for train in trains:
                batch.put_item(
                    Item={
                        "PK": f"TRAIN#{train.train_no}",
                        "SK": "META",
                        "item_type": "TRAIN_META",
                        **train.to_dict(),
                    }
                )
            for tier in tiers:
                batch.put_item(
                    Item={
                        "PK": f"STATION#{tier.station_code}",
                        "SK": "TIER",
                        "item_type": "STATION_TIER",
                        **tier.to_dict(),
                    }
                )

    duration_ms = int((time.monotonic() - t0) * 1000)
    summary = {
        "job": "weekly_refresh",
        "status": "OK",
        "dry_run": dry_run,
        "corridors": len(corridors),
        "trains": len(trains),
        "hot_pair_items": hot_pair_items,
        "all_pair_items": sum(len(v) for v in pair_map.values()),
        "stations": len(tiers),
        "promote_candidates": promote_candidates,
        "errors": 0,
        "duration_ms": duration_ms,
    }
    LOGGER.info(
        "Job weekly summary: corridors=%d trains=%d pair_items=%d stations=%d errors=%d",
        summary["corridors"],
        summary["trains"],
        summary["all_pair_items"],
        summary["stations"],
        summary["errors"],
    )
    return summary


def lambda_handler(event: dict[str, Any] | None, context: Any) -> dict[str, Any]:
    """AWS Lambda entrypoint for weekly EventBridge schedule."""
    return run(event)
