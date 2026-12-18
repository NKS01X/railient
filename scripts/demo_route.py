"""Demo CLI for hybrid TimetableService (precomputed vs lazy vs cache vs not_found_cache)."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path

from backend.core.timetable_repo import (
    DEFAULT_TIERS_PATH,
    DEFAULT_TRAINS_PATH,
    JsonTimetableRepo,
    format_hhmm,
)
from backend.core.timetable_service import (
    NTESRouteSource,
    RouteSource,
    TimetableService,
    TimetableServiceConfig,
)
from backend.core.types import IST, PairDeparture

DEFAULT_CACHE_PATH = Path(".cache/route_demo_cache.json")


class DemoNonCorridorRouteSource:
    """Offline demo RouteSource with sample non-corridor routes (marked estimate)."""

    _SAMPLE_ROUTES: dict[tuple[str, str], list[tuple[str, str, str, int, int]]] = {
        ("NDLS", "PRYJ"): [
            ("12418", "Prayagraj SF Express", "SF", 22 * 60 + 10, 24 * 60 + 7 * 60),
            ("12562", "Swatantrta Senani SF Express", "SF", 21 * 60 + 15, 24 * 60 + 5 * 60 + 35),
        ],
        ("LKO", "GKP"): [
            ("12556", "Gorakhdham SF Express", "SF", 5 * 60, 10 * 60),
            ("15008", "Krishak Express", "EXP", 23 * 60 + 10, 24 * 60 + 5 * 60 + 55),
        ],
    }

    def fetch_route(
        self, src: str, dst: str, service_date: date
    ) -> list[PairDeparture]:
        rows = self._SAMPLE_ROUTES.get((src.upper(), dst.upper()), [])
        return [
            PairDeparture(
                src=src.upper(),
                dst=dst.upper(),
                train_no=t_no,
                name=name,
                train_type=t_type,
                dep_hhmm=format_hhmm(dep_m),
                dep_min=dep_m,
                arr_min=arr_m,
                travel_min=arr_m - dep_m,
                runs_on=(True,) * 7,
                day_offset=0,
                origin="lazy",
            )
            for t_no, name, t_type, dep_m, arr_m in rows
        ]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Demonstrate precomputed vs lazy vs cached vs not_found_cache route lookup."
    )
    parser.add_argument("--src", required=True, help="Origin station code (e.g. NDLS).")
    parser.add_argument("--dst", required=True, help="Destination station code (e.g. PRYJ).")
    parser.add_argument(
        "--date",
        default=datetime.now(IST).date().isoformat(),
        help="Service date YYYY-MM-DD (default: today IST).",
    )
    parser.add_argument(
        "--cache-path",
        type=Path,
        default=DEFAULT_CACHE_PATH,
        help="Local cache file used across CLI invocations.",
    )
    parser.add_argument(
        "--reset-cache",
        action="store_true",
        help="Clear local route cache before running.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use NTESRouteSource (ntes-client) instead of offline demo source.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)

    if args.reset_cache and args.cache_path.exists():
        args.cache_path.unlink()

    repo = JsonTimetableRepo(
        trains_path=DEFAULT_TRAINS_PATH,
        tiers_path=DEFAULT_TIERS_PATH,
        cache_path=args.cache_path,
    )
    sources: list[RouteSource] = (
        [NTESRouteSource()] if args.live else [DemoNonCorridorRouteSource()]
    )
    service = TimetableService(
        repo,
        route_sources=sources,
        config=TimetableServiceConfig(),
    )

    service_date = date.fromisoformat(args.date)
    result = service.resolve_route(args.src, args.dst, service_date)
    sys.stdout.write(
        f"route={result.src}->{result.dst} date={result.service_date} "
        f"status={result.status} source={result.source} origin={result.origin} "
        f"cache_hit={result.cache_hit} trains={len(result.departures)} "
        f"detail={result.detail}\n"
    )
    for dep in result.departures:
        sys.stdout.write(
            f"  - {dep.train_no} {dep.name} ({dep.train_type}) "
            f"dep={dep.dep_hhmm} travel={dep.travel_min}m\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
