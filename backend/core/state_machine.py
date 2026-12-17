"""Alert Intelligence: decides the trip status and WHETHER to tell the user.

Principles (each one is covered by a unit test):
  1. Hysteresis bands: enter AT_RISK at 15 %, leave only below 10 %, etc.
     (thresholds shift with the user's risk tolerance, and become 'cautious'
     when there are no alternative trains).
  2. Confirmation: a band change needs `confirm_ticks` consecutive ticks that
     agree - EXCEPT escalations when we are very sure (p >= 0.85) or the
     connecting train leaves soon (<= 45 min): then we escalate immediately.
  3. We alert on SEVERITY ABOVE WHAT WE LAST TOLD THE USER, not on every
     transition. A flap AT_RISK -> SAFE -> AT_RISK never sends a 2nd warning
     unless we already sent the all-clear in between, and the all-clear itself
     waits `recovery_min_gap_min` after the last alert.
  4. Data staleness is NOT a status. A STALE episode produces at most one
     "limited confidence" note, only if risk is not negligible, with a cooldown,
     and not while an escalation is pending (that alert carries the wording).
     An all-clear is never sent while risk is climbing back up.
  5. Cancellations: one flagged board reading = CANCEL_REPORTED (trip stays
     open, alert held) unless leg 2 leaves within 45 min (then an URGENT,
     clearly-unconfirmed warning). Confirmed by a 2nd reading or the NTES
     exceptions list -> CANCELLED alert. If the train shows up running again we
     send ONE correction (only if we had told the user). A cancelled trip is
     closed only after the connection time has passed. MISSED always alerts.
  6. Quiet hours hold non-urgent alerts; they are re-checked next tick and go
     out later only if still true.
  7. One alert per tick max. alert_seq increments exactly when an alert is
     emitted; Person 3 writes state with `alert_seq = :expected` so overlapping
     Lambda runs cannot double-send.
  8. While leg 1 is only on its PRIOR (no live data expected yet), status is
     shown on the dashboard but escalation alerts are held.
"""
from __future__ import annotations

import copy
from typing import Optional

from .config import EngineConfig, DEFAULT_CONFIG
from .models import (Alert, AlertKind, CancelState, DataTrust, FallbackOption, MonitorState, Reason,
                     RiskEvaluation, RiskTolerance, TickResult, Trip, TripStatus, Urgency)
from .timeutil import fmt_ist, fmt_pct, in_quiet_hours

_BY_SEV = {0: TripStatus.SAFE, 1: TripStatus.AT_RISK, 2: TripStatus.LIKELY_MISS}


class AlertStateMachine:
    def __init__(self, cfg: EngineConfig = DEFAULT_CONFIG):
        self.cfg = cfg

    # ------------------------------------------------------------- bands
    def thresholds(self, trip: Trip, no_alternatives: bool = False) -> tuple:
        tol = RiskTolerance.CAUTIOUS if no_alternatives else RiskTolerance(trip.risk_tolerance)
        return tuple(self.cfg.alert.thresholds[tol.value])

    @staticmethod
    def target_band(p: float, current: TripStatus, th: tuple) -> TripStatus:
        enter_r, exit_r, enter_l, exit_l = th
        by_enter = 2 if p >= enter_l else 1 if p >= enter_r else 0
        cur = current.severity if current in _BY_SEV.values() else 0
        if by_enter >= cur:
            return _BY_SEV[by_enter]
        by_exit = 2 if p >= exit_l else 1 if p >= exit_r else 0
        return _BY_SEV[min(cur, by_exit)]

    # ------------------------------------------------------------- step
    def step(self, trip: Trip, state: MonitorState, ev: RiskEvaluation, now: int,
             no_alternatives: bool = False, alternatives: Optional[list] = None,
             plan: Optional[FallbackOption] = None) -> TickResult:
        res = self._step(trip, state, ev, now, no_alternatives, list(alternatives or []), plan)
        res.plan, res.alternatives = plan, list(alternatives or [])
        res.headline = headline(res.state.status, ev.data_trust, res.state.closed)
        return res

    def _step(self, trip: Trip, state: MonitorState, ev: RiskEvaluation, now: int,
              no_alternatives: bool, alts: list, plan: Optional[FallbackOption]) -> TickResult:
        ac = self.cfg.alert
        s = copy.deepcopy(state)
        prev = s.status
        s.last_p_miss = ev.p_miss
        s.p_history = (list(s.p_history) + [[now, ev.p_miss]])[-ac.p_history_len:]

        if s.closed:
            return TickResult(evaluation=ev, state=s, previous_status=prev, alternatives=alts)

        # ---- 0. cancellations (reported / confirmed / restored) ----------------
        if ev.leg1_cancel != CancelState.NONE or ev.leg2_cancel != CancelState.NONE:
            return self._cancel_step(trip, s, ev, now, prev, alts, plan)
        if prev in (TripStatus.CANCEL_REPORTED, TripStatus.CANCELLED):
            restored = self._restore(trip, s, ev, now, prev, alts, no_alternatives, plan)
            if restored is not None:
                return restored
            prev = s.status   # silently restored to SAFE: continue with the normal rules

        minutes_left = (ev.leg2.expected_time - now) / 60.0

        # ---- 1. terminal outcomes ------------------------------------------
        if ev.terminal:
            new = TripStatus(ev.terminal)
            s.status, s.status_changed_at, s.closed = new, now, True
            s.pending_dir, s.pending_count = 0, 0
            alert = None
            if new == TripStatus.MISSED:
                alert = self._emit(s, trip, ev, AlertKind.MISSED, new, Urgency.URGENT, now, alts, True, plan)
            ask = new == TripStatus.CONNECTED or (new == TripStatus.MISSED and not ev.leg2.confirmed)
            return TickResult(evaluation=ev, state=s, alert=alert, transitioned=True,
                              previous_status=prev, ask_outcome=ask, alternatives=alts)

        # ---- 2. band with hysteresis + confirmation -------------------------
        th = self.thresholds(trip, no_alternatives)
        target = self.target_band(ev.p_miss, prev, th)
        direction = (target.severity > prev.severity) - (target.severity < prev.severity)
        transitioned = False
        if direction == 0:
            s.pending_dir, s.pending_count = 0, 0
        else:
            if s.pending_dir == direction:
                s.pending_count += 1
            else:
                s.pending_dir, s.pending_count = direction, 1
            immediate = direction > 0 and (ev.p_miss >= ac.immediate_escalation_p
                                           or minutes_left <= ac.immediate_window_min)
            if s.pending_count >= ac.confirm_ticks or immediate:
                s.status, s.status_changed_at = target, now
                s.pending_dir, s.pending_count = 0, 0
                transitioned = True

        # ---- 3. staleness episode bookkeeping --------------------------------
        if ev.data_trust in (DataTrust.FRESH, DataTrust.PRIOR):
            s.stale_episode_notified = False

        # ---- 4. what (if anything) to send ------------------------------------
        quiet = in_quiet_hours(now, trip.quiet_hours)
        capped = s.alerts_sent >= ac.max_alerts_per_trip
        held: Optional[str] = None
        alert: Optional[Alert] = None

        if s.status.severity > s.last_alerted_status.severity:
            urg = (Urgency.URGENT if s.status == TripStatus.LIKELY_MISS
                   and minutes_left <= ac.urgent_window_min else Urgency.NORMAL)
            if ev.data_trust == DataTrust.PRIOR:
                held = "awaiting_live_data"
            elif capped:
                held = "alert_cap"
            elif quiet and urg != Urgency.URGENT:
                held = "quiet_hours"
            else:
                alert = self._emit(s, trip, ev, AlertKind.RISK_ESCALATION, s.status, urg, now, alts, True, plan)
                s.last_alerted_status = s.status
                if ev.data_trust == DataTrust.STALE:
                    s.stale_episode_notified = True   # message already says "limited confidence"
                    s.last_stale_notice_at = now
        elif s.status == TripStatus.SAFE and s.last_alerted_status.severity > 0:
            since = (now - (s.last_alert_at or 0)) / 60.0
            if s.pending_dir > 0 or ev.p_miss >= th[0]:
                held = "risk_rising_again"      # never say "all clear" while it's climbing back
            elif since < ac.recovery_min_gap_min:
                held = "recovery_too_soon"
            elif capped:
                held = "alert_cap"
            elif quiet:
                held = "quiet_hours"
            else:
                alert = self._emit(s, trip, ev, AlertKind.RISK_RECOVERY, s.status, Urgency.LOW, now, alts, False, plan)
                s.last_alerted_status = TripStatus.SAFE

        # A pending escalation will carry the "limited confidence" wording next
        # tick; sending a separate stale note now would be two messages in a row.
        if alert is None and held is None and ev.data_trust == DataTrust.STALE \
                and not s.stale_episode_notified and s.pending_dir <= 0:
            matters = (ev.p_miss >= ac.stale_notice_min_p
                       or ev.slack_p10_min < ac.stale_notice_slack_p10_min
                       or s.status.severity >= 1)
            cooled = (s.last_stale_notice_at is None
                      or (now - s.last_stale_notice_at) / 60.0 >= ac.stale_notice_cooldown_min)
            if matters and cooled and not capped and not quiet:
                alert = self._emit(s, trip, ev, AlertKind.STALE_DATA, s.status, Urgency.LOW, now, alts, False, plan)
                s.stale_episode_notified = True
                s.last_stale_notice_at = now

        return TickResult(evaluation=ev, state=s, alert=alert, transitioned=transitioned,
                          previous_status=prev, held_alert_reason=held, alternatives=alts)

    # ------------------------------------------------------------- cancellations
    def _cancel_step(self, trip: Trip, s: MonitorState, ev: RiskEvaluation, now: int,
                     prev: TripStatus, alts: list, plan: Optional[FallbackOption] = None) -> TickResult:
        cc = self.cfg.cancel
        confirmed = CancelState.CONFIRMED in (ev.leg1_cancel, ev.leg2_cancel)
        leg2_side = ev.leg1_cancel == CancelState.NONE   # leg-1 cancellation takes precedence
        new = TripStatus.CANCELLED if confirmed else TripStatus.CANCEL_REPORTED
        transitioned = new != prev
        s.status = new
        if transitioned:
            s.status_changed_at = now
        s.pending_dir, s.pending_count = 0, 0
        dep = max(trip.leg2_sched_dep, ev.leg2.expected_time)   # live-adjusted departure
        minutes_left = (dep - now) / 60.0

        if now > dep + cc.close_grace_min * 60:
            s.closed = True    # connection time is long gone: stop monitoring
            return TickResult(evaluation=ev, state=s, transitioned=transitioned,
                              previous_status=prev, alternatives=alts)

        alert, held = None, None
        if not s.cancel_alerted:
            if confirmed:
                urg = Urgency.URGENT if minutes_left <= 180 else Urgency.NORMAL
                if urg != Urgency.URGENT and in_quiet_hours(now, trip.quiet_hours):
                    held = "quiet_hours"
                else:
                    alert = self._emit(s, trip, ev, AlertKind.CANCELLED, new, urg, now, alts, leg2_side, plan)
                    s.cancel_alerted = True
            elif minutes_left <= cc.urgent_window_min:
                # No time to wait for confirmation: warn now, clearly marked unconfirmed.
                alert = self._emit(s, trip, ev, AlertKind.CANCEL_REPORTED, new, Urgency.URGENT, now,
                                   alts, leg2_side, plan)
                s.cancel_alerted = True
            else:
                held = "awaiting_cancel_confirmation"
        return TickResult(evaluation=ev, state=s, alert=alert, transitioned=transitioned,
                          previous_status=prev, held_alert_reason=held, alternatives=alts)

    def _restore(self, trip: Trip, s: MonitorState, ev: RiskEvaluation, now: int, prev: TripStatus,
                 alts: list, no_alternatives: bool, plan: Optional[FallbackOption] = None) -> Optional[TickResult]:
        """A train we thought cancelled shows up running. If we had told the
        user, send ONE correction carrying the current risk; otherwise resume
        normal monitoring silently (returns None)."""
        s.pending_dir, s.pending_count = 0, 0
        s.status_changed_at = now
        if not s.cancel_alerted:
            s.status = TripStatus.SAFE
            return None
        band = self.target_band(ev.p_miss, TripStatus.SAFE, self.thresholds(trip, no_alternatives))
        s.status = band
        urg = Urgency.URGENT if (ev.leg2.expected_time - now) / 60.0 <= 2 * self.cfg.cancel.urgent_window_min \
            else Urgency.NORMAL
        # A correction undoes something we told them: it is never held back.
        alert = self._emit(s, trip, ev, AlertKind.CANCEL_RETRACTED, band, urg, now, alts,
                           band != TripStatus.SAFE, plan)
        s.cancel_alerted = False
        s.last_alerted_status = band
        return TickResult(evaluation=ev, state=s, alert=alert, transitioned=True,
                          previous_status=prev, alternatives=alts)

    # ------------------------------------------------------------- messages
    def _emit(self, s: MonitorState, trip: Trip, ev: RiskEvaluation, kind: AlertKind,
              status: TripStatus, urgency: Urgency, now: int, alts: list,
              with_alternatives: bool, plan: Optional[FallbackOption] = None) -> Alert:
        s.alert_seq += 1
        s.alerts_sent += 1
        s.last_alert_at = now
        shown = [FallbackOption.from_dict(o.to_dict()) for o in alts[:3]] if with_alternatives else []
        plan_copy = FallbackOption.from_dict(plan.to_dict()) if (with_alternatives and plan is not None) else None
        title, msg = self._text(trip, ev, kind, status, shown)
        return Alert(trip_id=trip.trip_id, alert_seq=s.alert_seq, kind=kind, status=status,
                     urgency=urgency, created_at=now, p_miss=ev.p_miss, title=title, message=msg,
                     data_trust=ev.data_trust, reasons=[Reason.from_dict(r.to_dict()) for r in ev.reasons[:5]],
                     needs_fallbacks=with_alternatives, plan=plan_copy, alternatives=shown)

    @staticmethod
    def _best_line(shown: list) -> str:
        best = next((o for o in shown if o.tier == "BEST"), None)
        if best is None:
            return ""
        name = f" {best.train_name}" if best.train_name else ""
        arr = f", arrives ~{fmt_ist(best.expected_arr_dest)}" if best.expected_arr_dest else ""
        return (f" Best option now: {best.train_no}{name} leaving ~{fmt_ist(best.expected_dep)} "
                f"({fmt_pct(best.p_catch or 0)} chance to catch{arr}).")

    def _text(self, trip: Trip, ev: RiskEvaluation, kind: AlertKind, status: TripStatus,
              shown: list) -> tuple[str, str]:
        stn, t1, t2 = trip.interchange, trip.leg1_train, trip.leg2_train
        pct = fmt_pct(ev.p_miss)
        exp = " (experimental estimate)" if ev.model_status != "CALIBRATED" else ""
        conf = ""
        if ev.data_trust == DataTrust.STALE:
            conf = " Live updates for your train have been patchy, so this is a cautious estimate."
        elif ev.data_trust == DataTrust.AGING:
            conf = " (Last live update was a while ago.)"
        l1, t = ev.leg1, ev.transfer
        best = self._best_line(shown)
        leg1_side = ev.leg1_cancel != CancelState.NONE
        if kind == AlertKind.CANCEL_REPORTED:
            tail = (f" Options from {stn} may not help; check trains from where you are now." if leg1_side
                    else best)
            return ("Your connection may be cancelled (unconfirmed)",
                    f"{ev.cancel_reason}. Please confirm at the station enquiry counter or 139 before "
                    f"acting.{tail}")
        if kind == AlertKind.CANCELLED:
            if leg1_side:
                return (f"Train {t1} will not reach {stn}",
                        f"{ev.cancel_reason}. Your connection at {stn} can't be made with this train; "
                        f"check trains from where you are now.")
            return (f"Connecting train {t2} cancelled", f"{ev.cancel_reason}.{best}")
        if kind == AlertKind.CANCEL_RETRACTED:
            return (f"Update: train {t1 if leg1_side else t2} is running",
                    f"The station board now lists it as running, so ignore our earlier cancellation "
                    f"message. Estimated chance of missing {t2} at {stn}: {pct}.")
        if kind == AlertKind.MISSED:
            return (f"Connection at {stn} missed", f"{ev.terminal_reason}.{best}")
        if kind == AlertKind.RISK_RECOVERY:
            return (f"Your {stn} connection looks OK again",
                    f"Train {t1} is now expected at {fmt_ist(l1.expected_time)}. "
                    f"Estimated chance of missing {t2}: {pct}. No action needed.")
        if kind == AlertKind.STALE_DATA:
            return (f"Limited live data for train {t1}",
                    f"We haven't had a live update for train {t1} for a while, so we've widened our "
                    f"estimate. Estimated chance of missing {t2} at {stn}: {pct}. We'll tell you if it gets worse.")
        head = "Connection likely to be missed" if status == TripStatus.LIKELY_MISS else "Connection at risk"
        body = (f"Train {t1} is expected at {stn} around {fmt_ist(l1.expected_time)} "
                f"(~{l1.projected_delay_min:.0f} min late). Changing to {t2} takes about "
                f"{t.median_min:.0f} min; your spare time is about {ev.slack_median_min:.0f} min. "
                f"Estimated chance of missing {t2}: {pct}{exp}.{conf}")
        if status == TripStatus.LIKELY_MISS:
            body += best or " Consider an alternative now."
        else:
            body += best.replace("Best option now", "Backup if it gets worse") if best else ""
        return f"{head} at {stn}", body


def evaluate_tick(engine, machine: AlertStateMachine, trip: Trip, leg1_hist, leg2_hist,
                  state: MonitorState, now: int, no_alternatives: Optional[bool] = None,
                  options: Optional[list] = None, alt_histories: Optional[dict] = None,
                  leg1_schedule=None) -> TickResult:
    """The one call the poller Lambda makes per due trip.

    options:       candidate trains from the interchange to the destination
                   (Person 1's finder). Ranked EVERY tick, returned in
                   TickResult.alternatives and attached to alerts.
    alt_histories: {train_no: TrainHistory} for those trains, ingested from the
                   same interchange board poll (gives their live status).
    leg1_schedule: TrainSchedule of leg 1 (needed only by the ML predictor's features).
    no_alternatives: override; by default derived from the ranking (no
                   feasible alternative -> cautious alert thresholds).
    """
    ev = engine.evaluate(trip, leg1_hist, leg2_hist, now, leg1_schedule=leg1_schedule)
    plan, alts = None, []
    if options is not None:
        plan, alts = engine.rank_alternatives(trip, leg1_hist, leg2_hist, now, options, alt_histories,
                                              leg2_cancel=ev.leg2_cancel, leg1_schedule=leg1_schedule)
        if no_alternatives is None:
            no_alternatives = not any(o.feasible for o in alts)
    return machine.step(trip, state, ev, now, no_alternatives=bool(no_alternatives),
                        alternatives=alts, plan=plan)


_HEADLINES = {
    ("SAFE", False): "Connection looks safe",
    ("SAFE", True): "Connection currently looks safe, but live updates are old",
    ("AT_RISK", False): "Connection at risk",
    ("AT_RISK", True): "Connection at risk, and the estimate is uncertain (updates are old)",
    ("LIKELY_MISS", False): "Connection likely to be missed",
    ("LIKELY_MISS", True): "Connection likely to be missed (updates are old, so this is uncertain)",
}


def headline(status: TripStatus, trust: DataTrust, closed: bool = False) -> str:
    """One line that never hides either dimension: connection risk AND data confidence."""
    if status == TripStatus.CANCEL_REPORTED:
        return "A train in your connection may be cancelled (not confirmed yet)"
    if status == TripStatus.CANCELLED:
        return "A train in your connection is cancelled"
    if status == TripStatus.MISSED:
        return "Connection missed"
    if status == TripStatus.CONNECTED:
        return "Connection time has passed; you very likely made it"
    if trust == DataTrust.PRIOR:
        return {"SAFE": "Connection looks fine so far (live tracking starts closer to arrival)"}.get(
            status.value, _HEADLINES[(status.value, False)] + " (based on typical delays; no live data yet)")
    return _HEADLINES[(status.value, trust == DataTrust.STALE)]
