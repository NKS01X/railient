"""Idempotent DynamoDB loader for FOG MODE timetable, station tiers, and station state."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from backend.core.timetable_repo import (
    DEFAULT_TIERS_PATH,
    DEFAULT_TIMETABLE_TABLE,
    DEFAULT_TRAINS_PATH,
    build_pair_departures,
    format_hh_colon_mm,
)
from backend.core.types import StationTier, TrainMeta

LOGGER = logging.getLogger(__name__)

DEFAULT_STATION_STATE_TABLE = "fog_mode_station_state"
DEFAULT_LOCAL_ENDPOINT = "http://localhost:8000"


def build_seed_items(
    trains_path: Path = DEFAULT_TRAINS_PATH,
    tiers_path: Path = DEFAULT_TIERS_PATH,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build DynamoDB items for TIMETABLE_TABLE and STATION_STATE_TABLE."""
    raw_trains = json.loads(trains_path.read_text(encoding="utf-8"))
    trains = [TrainMeta.from_dict(t) for t in raw_trains.get("trains", [])]

    raw_tiers = json.loads(tiers_path.read_text(encoding="utf-8"))
    tiers = [StationTier.from_dict(s) for s in raw_tiers.get("stations", [])]

    timetable_items: list[dict[str, Any]] = []

    # 1. PairIndex items: PK = "SRC#DST", SK = "<dep_hhmm>#<train_no>"
    pair_map = build_pair_departures(trains)
    for pair_key, departures in sorted(pair_map.items()):
        for dep in departures:
            timetable_items.append(
                {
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
                    "fetched_at": None,
                }
            )

    # 2. TrainMeta items: PK = "TRAIN#<train_no>", SK = "META"
    for train in trains:
        timetable_items.append(
            {
                "PK": f"TRAIN#{train.train_no}",
                "SK": "META",
                "item_type": "TRAIN_META",
                **train.to_dict(),
            }
        )

    # 3. StationTier items: PK = "STATION#<code>", SK = "TIER"
    station_state_items: list[dict[str, Any]] = []
    for tier in tiers:
        timetable_items.append(
            {
                "PK": f"STATION#{tier.station_code}",
                "SK": "TIER",
                "item_type": "STATION_TIER",
                **tier.to_dict(),
            }
        )
        station_state_items.append(
            {
                "PK": f"STATION#{tier.station_code}",
                "SK": "STATE",
                "station_code": tier.station_code,
                "last_poll_ok_at": None,
                "train_delays": {},
            }
        )

    return timetable_items, station_state_items


def ensure_tables_exist(client: Any, timetable_table: str, station_state_table: str) -> None:
    """Create PK/SK tables when running against DynamoDB Local or moto."""
    existing = set(client.list_tables().get("TableNames", []))
    for name in (timetable_table, station_state_table):
        if name in existing:
            continue
        LOGGER.info("Creating DynamoDB table %s", name)
        client.create_table(
            TableName=name,
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=name)


def seed_tables(
    timetable_table_obj: Any,
    station_state_table_obj: Any,
    timetable_items: list[dict[str, Any]],
    station_state_items: list[dict[str, Any]],
    *, missing_only: bool = False,
) -> tuple[int, int]:
    """Idempotently seed timetable items and initialize missing station state items."""
    if missing_only:
        inserted = insert_missing(timetable_table_obj, timetable_items)
    else:
        with timetable_table_obj.batch_writer(overwrite_by_pkeys=["PK", "SK"]) as batch:
            for item in timetable_items:
                batch.put_item(Item=item)
        inserted = len(timetable_items)
    return inserted, insert_missing(station_state_table_obj, station_state_items)


def insert_missing(table, items):
    count = 0
    for item in items:
        try:
            table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
            count += 1
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code != "ConditionalCheckFailedException":
                raise
    return count


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotently seed FOG MODE DynamoDB tables from JSON seed files."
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
    parser.add_argument(
        "--timetable-table",
        default=os.environ.get("TIMETABLE_TABLE", DEFAULT_TIMETABLE_TABLE),
        help="DynamoDB timetable table name (env: TIMETABLE_TABLE).",
    )
    parser.add_argument(
        "--station-state-table",
        default=os.environ.get("STATION_STATE_TABLE", DEFAULT_STATION_STATE_TABLE),
        help="DynamoDB station state table name (env: STATION_STATE_TABLE).",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="Target DynamoDB Local (or moto if --moto is passed).",
    )
    parser.add_argument(
        "--moto",
        action="store_true",
        help="Use in-process moto mock_aws for ephemeral local verification.",
    )
    parser.add_argument(
        "--endpoint-url",
        default=None,
        help=f"Custom DynamoDB endpoint URL (default with --local: {DEFAULT_LOCAL_ENDPOINT}).",
    )
    parser.add_argument(
        "--region",
        default=os.environ.get("AWS_REGION", "ap-south-1"),
        help="AWS region name (default: ap-south-1 or AWS_REGION).",
    )
    parser.add_argument(
        "--create-tables",
        action="store_true",
        help="Create tables if they do not exist (for --local or --moto).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and count items without contacting DynamoDB.",
    )
    parser.add_argument("--missing-only", action="store_true", help="Preserve existing timetable records.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)

    timetable_items, station_state_items = build_seed_items(
        trains_path=args.trains_path,
        tiers_path=args.tiers_path,
    )

    if args.dry_run:
        LOGGER.info(
            "[DRY-RUN] Would seed %d items into %s and up to %d initial state items into %s",
            len(timetable_items),
            args.timetable_table,
            len(station_state_items),
            args.station_state_table,
        )
        return 0

    try:
        import boto3
    except ImportError:
        LOGGER.error(
            "boto3 is required when not running with --dry-run. Install boto3 or pass --dry-run."
        )
        return 2

    endpoint_url = args.endpoint_url
    if args.local and not endpoint_url and not args.moto:
        endpoint_url = os.environ.get("DYNAMODB_ENDPOINT_URL", DEFAULT_LOCAL_ENDPOINT)

    if args.moto:
        try:
            from moto import mock_aws  # type: ignore[import-not-found]
        except ImportError:
            LOGGER.error("moto is not installed; install moto or use --local with DynamoDB Local.")
            return 2
        with mock_aws():
            return _execute_seed(args, boto3, endpoint_url=None, force_create=True,
                                 timetable_items=timetable_items,
                                 station_state_items=station_state_items)

    return _execute_seed(
        args,
        boto3,
        endpoint_url=endpoint_url,
        force_create=args.create_tables or args.local,
        timetable_items=timetable_items,
        station_state_items=station_state_items,
    )


def _execute_seed(
    args: argparse.Namespace,
    boto3_mod: Any,
    *,
    endpoint_url: str | None,
    force_create: bool,
    timetable_items: list[dict[str, Any]],
    station_state_items: list[dict[str, Any]],
) -> int:
    session_kwargs: dict[str, Any] = {"region_name": args.region}
    if endpoint_url:
        session_kwargs["endpoint_url"] = endpoint_url
        session_kwargs.setdefault("aws_access_key_id", os.environ.get("AWS_ACCESS_KEY_ID", "local"))
        session_kwargs.setdefault("aws_secret_access_key", os.environ.get("AWS_SECRET_ACCESS_KEY", "local"))

    client = boto3_mod.client("dynamodb", **session_kwargs)
    resource = boto3_mod.resource("dynamodb", **session_kwargs)

    if force_create:
        ensure_tables_exist(client, args.timetable_table, args.station_state_table)

    tt_table = resource.Table(args.timetable_table)
    ss_table = resource.Table(args.station_state_table)
    n_tt, n_ss = seed_tables(tt_table, ss_table, timetable_items, station_state_items, missing_only=args.missing_only)
    LOGGER.info(
        "Seeded %d items into %s; initialized %d new station states in %s",
        n_tt,
        args.timetable_table,
        n_ss,
        args.station_state_table,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
