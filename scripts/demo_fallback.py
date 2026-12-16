"""Tiny offline CLI to inspect ranked fallback trains via TimetableService."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from backend.core.fallback_finder import FallbackFinder
from backend.core.timetable_repo import (
    DEFAULT_TIERS_PATH,
    DEFAULT_TRAINS_PATH,
    JsonTimetableRepo,
)
from backend.core.timetable_service import TimetableService
from backend.core.types import IST, FallbackConfig

LOGGER = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find ranked fallback trains between two corridor stations."
    )
    parser.add_argument("--src", required=True, help="Boarding station code (e.g. CNB).")
    parser.add_argument("--dst", required=True, help="Destination station code (e.g. LKO).")
    parser.add_argument(
        "--after",
        required=True,
        help="Earliest boarding ISO-8601 datetime in IST (e.g. 2026-01-10T08:30).",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=3,
        help="Maximum fallback options to return (default: 3).",
    )
    parser.add_argument(
        "--exclude-train",
        action="append",
        default=[],
        help="Train number to exclude (repeatable, e.g. original missed train).",
    )
    parser.add_argument(
        "--include-pexp",
        action="store_true",
        help="Include PEXP trains instead of filtering them out.",
    )
    parser.add_argument(
        "--trains-path",
        type=Path,
        default=DEFAULT_TRAINS_PATH,
        help="Path to corridor_trains.json.",
    )
    parser.add_argument(
        "--tiers-path",
        type=Path,
        default=DEFAULT_TIERS_PATH,
        help="Path to station_tiers.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)

    try:
        after_dt = datetime.fromisoformat(args.after)
        if after_dt.tzinfo is None:
            after_dt = after_dt.replace(tzinfo=IST)
        else:
            after_dt = after_dt.astimezone(IST)
    except ValueError as exc:
        LOGGER.error("Invalid --after datetime '%s': %s", args.after, exc)
        return 2

    repo = JsonTimetableRepo(trains_path=args.trains_path, tiers_path=args.tiers_path)
    service = TimetableService(repo)
    config = FallbackConfig(
        exclude_types=() if args.include_pexp else ("PEXP",),
    )
    finder = FallbackFinder(service, config=config)
    options = finder.find(
        src=args.src,
        dst=args.dst,
        after=after_dt,
        service_date=after_dt.date(),
        max_results=args.max_results,
        exclude_train_nos=set(args.exclude_train),
    )

    payload = [opt.to_dict() for opt in options]
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
