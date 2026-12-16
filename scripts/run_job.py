"""CLI entrypoint to invoke FOG MODE weekly or nightly refresh jobs locally."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from backend.jobs import nightly_exceptions, weekly_refresh
from backend.providers.ntes_live import NTESConfig, NTESLiveProvider

LOGGER = logging.getLogger(__name__)


class _LocalOfflineNTESClient:
    """Offline stub mimicking ntes-client==0.1.3 'No Exceptional Details' for --local runs."""

    def exceptions(self, train_no: str) -> dict[str, Any]:
        return {"AlertMsg": f"No Exceptional Details found for train {train_no} !!!"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run FOG MODE scheduled jobs locally or against DynamoDB."
    )
    parser.add_argument(
        "job",
        choices=["nightly", "weekly"],
        help="Which scheduled job to execute.",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="Use offline/local JSON seed and non-network local NTES client stub unless --live is set.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Call live NTES upstream instead of offline local stub.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute summaries and effective items without writing to DynamoDB.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Effective lookahead days for nightly job (default: 7).",
    )
    parser.add_argument(
        "--corridors",
        type=Path,
        default=Path("data/corridors.json"),
        help="Path to corridors.json.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)

    event: dict[str, Any] = {
        "local": args.local,
        "dry_run": args.dry_run,
        "days": args.days,
        "corridors_path": str(args.corridors),
    }

    if args.job == "weekly":
        summary = weekly_refresh.run(event)
    else:
        provider = None
        if args.local and not args.live:
            provider = NTESLiveProvider(
                config=NTESConfig(min_interval_sec=0.0, respect_robots=False),
                ntes_client=_LocalOfflineNTESClient(),
                sleeper=lambda _: None,
            )
            event["provider"] = provider
        try:
            summary = nightly_exceptions.run(event)
        finally:
            if provider is not None:
                provider.close()

    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0 if summary.get("status") in ("OK", "PARTIAL_ERROR") else 1


if __name__ == "__main__":
    sys.exit(main())
