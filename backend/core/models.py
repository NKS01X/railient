"""Shared data contracts for Fog Mode (Person 2 owns this file).

LOCK THIS FILE IN PHASE 1. Persons 1, 3 and 4 import or mirror these shapes:
  - Person 1 (ntes_live.py) produces TrainObservation / StationBoard.
  - Person 3 (poller Lambda) stores Trip, TrainHistory, MonitorState in DynamoDB
    and publishes Alert to SNS.
  - Person 4 (web) renders RiskEvaluation + MonitorState from GET /trips/{id}.

Rules that keep everyone sane:
  * All timestamps are UTC epoch SECONDS (int). Convert to IST only for display.
  * All durations/delays are MINUTES (float). Positive delay = late.
  * Every class has to_dict()/from_dict() producing plain JSON types.
    DynamoDB rejects Python floats: use to_dynamo()/from_dynamo() at the DB edge.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from decimal import Decimal
from enum import Enum
from typing import Any, Optional


# --------------------------------------------------------------------------- enums
class TripStatus(str, Enum):
    """The ONE canonical status enum. Bands are ordered by severity."""
    SAFE = "SAFE"                # P(miss) below the AT_RISK threshold. (Final diagram's "WATCH" band.)
    AT_RISK = "AT_RISK"          # warning + ranked alternatives
    LIKELY_MISS = "LIKELY_MISS"  # urgent: act now
    CANCEL_REPORTED = "CANCEL_REPORTED"  # one source says a leg is cancelled; awaiting confirmation
    CANCELLED = "CANCELLED"      # cancellation confirmed (2 board readings or NTES exceptions list).
                                 # Still monitored (trains do get restored) until the connection time passes.
    MISSED = "MISSED"            # terminal: confirmed / near-certain miss
    CONNECTED = "CONNECTED"      # terminal: connection time passed and passenger very likely made it

    @property
    def terminal(self) -> bool:
        """Outcome decided. (CANCELLED is final only once state.closed is True.)"""
        return self in (TripStatus.MISSED, TripStatus.CONNECTED)

    @property
    def severity(self) -> int:
        return _SEVERITY[self]


_SEVERITY = {
    TripStatus.SAFE: 0, TripStatus.AT_RISK: 1, TripStatus.LIKELY_MISS: 2,
    TripStatus.MISSED: 3, TripStatus.CANCELLED: 3, TripStatus.CONNECTED: 0,
    TripStatus.CANCEL_REPORTED: 3,
}
RISK_BANDS = (TripStatus.SAFE, TripStatus.AT_RISK, TripStatus.LIKELY_MISS)


class DataTrust(str, Enum):
    """How much we trust the latest live reading of ONE train.

    Deliberately separate from TripStatus: data can be STALE while the trip is
    SAFE (huge buffer) or AT_RISK (tight buffer). Folding STALE into the status
    enum loses that information and is a classic source of alert flapping.
    """
    PRIOR = "PRIOR"    # no live data EXPECTED yet (train far away / not started): using the prior
    FRESH = "FRESH"
    AGING = "AGING"
    STALE = "STALE"

    @property
    def rank(self) -> int:
        return {"PRIOR": 0, "FRESH": 0, "AGING": 1, "STALE": 2}[self.value]


class AlertKind(str, Enum):
    RISK_ESCALATION = "RISK_ESCALATION"  # SAFE->AT_RISK, AT_RISK->LIKELY_MISS, ...
    RISK_RECOVERY = "RISK_RECOVERY"      # back to SAFE after we had warned
    STALE_DATA = "STALE_DATA"            # one "limited confidence" note per blind episode
    MISSED = "MISSED"
    CANCEL_REPORTED = "CANCEL_REPORTED"  # unconfirmed cancellation, sent only when departure is close
    CANCELLED = "CANCELLED"              # confirmed cancellation
    CANCEL_RETRACTED = "CANCEL_RETRACTED"  # correction: the train is running after all


class ObservationOutcome(str, Enum):
    """What one poll told us about one train (stored on TrainHistory for debugging/monitoring)."""
    FOUND = "FOUND"                  # new reading ingested
    DUPLICATE = "DUPLICATE"          # same reading delivered again (same observation_id, same values)
    CORRECTED = "CORRECTED"          # same timestamp, different values: newer delivery replaces it
    OUT_OF_ORDER = "OUT_OF_ORDER"    # older than what we already have: ignored
    NOT_LISTED = "NOT_LISTED"        # poll succeeded, train absent (outside window / passed / omitted)
    AMBIGUOUS_RUN = "AMBIGUOUS_RUN"  # listed, but no listing matches this trip's run within 6 h
    POLL_FAILED = "POLL_FAILED"      # the poll itself failed: nothing concluded
    WRONG_STATION = "WRONG_STATION"  # board for another station (wiring bug)
    INVALID = "INVALID"              # failed validation (ms vs s, clock skew, ...): ignored


EPOCH_MIN, EPOCH_MAX = 1_500_000_000, 5_000_000_000   # 2017 .. 2128, in SECONDS


def check_epoch_seconds(name: str, v) -> None:
    """Boundary check: epoch SECONDS. Milliseconds (13 digits) are the classic
    silent bug between Python and JavaScript/DynamoDB components."""
    if v is None:
        return
    if not isinstance(v, (int, float)):
        raise ValueError(f"{name} must be epoch seconds (number), got {type(v).__name__}")
    if v > 1e11:
        raise ValueError(f"{name}={v} looks like MILLISECONDS; the contract is epoch seconds")
    if not (EPOCH_MIN <= v <= EPOCH_MAX):
        raise ValueError(f"{name}={v} is not a plausible epoch-seconds timestamp")


class CancelState(str, Enum):
    NONE = "NONE"
    REPORTED = "REPORTED"     # one board reading flagged it
    CONFIRMED = "CONFIRMED"   # two consecutive readings, or NTES exceptions list for that date


class Urgency(str, Enum):
    LOW = "LOW"        # email / dashboard
    NORMAL = "NORMAL"  # email + push
    URGENT = "URGENT"  # every channel the user allowed, ignores quiet hours


class Mobility(str, Enum):
    SOLO = "solo"
    LUGGAGE = "luggage"
    FAMILY = "family"
    ELDERLY = "elderly"
    WHEELCHAIR = "wheelchair"


class RiskTolerance(str, Enum):
    CAUTIOUS = "cautious"
    BALANCED = "balanced"
    RELAXED = "relaxed"


# --------------------------------------------------------------------- base mixin
class _Serde:
    """to_dict / from_dict for flat-ish dataclasses with enums and nested classes."""

    _nested: dict[str, Any] = {}   # field name -> class (or [class] for lists)
    _enums: dict[str, Any] = {}    # field name -> Enum class

    def to_dict(self) -> dict:
        def conv(v):
            if isinstance(v, Enum):
                return v.value
            if isinstance(v, _Serde):
                return v.to_dict()
            if isinstance(v, (list, tuple)):
                return [conv(x) for x in v]
            if isinstance(v, dict):
                return {k: conv(x) for k, x in v.items()}
            return v
        return {f.name: conv(getattr(self, f.name)) for f in fields(self)}  # type: ignore[arg-type]

    @classmethod
    def from_dict(cls, d: dict):
        kwargs = {}
        names = {f.name for f in fields(cls)}  # type: ignore[arg-type]
        for k, v in d.items():
            if k not in names:
                continue  # forward compatible: ignore unknown keys
            if v is not None and k in cls._enums:
                v = cls._enums[k](v)
            elif v is not None and k in cls._nested:
                spec = cls._nested[k]
                if isinstance(spec, list):
                    v = [spec[0].from_dict(x) if isinstance(x, dict) else x for x in v]
                else:
                    v = spec.from_dict(v)
            elif isinstance(v, list) and k in ("quiet_hours",):
                v = tuple(v)
            kwargs[k] = v
        return cls(**kwargs)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    # DynamoDB edge -------------------------------------------------------
    def to_dynamo(self) -> dict:
        return _floats_to_decimal(self.to_dict())

    @classmethod
    def from_dynamo(cls, item: dict):
        return cls.from_dict(_decimals_to_num(item))


def _floats_to_decimal(v):
    if isinstance(v, float):
        return Decimal(str(round(v, 6)))
    if isinstance(v, dict):
        return {k: _floats_to_decimal(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_floats_to_decimal(x) for x in v]
    return v


def _decimals_to_num(v):
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _decimals_to_num(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_decimals_to_num(x) for x in v]
    return v


# ------------------------------------------------------------------ live inputs
@dataclass
class TrainObservation(_Serde):
    """One reading of one train AT THE INTERCHANGE STATION.

    This is what an NTES station board (station_live / LiveStation) gives for
    each listed train: scheduled + expected times at that station, delays,
    cancel flags, arrived/departed flags and sometimes the platform.

    observed_at: when the reading was TRUE. If the provider exposes a
        "last updated"/"last location" time, use it. If not (the station board
        doesn't), use the fetch time. received_at is always the fetch time.
    delay_*_min: None means UNKNOWN (not zero!).
    """
    train_no: str
    station_code: str
    observed_at: int
    received_at: int
    source: str = "ntes_live"            # "ntes_live" | "replay" | "manual"
    sched_arr: Optional[int] = None      # epoch, at this station
    sched_dep: Optional[int] = None
    delay_arr_min: Optional[float] = None
    delay_dep_min: Optional[float] = None
    has_arrived: Optional[bool] = None   # None = provider doesn't say. Only an explicit
    has_departed: Optional[bool] = None  # False is used as a fact ("not yet at time t").
    actual_arr: Optional[int] = None     # epoch, if has_arrived and known
    actual_dep: Optional[int] = None
    # Cancellation flags are TRI-STATE: True / False / None (absent or unreadable).
    # None never means "not cancelled" - it means "we don't know".
    cancelled: Optional[bool] = None     # Cancel flag: train will not run
    arr_cancelled: Optional[bool] = None  # ArrCancelFlag: won't arrive here (partial cancellation / short-termination)
    dep_cancelled: Optional[bool] = None  # DepCancelFlag: won't depart from here (short-originated elsewhere)
    platform: Optional[str] = None
    eta: Optional[int] = None            # epoch, expected arrival here (if the provider gives it)
    etd: Optional[int] = None            # epoch, expected departure here

    @property
    def observation_id(self) -> str:
        """Stable id: the same reading delivered twice has the same id."""
        return f"{self.train_no}#{self.station_code}#{self.observed_at}"


@dataclass
class StationBoard(_Serde):
    """Result of ONE poll of ONE station. ok=False means the poll itself failed
    (timeout, NTES error) -> nothing can be concluded about any train."""
    station_code: str
    fetched_at: int
    ok: bool
    observations: list = field(default_factory=list)  # list[TrainObservation]
    error: Optional[str] = None
    warnings: list = field(default_factory=list)       # [{"code","train_no","field","value"}] - never silent
    _nested = {"observations": [TrainObservation]}

    def match_train(self, train_no: str, expected_sched: Optional[int] = None,
                    max_gap_s: int = 6 * 3600) -> tuple:
        """(observation or None, "FOUND" | "NOT_LISTED" | "AMBIGUOUS_RUN")."""
        if not any(o.train_no == train_no for o in self.observations):
            return None, "NOT_LISTED"
        o = self.for_train(train_no, expected_sched, max_gap_s)
        return (o, "FOUND") if o is not None else (None, "AMBIGUOUS_RUN")

    def for_train(self, train_no: str, expected_sched: Optional[int] = None,
                  max_gap_s: int = 6 * 3600) -> Optional[TrainObservation]:
        """Pick THIS run of the train. The same number can be listed twice
        (today's run and yesterday's, running very late). With expected_sched
        (the trip's scheduled time at this station) we take the listing whose
        scheduled time is closest, and reject all if none is within 6 h."""
        cands = [o for o in self.observations if o.train_no == train_no]
        if not cands:
            return None
        if expected_sched is None:
            return cands[0]
        timed = [(abs((o.sched_arr if o.sched_arr is not None else o.sched_dep) - expected_sched), o)
                 for o in cands if (o.sched_arr is not None or o.sched_dep is not None)]
        if not timed:
            return cands[0] if len(cands) == 1 else None   # ambiguous: refuse to guess
        gap, best = min(timed, key=lambda x: x[0])
        return best if gap <= max_gap_s else None


@dataclass
class StopReport(_Serde):
    """A GENUINELY reported arrival of a train at a station (NTES "Train has
    arrived at X"), the live counterpart of the training data's
    arrival_reported == True rows. Never a board ETA or a predicted time."""
    station_code: str
    sched_arr: int                 # epoch: scheduled arrival at that station (this run)
    actual_arr: int                # epoch: actual arrival
    arrival_delay_min: float
    reported_at: int               # epoch: when we learned it
    service_date: str              # YYYY-MM-DD the RUN left its origin (run identity, like the dataset's start_date)
    source: str = "ntes_live_status"

    @property
    def run_id(self) -> str:
        return self.service_date


@dataclass
class DelayPoint(_Serde):
    t: int          # observed_at
    d: float        # delay minutes at the interchange (arr for leg1, dep for leg2)


@dataclass
class TrainHistory(_Serde):
    """Rolling memory for one train at one interchange (StationState table item).

    points: ring buffer of the last N (default 6) DISTINCT readings.
    latest: the full latest observation (flags, platform, actuals).
    last_attempt_at: last time a poll that SHOULD have listed this train ran.
    """
    train_no: str
    station_code: str
    points: list = field(default_factory=list)   # list[DelayPoint], oldest first
    latest: Optional[TrainObservation] = None
    last_poll_ok_at: Optional[int] = None         # last successful board poll (train listed or not)
    cancel_streak: int = 0                        # consecutive readings with a cancel flag relevant to this role
    cancel_first_seen_at: Optional[int] = None
    exception_cancelled: Optional[bool] = None    # from NTES exceptions(): True / False / None (not checked or unclear)
    exception_checked_at: Optional[int] = None
    exception_note: Optional[str] = None          # e.g. diversion / partial cancellation listed for the date
    schedule_shift_min: Optional[float] = None    # NTES's scheduled time now differs from the trip's by this much
    last_outcome: Optional[str] = None            # ObservationOutcome value of the latest poll
    last_outcome_at: Optional[int] = None
    last_outcome_detail: Optional[str] = None
    outcome_counts: dict = field(default_factory=dict)
    corrections: list = field(default_factory=list)   # audit trail of CORRECTED readings (last 20)
    stop_reports: list = field(default_factory=list)  # StopReports GROUPED BY RUN (service_date): last 4 per run,
                                                      # 3 most recent runs (daily long-distance trains overlap)
    _nested = {"points": [DelayPoint], "latest": TrainObservation, "stop_reports": [StopReport]}

    @property
    def last_observed_at(self) -> Optional[int]:
        return self.latest.observed_at if self.latest else None


# ------------------------------------------------------------------ trip & profile
@dataclass
class DelayPrior(_Serde):
    """Belief about a train's delay at the interchange BEFORE live data exists.
    Person 1 can fill this per train from history (e.g. Kaggle / own NTES logs)."""
    mean_min: float = 15.0
    sd_min: float = 25.0


@dataclass
class Trip(_Serde):
    trip_id: str
    user_id: str
    interchange: str                     # station code where the passenger changes
    leg1_train: str
    leg1_sched_arr: int                  # epoch: scheduled ARRIVAL of leg 1 at interchange
    leg2_train: str
    leg2_sched_dep: int                  # epoch: scheduled DEPARTURE of leg 2 from interchange
    travel_date: str = ""                # YYYY-MM-DD leg 1 START date (date it leaves its origin)
    leg2_start_date: str = ""            # YYYY-MM-DD leg 2 START date (needed to read NTES exceptions)
    leg2_sched_arr_dest: Optional[int] = None  # epoch: leg 2 scheduled arrival at passenger's destination
    alt_goal: str = "balanced"           # alternatives ranking: balanced | earliest | least_waiting | safest
    leg1_origin: str = ""
    leg2_destination: str = ""
    leg1_platform: Optional[str] = None  # timetable/known platform, if any
    leg2_platform: Optional[str] = None
    leg2_originates_here: bool = False   # leg 2 starts at the interchange (rake usually ready, delay ~0)
    mobility: Mobility = Mobility.SOLO
    risk_tolerance: RiskTolerance = RiskTolerance.BALANCED
    quiet_hours: Optional[tuple] = None  # (start_min, end_min) IST minute-of-day, may wrap midnight
    leg1_prior: Optional[DelayPrior] = None
    created_at: int = 0
    _enums = {"mobility": Mobility, "risk_tolerance": RiskTolerance}
    _nested = {"leg1_prior": DelayPrior}

    @property
    def scheduled_buffer_min(self) -> float:
        return (self.leg2_sched_dep - self.leg1_sched_arr) / 60.0

    def validate(self) -> None:
        """Raise ValueError for trips that cannot be right. Call at POST /trips."""
        if not self.interchange:
            raise ValueError("interchange station is required")
        for name in ("leg1_sched_arr", "leg2_sched_dep", "leg2_sched_arr_dest"):
            check_epoch_seconds(name, getattr(self, name))
        if self.leg2_sched_arr_dest is not None and self.leg2_sched_arr_dest <= self.leg2_sched_dep:
            raise ValueError("leg 2 arrives at the destination before it leaves the interchange")
        if self.leg1_train == self.leg2_train:
            raise ValueError("leg 1 and leg 2 are the same train")
        buf = self.scheduled_buffer_min
        if buf <= 0:
            raise ValueError(
                f"leg 2 departs {abs(buf):.0f} min BEFORE leg 1 arrives at {self.interchange} "
                "- wrong date or day-offset (midnight rollover?)")
        if buf > 24 * 60:
            raise ValueError(
                f"scheduled connection gap is {buf/60:.1f} h (>24 h) - wrong travel date?")
        if self.quiet_hours is not None:
            s, e = self.quiet_hours
            if not (0 <= s < 1440 and 0 <= e < 1440):
                raise ValueError("quiet_hours must be minute-of-day values in [0, 1440)")


# ------------------------------------------------------------------ outputs
@dataclass
class Reason(_Serde):
    code: str
    text: str
    weight: float = 0.0   # rough importance for ordering (higher = shown first)


@dataclass
class LegEstimate(_Serde):
    train_no: str
    role: str                         # "leg1" | "leg2"
    trust: DataTrust
    age_min: Optional[float]          # minutes since last reading was true; None if never
    n_points: int
    reported_delay_min: Optional[float]   # last reported value
    projected_delay_min: float        # central (median) projection at the interchange
    sigma_min: float                  # overall spread used for sampling
    p10_delay_min: float
    p90_delay_min: float
    trend_min_per_min: float          # robust slope of delay (min of delay per min of clock)
    expected_time: int                # epoch: projected arrival (leg1) / departure (leg2)
    confirmed: bool = False           # arrival (leg1) / departure (leg2) actually happened
    platform: Optional[str] = None
    _enums = {"trust": DataTrust}


@dataclass
class TransferEstimate(_Serde):
    median_min: float
    p90_min: float
    walk_min: float
    coach_min: float
    boarding_min: float
    mobility_factor: float
    crowd_factor: float
    platform_known: bool
    from_platform: Optional[str]
    to_platform: Optional[str]
    log_sd: float
    layout_source: str = "default"   # "measured" (verified walk times) | "profile" (estimated) | "default" (unknown station)
    route: str = "standard"          # "standard" | "step_free"
    notes: list = field(default_factory=list)   # e.g. "lift reported out of service"


@dataclass
class RiskEvaluation(_Serde):
    trip_id: str
    evaluated_at: int
    p_miss: float                    # probability of missing the connection
    p_miss_se: float                 # Monte Carlo standard error
    slack_expected_min: float        # E[leg2 departure - (leg1 arrival + transfer)]
    slack_median_min: float
    slack_p10_min: float             # conservative (80% interval lower end)
    slack_p90_min: float
    scheduled_buffer_min: float
    leg1: LegEstimate
    leg2: LegEstimate
    transfer: TransferEstimate
    data_trust: DataTrust            # trust of the reading that matters most (leg 1 until it arrives)
    terminal: Optional[str] = None   # MISSED / CONNECTED once leg 2 has left (or time passed), else None
    terminal_reason: Optional[str] = None
    leg1_cancel: CancelState = CancelState.NONE
    leg2_cancel: CancelState = CancelState.NONE
    cancel_reason: Optional[str] = None
    reasons: list = field(default_factory=list)   # list[Reason], most important first
    n_samples: int = 0
    model_status: str = "UNCALIBRATED"            # UI: label p_miss with p_miss_label while uncalibrated
    timeline: dict = field(default_factory=dict)  # epochs for a connection timeline chart (see risk_engine)
    prediction: dict = field(default_factory=dict)  # which delay predictor was used, versions, fallback reason
    p_miss_label: str = "Estimated chance of missing (experimental model)"
    _enums = {"data_trust": DataTrust, "leg1_cancel": CancelState, "leg2_cancel": CancelState}
    _nested = {"leg1": LegEstimate, "leg2": LegEstimate, "transfer": TransferEstimate,
               "reasons": [Reason]}


@dataclass
class Alert(_Serde):
    trip_id: str
    alert_seq: int
    kind: AlertKind
    status: TripStatus
    urgency: Urgency
    created_at: int
    p_miss: float
    title: str
    message: str
    data_trust: DataTrust
    reasons: list = field(default_factory=list)  # list[Reason]
    needs_fallbacks: bool = False
    plan: Optional["FallbackOption"] = None        # the passenger's original connection, for comparison
    alternatives: list = field(default_factory=list)  # list[FallbackOption]: top replacement options only
    _enums = {"kind": AlertKind, "status": TripStatus, "urgency": Urgency, "data_trust": DataTrust}

    @property
    def idempotency_key(self) -> str:
        return f"{self.trip_id}#{self.alert_seq}"


@dataclass
class MonitorState(_Serde):
    """Per-trip alerting memory (stored on the Trips item).

    Person 3: write it back with a CONDITIONAL update `alert_seq = :expected`
    (the value you read) so two overlapping Lambda runs never double-alert.
    """
    trip_id: str
    status: TripStatus = TripStatus.SAFE
    alert_seq: int = 0
    last_alerted_status: TripStatus = TripStatus.SAFE
    last_alert_at: Optional[int] = None
    pending_dir: int = 0              # +1 escalation pending, -1 de-escalation pending, 0 none
    pending_count: int = 0
    stale_episode_notified: bool = False
    last_stale_notice_at: Optional[int] = None
    alerts_sent: int = 0
    last_p_miss: Optional[float] = None
    p_history: list = field(default_factory=list)   # [[t, p], ...] last 24 ticks for sparkline
    closed: bool = False
    status_changed_at: Optional[int] = None
    cancel_alerted: bool = False      # we told the user about a (reported/confirmed) cancellation
    _enums = {"status": TripStatus, "last_alerted_status": TripStatus}


@dataclass
class FallbackOption(_Serde):
    """A train the passenger could take from the interchange to their destination.

    INPUT (Person 1's finder): train_no, train_name, type_code/type_label,
    sched_dep (at interchange), sched_arr_dest, platform, cancelled.
    Live status comes from the SAME interchange board the poller already reads:
    pass that train's TrainHistory in alt_histories (no extra NTES calls).

    OUTPUT (filled by alternatives.rank_alternatives).
    """
    train_no: str
    train_name: str = ""
    type_label: str = ""
    sched_dep: int = 0                # epoch at interchange
    sched_arr_dest: int = 0           # epoch at passenger's destination
    type_code: str = ""               # NTES code (RAJ, SHT, VNDB, SUF, MEX, PAS, ...)
    live_delay_min: Optional[float] = None
    platform: Optional[str] = None
    cancelled: bool = False
    # --- filled by the engine ---
    is_plan: bool = False             # the passenger's original connecting train
    p_miss: Optional[float] = None    # chance of NOT catching it
    p_catch: Optional[float] = None
    expected_dep: Optional[int] = None        # live-adjusted departure (epoch)
    expected_arr_dest: Optional[int] = None   # live-adjusted arrival at destination (epoch)
    expected_arr_with_backup: Optional[int] = None  # E[arrival] if you aim for it and fall back if you miss it
    wait_min: Optional[float] = None          # expected wait at the station if you catch it
    night_wait_min: Optional[float] = None
    boarding: str = "UNKNOWN"                 # UNRESERVED_LIKELY | RESERVED_ONLY | UNKNOWN
    live_status: str = ""                     # e.g. "running 25 min late (updated 3 min ago)"
    live_trust: Optional[str] = None
    next_if_missed: Optional[str] = None      # train_no you'd most likely fall back to
    feasible: Optional[bool] = None
    tier: str = ""                            # YOUR_PLAN | BEST | BACKUP | LONG_WAIT | LONG_SHOT
    dest_code: str = ""                       # where this option takes the passenger (should be their destination)
    why: str = ""                             # why it is ranked where it is
    rank: Optional[int] = None
    score: Optional[float] = None             # lower = better (minutes-equivalent)
    slack_median_min: Optional[float] = None
    note: str = ""


@dataclass
class TickResult(_Serde):
    """Everything one evaluation tick produces for one trip."""
    evaluation: RiskEvaluation
    state: MonitorState
    alert: Optional[Alert] = None
    transitioned: bool = False
    previous_status: Optional[TripStatus] = None
    held_alert_reason: Optional[str] = None   # e.g. "quiet_hours" if an alert was held back
    ask_outcome: bool = False                 # trip closed -> ask "Did you make it?"
    plan: Optional[FallbackOption] = None     # original connection (kept SEPARATE from replacements)
    alternatives: list = field(default_factory=list)  # replacement trains, ranked, recomputed EVERY tick
    headline: str = ""                        # one line combining connection risk AND data confidence
    _enums = {"previous_status": TripStatus}
    _nested = {"evaluation": RiskEvaluation, "state": MonitorState, "alert": Alert,
               "alternatives": [FallbackOption], "plan": FallbackOption}


Alert._nested = {"reasons": [Reason], "alternatives": [FallbackOption], "plan": FallbackOption}


def trip_fingerprint(user_id: str, leg1_train: str, leg2_train: str, travel_date: str, interchange: str) -> str:
    """Deterministic trip id: creating the same trip twice (double tap, retry)
    maps to the same id, so POST /trips can use a conditional put
    (attribute_not_exists(trip_id)) and stay idempotent."""
    import hashlib
    key = "|".join([user_id, leg1_train, leg2_train, travel_date, interchange]).encode()
    return "trp_" + hashlib.sha256(key).hexdigest()[:20]
