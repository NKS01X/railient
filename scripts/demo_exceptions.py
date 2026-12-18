"""Demo CLI to inspect train exceptions (NONE vs FOUND vs ERROR)."""

from __future__ import annotations

import argparse
import logging
import sys

from backend.providers.ntes_live import NTESConfig, NTESLiveProvider


class _DemoNTESClient:
    """Offline recorded demo responses simulating ntes-client==0.1.3."""

    def exceptions(self, train_no: str):
        if train_no == "12420":
            return {
                "Exceptions": [
                    {
                        "ExceptionDate": "10-Jan-2026",
                        "ExceptionType": "CANCELLED",
                        "Reason": "Dense fog operational cancellation",
                    }
                ]
            }
        raise RuntimeError(f"No Exceptional Details found for train {train_no} !!!")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check NTES exceptions for a train (prints NONE when running normally)."
    )
    parser.add_argument("--train", required=True, help="5-digit train number (e.g. 12004).")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Call real ntes-client / NTES upstream instead of offline recorded demo.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)

    provider = NTESLiveProvider(
        config=NTESConfig(min_interval_sec=0.0, respect_robots=False),
        ntes_client=None if args.live else _DemoNTESClient(),
        sleeper=lambda _: None,
    )
    try:
        res = provider.exceptions(args.train)
    finally:
        provider.close()

    if res.outcome == "NONE":
        sys.stdout.write(f"{res.train_no}: NONE (runs normally)\n")
        return 0
    if res.outcome == "FOUND":
        sys.stdout.write(f"{res.train_no}: FOUND ({len(res.records)} exception(s))\n")
        for rec in res.records:
            sys.stdout.write(f"  - {rec.date} {rec.type}: {rec.detail}\n")
        return 0

    sys.stdout.write(f"{res.train_no}: ERROR ({res.detail})\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
