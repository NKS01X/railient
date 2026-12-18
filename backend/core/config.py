"""Every tunable number in one place.

These are ENGINEERING PRIORS, not measured facts. They are chosen to be
conservative and are meant to be calibrated (nightly job / replay data).
Load overrides from JSON with EngineConfig.from_dict(json.load(...)).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields


@dataclass
class TrustConfig:
    fresh_max_min: float = 12.0        # reading younger than this -> FRESH
    stale_after_min: float = 30.0      # older than this -> STALE (between: AGING)
    expected_ping_min: float = 5.0     # poll cadence; blindness beyond this widens uncertainty
    board_window_min: float = 240.0    # a train is expected on the board this long before its sched time
    # (station_live hours=4). If you poll with 8 h, set 480.


@dataclass
class PropagationConfig:
    history_points: int = 6            # ring buffer size (StationState)
    history_max_age_min: float = 90.0  # ignore points older than this for the trend
    min_points_for_trend: int = 4
    min_span_for_trend_min: float = 20.0
    # Level = robust line fit at the newest reading. A newest reading that jumps
    # beyond the noise in the DANGEROUS direction is believed immediately (leg 1
    # up / leg 2 down); a jump in the comfortable direction must be confirmed by
    # further readings before the fit follows it.
    jump_k: float = 3.0
    jump_min_min: float = 8.0
    # Trend caps (minutes of delay gained per minute of clock). A train crawling
    # in fog at ~40 % speed gains ~0.6 min/min; recovery via schedule slack is slow.
    leg1_trend_max: float = 0.75
    leg1_trend_min: float = -0.25
    # Connecting train: we never bet on it getting LATER (that would make us
    # optimistic), but we accept that it can recover.
    leg2_trend_max: float = 0.0
    leg2_trend_min: float = -0.25
    trend_damping_min: float = 60.0    # damped-trend time constant: trends don't persist forever
    max_early_min: float = 10.0        # leg 1 can arrive at most this early
    # Uncertainty model (minutes):
    #   var = obs_sd^2 + diffusion * horizon + (blind_k * blind)^2 + resid_sd^2
    obs_sd_min: float = 2.0
    diffusion_min2_per_min: float = 0.5
    blind_k: float = 0.25
    right_skew: float = 1.6            # delays grow more easily than they shrink (split-normal ratio)
    # Leg 2 delay "credit" decays when its data ages: a late connecting train
    # helps the passenger, so we only trust that help while it's fresh.
    leg2_credit_tau_min: float = 30.0
    junk_delay_max_min: float = 720.0  # RailPull: > 12 h is a stale board entry


@dataclass
class TransferConfig:
    boarding_min: float = 1.5          # find the door + get in before the train moves
    coach_unknown_min: float = 2.5     # walk along a 24-coach rake to your coach, position unknown
    coach_known_min: float = 1.5
    same_platform_min: float = 0.5
    log_sd_known: float = 0.25         # lognormal spread when platforms are known
    log_sd_unknown: float = 0.40
    unknown_station_extra_log_sd: float = 0.10   # station not in the profiles file: wider spread
    unknown_platform_quantile: float = 0.75   # friend's spec: upper-quartile penalty when unknown
    min_transfer_min: float = 1.0
    mobility_factor: dict = field(default_factory=lambda: {
        "solo": 1.0, "luggage": 1.35, "family": 1.5, "elderly": 1.8, "wheelchair": 2.5,
    })
    no_lift_wheelchair_extra: float = 1.4     # multiplies wheelchair factor if station has no lift/ramp
    # When a MEASURED step-free route (lift/ramp) exists, its walk times already
    # include the lift; these smaller factors are applied to it instead.
    mobility_factor_step_free: dict = field(default_factory=lambda: {"wheelchair": 1.6, "elderly": 1.3})
    # Tier defaults (Indian Railways NSG categories). Approximate; override per station.
    tier_defaults: dict = field(default_factory=lambda: {
        # tier: (cross_fixed_min, per_platform_min, crowd_factor, default_platforms)
        "NSG1": (4.0, 0.5, 1.20, 16),
        "NSG2": (3.5, 0.5, 1.15, 10),
        "NSG3": (3.0, 0.5, 1.10, 6),
        "NSG4": (2.5, 0.5, 1.05, 4),
        "NSG5": (2.5, 0.5, 1.00, 3),
        "NSG6": (2.0, 0.5, 1.00, 2),
    })
    default_tier: str = "NSG3"


@dataclass
class RiskConfig:
    n_samples: int = 2000
    leg_correlation: float = 0.0       # correlation of leg1/leg2 future noise; 0 = conservative
    missed_decision_p: float = 0.5     # after leg2 departed: P(miss) >= this -> MISSED else CONNECTED


@dataclass
class AlertConfig:
    # P(miss) thresholds per risk tolerance: (enter_at_risk, exit_at_risk, enter_likely, exit_likely)
    thresholds: dict = field(default_factory=lambda: {
        "cautious": (0.10, 0.06, 0.45, 0.35),
        "balanced": (0.15, 0.10, 0.60, 0.48),
        "relaxed":  (0.25, 0.17, 0.75, 0.62),
    })
    confirm_ticks: int = 2             # consecutive ticks needed to change band (hysteresis)
    immediate_escalation_p: float = 0.85       # skip confirmation when this sure
    immediate_window_min: float = 45.0         # ...or when leg 2 leaves within this
    urgent_window_min: float = 120.0           # LIKELY_MISS within this of departure -> URGENT
    recovery_min_gap_min: float = 15.0         # don't send "all clear" within this of the last alert
    stale_notice_cooldown_min: float = 30.0
    stale_notice_min_p: float = 0.05           # only send a stale note if risk is not negligible...
    stale_notice_slack_p10_min: float = 10.0   # ...or conservative slack is below this
    max_alerts_per_trip: int = 6               # hard spam cap (terminal alerts always allowed)
    p_history_len: int = 24


@dataclass
class CancelConfig:
    confirm_readings: int = 2          # consecutive flagged board readings = confirmed
    urgent_window_min: float = 45.0    # unconfirmed cancel of a train leaving this soon -> alert now
    close_grace_min: float = 60.0      # close a cancelled trip this long after leg 2's scheduled departure


@dataclass
class AlternativesConfig:
    max_listed: int = 5
    max_horizon_h: float = 12.0        # ignore options leaving later than this (unless nothing else)
    feasible_p_catch: dict = field(default_factory=lambda: {
        "balanced": 0.70, "earliest": 0.60, "least_waiting": 0.70, "safest": 0.85})
    # Score (lower = better), in minutes-equivalent:
    #   E[arrival, with fall-back to the next train if you miss it]
    #   + wait_weight * E[wait at station] + night_weight * night-time waiting
    #   + reserved_only_penalty (if it needs a reservation) + risk_weight * P(miss) * 60
    wait_weight: dict = field(default_factory=lambda: {
        "balanced": 0.35, "earliest": 0.10, "least_waiting": 1.00, "safest": 0.25})
    risk_weight: dict = field(default_factory=lambda: {
        "balanced": 0.5, "earliest": 0.0, "least_waiting": 0.5, "safest": 2.0})
    night_weight: float = 0.5          # extra weight for waiting 23:00-05:00 IST
    reserved_only_penalty_min: float = 45.0
    no_catch_penalty_min: float = 360.0  # if you'd miss every listed train: last arrival + this
    long_wait_min: float = 180.0       # label LONG_WAIT beyond this
    # NTES type codes. Fully reserved trains have no unreserved (general) coaches.
    # VERIFY with your team: rules change and some trains have exceptions.
    reserved_only_types: tuple = ("RAJ", "SHT", "VNDB", "VNDS", "DRNT", "TEJ", "GT", "HUM", "GBR")
    unreserved_types: tuple = ("MEX", "EXP", "SUF", "PAS", "MEMU", "DEMU", "DMU", "EMU", "SUB",
                               "ANT", "AMTB", "SKR")
    # Other spellings seen in team data (Person 1's timetable uses labels/short forms).
    type_aliases: dict = field(default_factory=lambda: {
        "SF": "SUF", "SUPERFAST": "SUF", "SHATABDI": "SHT", "RAJDHANI": "RAJ", "VB": "VNDB",
        "VANDE_BHARAT": "VNDB", "VANDE BHARAT": "VNDB", "DURONTO": "DRNT", "GARIB_RATH": "GBR",
        "GARIB RATH": "GBR", "HUMSAFAR": "HUM", "TEJAS": "TEJ", "GATIMAAN": "GT",
        "MAIL/EXPRESS": "MEX", "MAIL": "MEX", "EXPRESS": "EXP", "PASSENGER": "PAS",
        "JAN_SHATABDI": "JSH", "JAN SHATABDI": "JSH", "ANTYODAYA": "ANT", "AMRIT_BHARAT": "AMTB",
        "SAMPARK_KRANTI": "SKR", "PARCEL": "PEXP"})


@dataclass
class PredictionConfig:
    # mathematical: current engine only.
    # shadow:      also run the ML predictor and RECORD it, but decisions use mathematical.
    # hybrid:      use ML when valid; otherwise fall back to mathematical (reason recorded).
    # Start in shadow; switch to hybrid only after ml/evaluate.py shows ML beats the baselines.
    mode: str = "mathematical"
    max_report_age_min: float = 120.0  # older upstream report -> STALE_REPORT fallback
    ml_fresh_window_min: float = 30.0  # widening starts after this long without a newer report
    ml_blind_k: float = 0.25           # extra sd (min) per minute beyond the window (tune on replay)


@dataclass
class CalibrationConfig:
    # Set status to "CALIBRATED" only after backend.calibration has been run on
    # real logs AND connection outcomes, and record where/when in `note`.
    status: str = "UNCALIBRATED"
    note: str = "Parameters are engineering estimates; not yet checked against real journeys."


@dataclass
class EngineConfig:
    trust: TrustConfig = field(default_factory=TrustConfig)
    propagation: PropagationConfig = field(default_factory=PropagationConfig)
    transfer: TransferConfig = field(default_factory=TransferConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    alert: AlertConfig = field(default_factory=AlertConfig)
    cancel: CancelConfig = field(default_factory=CancelConfig)
    alternatives: AlternativesConfig = field(default_factory=AlternativesConfig)
    calibration: CalibrationConfig = field(default_factory=CalibrationConfig)
    prediction: PredictionConfig = field(default_factory=PredictionConfig)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "EngineConfig":
        cfg = cls()
        for section in fields(cls):
            sub = d.get(section.name) or {}
            obj = getattr(cfg, section.name)
            known = {f.name for f in fields(obj)}
            for k, v in sub.items():
                if k not in known:
                    raise KeyError(f"unknown config key {section.name}.{k}")
                if isinstance(getattr(obj, k), tuple) and isinstance(v, list):
                    v = tuple(v)
                setattr(obj, k, v)
        return cfg

    @classmethod
    def from_env(cls, environ=None) -> "EngineConfig":
        """Operational overrides without code changes (Lambda environment):
          FOG_ENGINE_CONFIG      path to a JSON file in the from_dict format
          FOG_PREDICTION_MODE    mathematical | shadow | hybrid
        Secrets never live here: this config holds no credentials."""
        import json
        import os
        env = os.environ if environ is None else environ
        data = {}
        path = env.get("FOG_ENGINE_CONFIG")
        if path:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        mode = env.get("FOG_PREDICTION_MODE")
        if mode:
            if mode not in ("mathematical", "shadow", "hybrid", "ml"):
                raise ValueError(f"FOG_PREDICTION_MODE={mode!r} is not a known mode")
            data.setdefault("prediction", {})["mode"] = mode
        return cls.from_dict(data)


DEFAULT_CONFIG = EngineConfig()
