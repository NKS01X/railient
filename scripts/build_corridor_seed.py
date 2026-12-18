"""Build and validate curated corridor timetable and station tier JSON seeds."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

VALID_TIERS = {"A", "B", "C"}
VALID_TRAIN_TYPES = {"RAJ", "SHATABDI", "VB", "SF", "EXP", "PEXP"}
TRAIN_NO_RE = re.compile(r"^\d{5}$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
STATION_CODE_RE = re.compile(r"^[A-Z0-9]{2,6}$")


class SeedValidationError(ValueError):
    """Raised when seed input or output violates timetable or tier invariants."""


def parse_hhmm_to_min(hhmm: str | None, day_offset: int) -> int | None:
    """Convert an HH:MM string and origin day_offset into origin-relative minutes."""
    if hhmm is None:
        return None
    match = HHMM_RE.match(hhmm.strip())
    if not match:
        raise SeedValidationError(f"Invalid HH:MM time '{hhmm}'")
    hours = int(match.group(1))
    minutes = int(match.group(2))
    return day_offset * 1440 + hours * 60 + minutes


def validate_station_tiers(raw_tiers: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize station tier definitions."""
    stations = raw_tiers.get("stations")
    if not isinstance(stations, list) or not stations:
        raise SeedValidationError("station_tiers 'stations' must be a non-empty list")

    seen_codes: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for idx, st in enumerate(stations):
        code = str(st.get("station_code", "")).strip().upper()
        if not STATION_CODE_RE.match(code):
            raise SeedValidationError(f"Invalid station_code at index {idx}: '{code}'")
        if code in seen_codes:
            raise SeedValidationError(f"Duplicate station_code '{code}'")
        seen_codes.add(code)

        tier = str(st.get("tier", "")).strip().upper()
        if tier not in VALID_TIERS:
            raise SeedValidationError(f"Station '{code}' has invalid tier '{tier}'")

        min_t = st.get("min_transfer_min")
        typ_t = st.get("typical_transfer_min")
        worst_t = st.get("worst_case_transfer_min")
        if not all(isinstance(v, int) and v > 0 for v in (min_t, typ_t, worst_t)):
            raise SeedValidationError(f"Station '{code}' transfer minutes must be positive ints")
        if not (min_t <= typ_t <= worst_t):
            raise SeedValidationError(
                f"Station '{code}' must satisfy min <= typical <= worst_case "
                f"({min_t}, {typ_t}, {worst_t})"
            )

        same_plat = st.get("same_platform_possible")
        if not isinstance(same_plat, bool):
            raise SeedValidationError(
                f"Station '{code}' same_platform_possible must be bool"
            )

        normalized.append(
            {
                "station_code": code,
                "name": str(st.get("name", "")).strip(),
                "tier": tier,
                "min_transfer_min": min_t,
                "typical_transfer_min": typ_t,
                "worst_case_transfer_min": worst_t,
                "same_platform_possible": same_plat,
                "source": str(st.get("source", "estimate")).strip(),
                "notes": str(st.get("notes", "")).strip(),
            }
        )

    return {
        "metadata": raw_tiers.get("metadata", {}),
        "stations": normalized,
    }


def _build_stops(
    raw_stops: list[dict[str, Any]],
    train_no: str,
    known_stations: set[str],
) -> list[dict[str, Any]]:
    if not isinstance(raw_stops, list) or len(raw_stops) < 2:
        raise SeedValidationError(f"Train {train_no} must have at least 2 stops")

    built_stops: list[dict[str, Any]] = []
    seen_stations: set[str] = set()
    prev_time = -1

    for idx, stop in enumerate(raw_stops, start=1):
        code = str(stop.get("station_code", "")).strip().upper()
        if code not in known_stations:
            raise SeedValidationError(
                f"Train {train_no} stop {idx} references unknown station '{code}'"
            )
        if code in seen_stations:
            raise SeedValidationError(
                f"Train {train_no} visits station '{code}' more than once"
            )
        seen_stations.add(code)

        day_offset = stop.get("day_offset")
        if not isinstance(day_offset, int) or day_offset < 0 or day_offset > 4:
            raise SeedValidationError(
                f"Train {train_no} stop {code} has invalid day_offset '{day_offset}'"
            )

        if "arr_min" in stop or "dep_min" in stop:
            arr_min = stop.get("arr_min")
            dep_min = stop.get("dep_min")
        else:
            arr_min = parse_hhmm_to_min(stop.get("arr"), day_offset)
            dep_min = parse_hhmm_to_min(stop.get("dep"), day_offset)

        if arr_min is None and dep_min is None:
            raise SeedValidationError(
                f"Train {train_no} stop {code} must have at least arr or dep time"
            )
        if idx == 1 and dep_min is None:
            raise SeedValidationError(
                f"Train {train_no} first corridor stop {code} must have a departure time"
            )
        if idx == len(raw_stops) and arr_min is None:
            raise SeedValidationError(
                f"Train {train_no} last corridor stop {code} must have an arrival time"
            )

        if arr_min is not None:
            if arr_min < 0:
                raise SeedValidationError(f"Train {train_no} stop {code} arr_min < 0")
            if arr_min <= prev_time:
                raise SeedValidationError(
                    f"Train {train_no} stop {code} non-monotonic arr_min={arr_min} <= prev={prev_time}"
                )
            prev_time = arr_min

        if dep_min is not None:
            if dep_min < 0:
                raise SeedValidationError(f"Train {train_no} stop {code} dep_min < 0")
            if arr_min is not None and dep_min < arr_min:
                raise SeedValidationError(
                    f"Train {train_no} stop {code} dep_min={dep_min} < arr_min={arr_min}"
                )
            if arr_min is None and dep_min <= prev_time:
                raise SeedValidationError(
                    f"Train {train_no} stop {code} non-monotonic dep_min={dep_min} <= prev={prev_time}"
                )
            prev_time = dep_min

        ref_min = arr_min if arr_min is not None else dep_min
        assert ref_min is not None
        if ref_min // 1440 != day_offset:
            raise SeedValidationError(
                f"Train {train_no} stop {code} day_offset={day_offset} mismatches "
                f"minutes={ref_min} (expected {ref_min // 1440})"
            )

        built_stop: dict[str, Any] = {
            "station_code": code,
            "seq": idx,
            "arr_min": arr_min,
            "dep_min": dep_min,
            "day_offset": day_offset,
        }
        if stop.get("platform_hint") is not None:
            built_stop["platform_hint"] = str(stop["platform_hint"])
        if stop.get("time_source") is not None:
            built_stop["source"] = str(stop["time_source"])
        built_stops.append(built_stop)

    return built_stops


def build_corridor_trains(
    raw_trains: dict[str, Any],
    known_stations: set[str],
) -> dict[str, Any]:
    """Validate and transform raw corridor trains into the canonical seed schema."""
    trains = raw_trains.get("trains")
    if not isinstance(trains, list) or not trains:
        raise SeedValidationError("corridor_trains 'trains' must be a non-empty list")

    seen_trains: set[str] = set()
    built_trains: list[dict[str, Any]] = []

    for tr in trains:
        train_no = str(tr.get("train_no", "")).strip()
        if not TRAIN_NO_RE.match(train_no):
            raise SeedValidationError(f"Invalid train_no '{train_no}' (expected 5 digits)")
        if train_no in seen_trains:
            raise SeedValidationError(f"Duplicate train_no '{train_no}'")
        seen_trains.add(train_no)

        name = str(tr.get("name", "")).strip()
        if not name:
            raise SeedValidationError(f"Train {train_no} is missing name")

        train_type = str(tr.get("train_type", "")).strip().upper()
        if train_type not in VALID_TRAIN_TYPES:
            raise SeedValidationError(
                f"Train {train_no} has invalid train_type '{train_type}'"
            )

        runs_on = tr.get("runs_on")
        if (
            not isinstance(runs_on, list)
            or len(runs_on) != 7
            or not all(isinstance(flag, bool) for flag in runs_on)
            or not any(runs_on)
        ):
            raise SeedValidationError(
                f"Train {train_no} runs_on must be a 7-bool list with at least one True"
            )

        stops = _build_stops(tr.get("stops", []), train_no, known_stations)
        built_trains.append(
            {
                "train_no": train_no,
                "name": name,
                "train_type": train_type,
                "runs_on": runs_on,
                "source": str(tr.get("source", "estimate")).strip(),
                "stops": stops,
            }
        )

    return {
        "metadata": raw_trains.get("metadata", {}),
        "trains": built_trains,
    }


def validate_existing_outputs(trains_path: Path, tiers_path: Path) -> tuple[int, int]:
    """Validate already-built data/corridor_trains.json and data/station_tiers.json."""
    tiers_data = json.loads(tiers_path.read_text(encoding="utf-8"))
    validated_tiers = validate_station_tiers(tiers_data)
    known_stations = {s["station_code"] for s in validated_tiers["stations"]}

    trains_data = json.loads(trains_path.read_text(encoding="utf-8"))
    validated_trains = build_corridor_trains(trains_data, known_stations)
    return len(validated_trains["trains"]), len(validated_tiers["stations"])


def build_from_sources(
    raw_trains_path: Path,
    raw_tiers_path: Path,
    out_trains_path: Path,
    out_tiers_path: Path,
) -> tuple[int, int]:
    """Build and validate canonical seed files from raw source JSONs."""
    raw_tiers = json.loads(raw_tiers_path.read_text(encoding="utf-8"))
    validated_tiers = validate_station_tiers(raw_tiers)
    known_stations = {s["station_code"] for s in validated_tiers["stations"]}

    raw_trains = json.loads(raw_trains_path.read_text(encoding="utf-8"))
    validated_trains = build_corridor_trains(raw_trains, known_stations)

    out_tiers_path.parent.mkdir(parents=True, exist_ok=True)
    out_trains_path.parent.mkdir(parents=True, exist_ok=True)
    out_tiers_path.write_text(
        json.dumps(validated_tiers, indent=2) + "\n", encoding="utf-8"
    )
    out_trains_path.write_text(
        json.dumps(validated_trains, indent=2) + "\n", encoding="utf-8"
    )
    return len(validated_trains["trains"]), len(validated_tiers["stations"])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build and validate FOG MODE corridor_trains.json and station_tiers.json."
    )
    parser.add_argument(
        "--raw-trains",
        type=Path,
        default=Path("data/raw/corridor_seed_source.json"),
        help="Path to raw corridor trains JSON.",
    )
    parser.add_argument(
        "--raw-tiers",
        type=Path,
        default=Path("data/raw/station_tiers_source.json"),
        help="Path to raw station tiers JSON.",
    )
    parser.add_argument(
        "--out-trains",
        type=Path,
        default=Path("data/corridor_trains.json"),
        help="Output path for validated corridor_trains.json.",
    )
    parser.add_argument(
        "--out-tiers",
        type=Path,
        default=Path("data/station_tiers.json"),
        help="Output path for validated station_tiers.json.",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate existing output JSON files without overwriting them.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args(argv)
    try:
        if args.validate_only:
            n_trains, n_stations = validate_existing_outputs(
                args.out_trains, args.out_tiers
            )
            LOGGER.info(
                "Validated existing seed files: %d trains, %d stations",
                n_trains,
                n_stations,
            )
        else:
            n_trains, n_stations = build_from_sources(
                args.raw_trains, args.raw_tiers, args.out_trains, args.out_tiers
            )
            LOGGER.info(
                "Built and validated seed files: %d trains, %d stations",
                n_trains,
                n_stations,
            )
        return 0
    except (OSError, json.JSONDecodeError, SeedValidationError) as exc:
        LOGGER.error("Seed build/validation failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
