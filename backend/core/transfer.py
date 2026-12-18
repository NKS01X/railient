"""Transfer-time model: how long it takes THIS passenger to get from the
arriving train's door to the connecting train's door at THIS station.

  T ~ LogNormal(median = (walk + coach + boarding) * mobility * crowd, log_sd)

walk comes from (best first):
  1. a measured platform-to-platform walk matrix (Transfer Graph data),
  2. a formula: fixed stairs/FOB overhead + per-platform distance + complex hop,
  3. if a platform is unknown: the upper quartile (75th pct) of all possible
     platform pairs, with a wider spread.

There is no public dataset of Indian platform walking times. The tier defaults
in config are engineering estimates; measure the 3-5 demo stations yourselves
(walk it, or time it on Google Maps indoor/station videos) and put the numbers
in a station profile's walk_matrix.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Optional

from .config import EngineConfig, DEFAULT_CONFIG
from .models import Mobility, TransferEstimate
from .stats import LogNormal, quantile

Z90 = 1.2815515655446004


@dataclass
class StationProfile:
    code: str
    name: str = ""
    tier: Optional[str] = None             # NSG1..NSG6
    n_platforms: Optional[int] = None
    cross_fixed_min: Optional[float] = None
    per_platform_min: Optional[float] = None
    crowd_factor: Optional[float] = None
    walk_matrix: dict = field(default_factory=dict)   # "1|16": 9.5 (symmetric, minutes, solo adult)
    walk_matrix_step_free: dict = field(default_factory=dict)  # same, via lifts/ramps only (measured)
    complexes: list = field(default_factory=list)     # [["1".."15"], ["16".."23"]]
    inter_complex_min: float = 0.0
    has_lift: bool = True
    verified: bool = False                 # True only for numbers you measured
    # Station-level whole-transfer estimates (door to door, solo adult), e.g. from
    # Person 1's station_tiers.json. Used when the platform pair is NOT known:
    # typical -> median, worst_case -> ~95th percentile; min -> floor for any estimate.
    min_transfer_min: Optional[float] = None
    typical_transfer_min: Optional[float] = None
    worst_case_transfer_min: Optional[float] = None
    verification: Optional[dict] = None    # provenance: {"method","measured_by","measured_on","n_walks","pairs"}

    @classmethod
    def from_dict(cls, d: dict) -> "StationProfile":
        known = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in known})


def verify_station(profile: StationProfile, walk_matrix: dict, method: str, measured_by: str,
                   measured_on: str, n_walks: int, walk_matrix_step_free: Optional[dict] = None) -> StationProfile:
    """The ONLY way a station becomes verified: real platform-to-platform walk
    measurements (minutes, solo adult) with provenance. Estimates never qualify."""
    import copy as _copy
    if not walk_matrix or n_walks < 1:
        raise ValueError("verification needs at least one measured platform pair")
    if "estimate" in method.lower():
        raise ValueError("estimates cannot verify a station")
    for k, v in walk_matrix.items():
        if "|" not in k or not (0 < float(v) < 60):
            raise ValueError(f"implausible walk entry {k}={v}")
    p = _copy.deepcopy(profile)
    p.walk_matrix = {**p.walk_matrix, **{k: float(v) for k, v in walk_matrix.items()}}
    if walk_matrix_step_free:
        p.walk_matrix_step_free = {**p.walk_matrix_step_free, **walk_matrix_step_free}
    p.verified = True
    p.verification = {"method": method, "measured_by": measured_by, "measured_on": measured_on,
                      "n_walks": int(n_walks), "pairs": sorted(walk_matrix)}
    return p


class StationRegistry:
    def __init__(self, profiles: dict[str, StationProfile] | None = None):
        self._p = dict(profiles or {})

    @classmethod
    def from_json_file(cls, path: str) -> "StationRegistry":
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        items = raw["stations"] if isinstance(raw, dict) and "stations" in raw else raw
        return cls({d["code"]: StationProfile.from_dict(d) for d in items})

    def get(self, code: str) -> StationProfile:
        return self._p.get(code) or StationProfile(code=code)

    def known(self, code: str) -> bool:
        return code in self._p

    def profiles(self) -> dict:
        return dict(self._p)


_NUM = re.compile(r"^\s*(\d+)")


def _platform_index(p: Optional[str]) -> Optional[int]:
    if p is None:
        return None
    m = _NUM.match(str(p))
    return int(m.group(1)) if m else None


def _norm(p) -> Optional[str]:
    if p is None:
        return None
    s = str(p).strip().upper()
    return s or None


class TransferModel:
    def __init__(self, registry: StationRegistry | None = None, cfg: EngineConfig = DEFAULT_CONFIG):
        self.registry = registry or StationRegistry()
        self.cfg = cfg
        self.overrides: dict = {}   # station -> {"until": epoch|None, "lift_available": bool, "crowd_factor": float, "note": str}

    def set_override(self, station_code: str, until: Optional[int] = None, **kw) -> None:
        """Temporary station condition, e.g. set_override("CNB", until=..., lift_available=False,
        note="Lift on platform 1 out of service") or crowd_factor=1.6 for a festival rush."""
        self.overrides[station_code] = {"until": until, **kw}

    def _override(self, code: str, now: Optional[int]) -> dict:
        o = self.overrides.get(code)
        if not o:
            return {}
        if o.get("until") is not None and now is not None and now >= o["until"]:
            return {}
        return o

    # ---------------------------------------------------------- walking time
    def _params(self, st: StationProfile):
        tc = self.cfg.transfer
        tier = st.tier if st.tier in tc.tier_defaults else tc.default_tier
        fixed, per, crowd, n_def = tc.tier_defaults[tier]
        return (st.cross_fixed_min if st.cross_fixed_min is not None else fixed,
                st.per_platform_min if st.per_platform_min is not None else per,
                st.crowd_factor if st.crowd_factor is not None else crowd,
                st.n_platforms or n_def)

    def _complex_of(self, st: StationProfile, p: str) -> Optional[int]:
        for i, group in enumerate(st.complexes):
            if p in [str(x).upper() for x in group]:
                return i
        return None

    def walk_minutes(self, st: StationProfile, p1: str, p2: str) -> float:
        """Solo-adult walking time between two KNOWN platforms."""
        tc = self.cfg.transfer
        p1, p2 = _norm(p1), _norm(p2)
        for key in (f"{p1}|{p2}", f"{p2}|{p1}"):
            if key in st.walk_matrix:
                return float(st.walk_matrix[key])
        if p1 == p2:
            return tc.same_platform_min
        fixed, per, _, _ = self._params(st)
        i1, i2 = _platform_index(p1), _platform_index(p2)
        # Unparseable platform names (e.g. "A") with no matrix entry: assume 3 apart.
        dist = abs(i1 - i2) if (i1 is not None and i2 is not None) else 3
        w = fixed + per * dist
        c1, c2 = self._complex_of(st, p1), self._complex_of(st, p2)
        if c1 is not None and c2 is not None and c1 != c2:
            w += st.inter_complex_min
        return w

    def _all_platforms(self, st: StationProfile) -> list[str]:
        _, _, _, n = self._params(st)
        plats = {str(i) for i in range(1, int(n) + 1)}
        for g in st.complexes:
            plats.update(str(x).upper() for x in g)
        return sorted(plats, key=lambda s: (_platform_index(s) or 0, s))

    def _walk_unknown(self, st: StationProfile, p1: Optional[str], p2: Optional[str]) -> float:
        """Upper-quartile walk over every platform pair consistent with what we know."""
        plats = self._all_platforms(st)
        c1 = [p1] if p1 else plats
        c2 = [p2] if p2 else plats
        vals = sorted(self.walk_minutes(st, a, b) for a in c1 for b in c2)
        return quantile(vals, self.cfg.transfer.unknown_platform_quantile)

    # ---------------------------------------------------------- full estimate
    def estimate(self, station_code: str, from_platform: Optional[str], to_platform: Optional[str],
                 mobility: Mobility | str = Mobility.SOLO, now: Optional[int] = None
                 ) -> tuple[LogNormal, TransferEstimate]:
        tc = self.cfg.transfer
        st = self.registry.get(station_code)
        ov = self._override(station_code, now)
        notes = []
        if ov.get("note"):
            notes.append(ov["note"])
        has_lift = st.has_lift and ov.get("lift_available", True)
        if st.has_lift and not has_lift and not ov.get("note"):
            notes.append(f"Lift at {station_code} reported out of service")
        p1, p2 = _norm(from_platform), _norm(to_platform)
        known = p1 is not None and p2 is not None
        mob = Mobility(mobility).value if not isinstance(mobility, Mobility) else mobility.value
        step_free = None
        if known and has_lift and mob in tc.mobility_factor_step_free:
            for key in (f"{p1}|{p2}", f"{p2}|{p1}"):
                if key in st.walk_matrix_step_free:
                    step_free = float(st.walk_matrix_step_free[key])
        walk = step_free if step_free is not None else (
            self.walk_minutes(st, p1, p2) if known else self._walk_unknown(st, p1, p2))
        if not self.registry.known(station_code):
            layout = "default"
        elif st.verified:
            layout = "measured"
        else:
            layout = "profile"
        coach = tc.coach_known_min if known else tc.coach_unknown_min
        station_level = (not known and step_free is None and st.typical_transfer_min is not None)
        if station_level and layout == "measured":
            layout = "profile"     # the station-level figure is an estimate even at a measured station
        if step_free is not None:
            mfac = tc.mobility_factor_step_free[mob]
        else:
            mfac = tc.mobility_factor.get(mob, 1.0)
            if mob == Mobility.WHEELCHAIR.value and not has_lift:
                mfac *= tc.no_lift_wheelchair_extra
        _, _, crowd, _ = self._params(st)
        crowd = ov.get("crowd_factor", crowd)
        if station_level:
            # The station estimate already includes walking, crowds and boarding.
            med = float(st.typical_transfer_min) * mfac * ov.get("crowd_factor", 1.0)
            walk, coach = float(st.typical_transfer_min) - tc.boarding_min, 0.0
            worst = st.worst_case_transfer_min
            s = (math.log(worst / st.typical_transfer_min) / 1.6449
                 if worst and worst > st.typical_transfer_min else tc.log_sd_unknown)
            s = min(max(s, 0.15), 0.8)
        else:
            med = (walk + coach + tc.boarding_min) * mfac * crowd
            s = tc.log_sd_known if known else tc.log_sd_unknown
            if layout == "default":
                s += tc.unknown_station_extra_log_sd
        floor = max(tc.min_transfer_min, (st.min_transfer_min or 0.0) * mfac)
        med = max(floor, med)
        dist = LogNormal(med, s, floor=floor)
        est = TransferEstimate(
            median_min=round(med, 2), p90_min=round(med * math.exp(Z90 * s), 2),
            walk_min=round(walk, 2), coach_min=coach, boarding_min=tc.boarding_min,
            mobility_factor=round(mfac, 3), crowd_factor=crowd, platform_known=known,
            from_platform=p1, to_platform=p2, log_sd=s, layout_source=layout,
            route="step_free" if step_free is not None else ("station_estimate" if station_level else "standard"),
            notes=notes)
        return dist, est


def default_registry() -> StationRegistry:
    """Load station profiles from $FOG_STATIONS_FILE, else the repo sample file."""
    import os
    path = os.environ.get("FOG_STATIONS_FILE")
    if not path:
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "..", "..", "data", "station_profiles.sample.json")
    if os.path.exists(path):
        return StationRegistry.from_json_file(path)
    return StationRegistry()
