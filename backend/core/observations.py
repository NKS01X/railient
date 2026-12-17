"""Ingesting board polls into per-train history + the DataTrust engine.

Pure functions. Person 3 stores TrainHistory on the StationState table
(PK = STN#<code>, SK = TRAIN#<no>) and calls ingest() after every poll.
"""
from __future__ import annotations

import copy
from typing import Optional

from .config import EngineConfig, DEFAULT_CONFIG
from .models import (CancelState, DataTrust, DelayPoint, ObservationOutcome, StationBoard, StopReport,
                     TrainHistory, TrainObservation, check_epoch_seconds)

LEG1, LEG2 = "leg1", "leg2"


def _sanitize(obs: TrainObservation, cfg: EngineConfig) -> TrainObservation:
    o = copy.copy(obs)
    lim = cfg.propagation.junk_delay_max_min
    if o.delay_arr_min is not None and abs(o.delay_arr_min) > lim:
        o.delay_arr_min = None
    if o.delay_dep_min is not None and abs(o.delay_dep_min) > lim:
        o.delay_dep_min = None
    if o.received_at and o.observed_at > o.received_at:
        o.observed_at = o.received_at   # a reading can't be from the future
    return o


def relevant_delay(obs: TrainObservation, role: str) -> Optional[float]:
    """Leg 1 cares about ARRIVAL at the interchange, leg 2 about DEPARTURE.

    Fallbacks: leg 1 with only a departure delay -> use it (halt is short, and a
    later departure implies at most that late an arrival... we accept it as the
    best available). Leg 2 with only an arrival delay -> subtract a 5 min halt
    allowance (trains often shorten halts to recover) and floor at 0: this is
    the conservative direction because leg-2 lateness helps the passenger.
    """
    if role == LEG1:
        if obs.delay_arr_min is not None:
            return float(obs.delay_arr_min)
        if obs.delay_dep_min is not None:
            return float(obs.delay_dep_min)
        return None
    if obs.delay_dep_min is not None:
        return max(0.0, float(obs.delay_dep_min))
    if obs.delay_arr_min is not None:
        return max(0.0, float(obs.delay_arr_min) - 5.0)
    return None


def role_cancel_flag(obs: TrainObservation, role: str) -> bool:
    """Does this reading say the train will NOT serve the passenger here?
    Leg 1 must ARRIVE at the interchange; leg 2 (and alternatives) must DEPART
    from it. A leg-1 train terminating at the interchange (dep_cancelled) or a
    leg-2 train starting there (arr_cancelled) is harmless."""
    if role == LEG1:
        return obs.cancelled is True or obs.arr_cancelled is True
    return obs.cancelled is True or obs.dep_cancelled is True


MAX_FETCH_SKEW_S = 10 * 60        # received_at vs board.fetched_at
MAX_READING_AGE_S = 36 * 3600     # a "reading" older than this at fetch time is junk. Generous on
                                  # purpose: a long-distance train's last real update can be many hours
                                  # old; such readings are kept and simply become STALE (wide uncertainty).
MAX_ETA_GAP_S = 12 * 3600


def validate_observation(obs: TrainObservation, board: StationBoard) -> Optional[str]:
    """Return a reason string if the reading must be ignored, else None."""
    try:
        for name in ("observed_at", "received_at", "sched_arr", "sched_dep", "eta", "etd",
                     "actual_arr", "actual_dep"):
            check_epoch_seconds(name, getattr(obs, name))
        check_epoch_seconds("board.fetched_at", board.fetched_at)
    except ValueError as e:
        return str(e)
    if obs.observed_at > obs.received_at + 120:
        return (f"observed_at is {obs.observed_at - obs.received_at} s AFTER received_at "
                "(clock skew or timezone error)")
    if abs(obs.received_at - board.fetched_at) > MAX_FETCH_SKEW_S:
        return (f"received_at differs from the poll time by {abs(obs.received_at - board.fetched_at) // 60} min "
                "(clock skew or mixed-up timezone)")
    if obs.observed_at < obs.received_at - MAX_READING_AGE_S:
        return "reading is more than 36 h older than its fetch time"
    return None


def _set_outcome(h: TrainHistory, outcome: ObservationOutcome, at: int, detail: Optional[str] = None):
    h.last_outcome, h.last_outcome_at, h.last_outcome_detail = outcome.value, at, detail
    h.outcome_counts = dict(h.outcome_counts or {})
    h.outcome_counts[outcome.value] = h.outcome_counts.get(outcome.value, 0) + 1


def _same_values(a: TrainObservation, b: TrainObservation) -> bool:
    keys = ("delay_arr_min", "delay_dep_min", "cancelled", "arr_cancelled", "dep_cancelled",
            "has_arrived", "has_departed", "platform", "actual_arr", "actual_dep")
    return all(getattr(a, k) == getattr(b, k) for k in keys)


def ingest(hist: TrainHistory, board: StationBoard, role: str,
           cfg: EngineConfig = DEFAULT_CONFIG, expected_sched: Optional[int] = None) -> TrainHistory:
    """Return a NEW TrainHistory updated with one board poll.

    expected_sched: the trip's scheduled time of this train at this station
    (leg1_sched_arr / leg2_sched_dep). Pass it: it makes sure we read THIS
    run of the train and not yesterday's late-running one with the same number.

    Idempotent: delivering the same poll twice changes nothing but the
    DUPLICATE counter. h.last_outcome says what happened (ObservationOutcome).
    """
    h = copy.deepcopy(hist)
    if board.station_code != h.station_code:
        _set_outcome(h, ObservationOutcome.WRONG_STATION, board.fetched_at, board.station_code)
        return h
    if not board.ok:
        _set_outcome(h, ObservationOutcome.POLL_FAILED, board.fetched_at, board.error)
        return h  # failed poll: we learned nothing
    h.last_poll_ok_at = max(h.last_poll_ok_at or 0, board.fetched_at)
    raw, how = board.match_train(h.train_no, expected_sched)
    if raw is None:
        _set_outcome(h, ObservationOutcome(how), board.fetched_at)
        return h  # absent, or only another day's run: no update, trust ages naturally
    bad = validate_observation(raw, board)
    if bad:
        _set_outcome(h, ObservationOutcome.INVALID, board.fetched_at, bad)
        return h
    clamped = max(0, raw.observed_at - raw.received_at)
    obs = _sanitize(raw, cfg)
    # Retimed train: NTES delays are relative to NTES's CURRENT schedule, the
    # engine works relative to the trip's stored schedule. Re-base the delay.
    if expected_sched is not None:
        board_sched = obs.sched_arr if role == LEG1 else obs.sched_dep
        if board_sched is not None:
            shift = (board_sched - expected_sched) / 60.0
            h.schedule_shift_min = shift if abs(shift) >= 1 else None
            if abs(shift) >= 1:
                if obs.delay_arr_min is not None:
                    obs.delay_arr_min += shift
                if obs.delay_dep_min is not None:
                    obs.delay_dep_min += shift
    last_t = h.last_observed_at
    if last_t is not None and obs.observed_at < last_t:
        _set_outcome(h, ObservationOutcome.OUT_OF_ORDER, board.fetched_at, obs.observation_id)
        return h  # out-of-order delivery: keep the newer reading
    if last_t is not None and obs.observed_at == last_t and h.latest is not None:
        if _same_values(obs, h.latest):
            _set_outcome(h, ObservationOutcome.DUPLICATE, board.fetched_at, obs.observation_id)
            return h
        outcome = ObservationOutcome.CORRECTED
        keys = ("delay_arr_min", "delay_dep_min", "cancelled", "arr_cancelled", "dep_cancelled",
                "has_arrived", "has_departed", "platform")
        h.corrections = (list(h.corrections or []) + [{
            "observation_id": obs.observation_id, "received_at": board.fetched_at,
            "old": {k: getattr(h.latest, k) for k in keys if getattr(h.latest, k) != getattr(obs, k)},
            "new": {k: getattr(obs, k) for k in keys if getattr(h.latest, k) != getattr(obs, k)},
        }])[-20:]
    else:
        outcome = ObservationOutcome.FOUND
    is_new = last_t is None or obs.observed_at > last_t
    if role_cancel_flag(obs, role):
        if is_new:
            h.cancel_streak += 1
            if h.cancel_streak == 1:
                h.cancel_first_seen_at = obs.observed_at
    else:
        h.cancel_streak, h.cancel_first_seen_at = 0, None
    # Flags (cancel / arrived / departed) come from the newest reading. NTES
    # occasionally restores a cancelled train, so we don't make cancel sticky.
    # Arrived/departed ARE made sticky: once a train has left, it has left.
    if h.latest is not None:
        if h.latest.has_arrived is True and obs.has_arrived is not True:
            obs.has_arrived, obs.actual_arr = True, obs.actual_arr or h.latest.actual_arr
        if h.latest.has_departed is True and obs.has_departed is not True:
            obs.has_departed, obs.actual_dep = True, obs.actual_dep or h.latest.actual_dep
    h.latest = obs
    d = relevant_delay(obs, role)
    if d is not None:
        if h.points and h.points[-1].t == obs.observed_at:
            h.points[-1] = DelayPoint(obs.observed_at, d)   # same reading time: corrected value
        else:
            h.points.append(DelayPoint(obs.observed_at, d))
        n = cfg.propagation.history_points
        if len(h.points) > n:
            h.points = h.points[-n:]
    _set_outcome(h, outcome, board.fetched_at,
                 obs.observation_id + (f" (observed_at clamped by {clamped} s)" if clamped else ""))
    return h


def assess_trust(hist: Optional[TrainHistory], sched_time: int, now: int,
                 cfg: EngineConfig = DEFAULT_CONFIG) -> tuple[DataTrust, Optional[float], float]:
    """Returns (trust, age_min, blind_min).

    age_min:   minutes since the last reading was true (None if never seen).
    blind_min: minutes we have been blind BEYOND the normal ping interval;
               this feeds the uncertainty widening.
    A train we have never seen is only 'blind' once it SHOULD be on the board
    (sched_time - board_window). Before that we're on the prior, which is fine.
    """
    t = cfg.trust
    last = hist.last_observed_at if hist else None
    if last is None:
        expected_from = sched_time - int(t.board_window_min * 60)
        if now < expected_from:
            return DataTrust.PRIOR, None, 0.0
        waited = (now - expected_from) / 60.0
        trust = DataTrust.STALE if waited > t.stale_after_min else DataTrust.AGING
        return trust, None, max(0.0, waited - t.expected_ping_min)
    age = max(0.0, (now - last) / 60.0)
    if age <= t.fresh_max_min:
        trust = DataTrust.FRESH
    elif age <= t.stale_after_min:
        trust = DataTrust.AGING
    else:
        trust = DataTrust.STALE
    return trust, age, max(0.0, age - t.expected_ping_min)


def apply_exception_check(hist: TrainHistory, cancelled_on_date: Optional[bool], checked_at: int,
                          note: Optional[str] = None) -> TrainHistory:
    """Record the result of NTES exceptions(train_no) for the trip's run date.
    cancelled_on_date: True = listed as (fully) cancelled that date, False =
    not listed, None = unclear (partial cancellation, parse problem)."""
    h = copy.deepcopy(hist)
    h.exception_cancelled = cancelled_on_date
    h.exception_checked_at = checked_at
    h.exception_note = note      # ExceptionReport.note_on(date): diversion / partial cancellation
    return h


def cancel_state(hist: Optional[TrainHistory], cfg: EngineConfig = DEFAULT_CONFIG) -> tuple[CancelState, str]:
    """Combine board flags and the exceptions list into NONE / REPORTED / CONFIRMED.

    * >= confirm_readings consecutive flagged board readings -> CONFIRMED
    * listed as cancelled in NTES exceptions for the run date  -> CONFIRMED,
      unless a NEWER board reading lists the train running normally (live wins)
    * one flagged reading                                       -> REPORTED
    """
    if hist is None:
        return CancelState.NONE, ""
    latest = hist.latest
    running_after_check = (latest is not None and hist.cancel_streak == 0
                           and hist.exception_checked_at is not None
                           and latest.observed_at > hist.exception_checked_at)
    if hist.cancel_streak >= cfg.cancel.confirm_readings:
        return CancelState.CONFIRMED, "board"
    if hist.exception_cancelled is True and not running_after_check:
        return CancelState.CONFIRMED, "exceptions"
    if hist.cancel_streak >= 1:
        return CancelState.REPORTED, "board"
    return CancelState.NONE, ""


MAX_RUN_DAYS = 4          # a run's scheduled stops lie within [start date, start date + 4 days)


def ingest_stop_report(hist: TrainHistory, rep: StopReport, keep: int = 4,
                       keep_runs: int = 3) -> tuple[TrainHistory, str]:
    """Add one genuine upstream arrival report. Returns (new history, outcome):
    FOUND | DUPLICATE | OUT_OF_ORDER | INVALID. Idempotent.

    Reports are grouped by RUN (service_date). Duplicate and ordering checks are
    made within the same run only; reports of different runs are never mixed
    (daily trains, and long-distance runs that overlap the next day's run).
    Kept: the last `keep` reports of each of the `keep_runs` most recent runs."""
    from datetime import date as _date
    h = copy.deepcopy(hist)
    try:
        for k in ("sched_arr", "actual_arr", "reported_at"):
            check_epoch_seconds(k, getattr(rep, k))
        start = _date.fromisoformat(str(rep.service_date))
    except (ValueError, TypeError):
        return h, "INVALID"
    run_midnight = int(datetime_at_ist_midnight(start))
    if not (run_midnight - 3600 <= rep.sched_arr < run_midnight + MAX_RUN_DAYS * 86400):
        return h, "INVALID"        # scheduled time can't belong to a run that started on service_date
    if not (-120 <= rep.arrival_delay_min <= 720) or rep.actual_arr > rep.reported_at + 120:
        return h, "INVALID"
    if abs((rep.actual_arr - rep.sched_arr) / 60.0 - rep.arrival_delay_min) > 2:
        return h, "INVALID"        # delay must equal actual - scheduled (within rounding)
    reps = list(h.stop_reports or [])
    same = [r for r in reps if r.service_date == rep.service_date]
    for r in same:
        if r.station_code == rep.station_code and r.sched_arr == rep.sched_arr:
            return h, "DUPLICATE"
    if same and rep.actual_arr < same[-1].actual_arr:
        return h, "OUT_OF_ORDER"
    reps.append(rep)
    runs = sorted({r.service_date for r in reps})[-keep_runs:]
    kept = []
    for run in runs:
        kept += [r for r in reps if r.service_date == run][-keep:]
    h.stop_reports = kept
    return h, "FOUND"


def reports_for_run(hist: Optional[TrainHistory], service_date: str) -> list:
    """Reports of ONE run, in arrival order. The only way the predictor reads them."""
    if hist is None or not service_date:
        return []
    return sorted((r for r in (hist.stop_reports or []) if r.service_date == service_date),
                  key=lambda r: r.actual_arr)


def datetime_at_ist_midnight(d) -> int:
    from datetime import datetime as _dt
    from .timeutil import IST
    return int(_dt(d.year, d.month, d.day, tzinfo=IST).timestamp())
