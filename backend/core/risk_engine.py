"""RiskEngine: turns two patchy delay histories + a transfer model into
P(miss the connection), an interval for the spare time, and reasons.

    slack = scheduled_buffer + D2 - D1 - T          (minutes)
    miss  <=> slack < 0

  D1 = leg-1 arrival delay at the interchange      (propagation.project_leg1)
  D2 = leg-2 departure delay from the interchange  (propagation.project_leg2)
  T  = this passenger's transfer time              (transfer.TransferModel)

Monte Carlo with N Latin-hypercube samples. The random numbers are seeded by
trip_id only ("common random numbers"): the same trip sees the same draws on
every tick, so P(miss) changes ONLY when the data changes - Monte Carlo noise
can never cause an alert to flap.

An analytic Gaussian approximation (math.erf) is provided as a cross-check and
for unit tests.
"""
from __future__ import annotations

import hashlib
import math
import random
from typing import Optional

from .config import EngineConfig, DEFAULT_CONFIG
from .models import (CancelState, DataTrust, FallbackOption, Mobility, Reason, RiskEvaluation,
                     TrainHistory, Trip, TripStatus)
from .observations import cancel_state
from .propagation import LegProjection, project_leg1, project_leg2
from .stats import LogNormal, phi, phi_inv, quantile
from .timeutil import fmt_ist
from .transfer import StationRegistry, TransferModel


def _seed(key: str) -> int:
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:16], 16)


def lhs_uniforms(key: str, n: int, dims: int) -> list[list[float]]:
    """Latin hypercube: each dimension has exactly one draw in each of n strata.
    Deterministic for a given key. Much lower error than plain Monte Carlo for
    the smooth, monotone quantity we estimate."""
    rng = random.Random(_seed(key))
    cols = []
    for _ in range(dims):
        perm = list(range(n))
        rng.shuffle(perm)
        cols.append([(perm[i] + rng.random()) / n for i in range(n)])
    return cols


class RiskEngine:
    def __init__(self, cfg: EngineConfig = DEFAULT_CONFIG, stations: StationRegistry | None = None,
                 predictor=None):
        """predictor: optional DelayPredictor (backend/predictors). The engine never
        imports XGBoost; without a predictor, or in mode 'mathematical', nothing changes."""
        self.cfg = cfg
        self.transfer = TransferModel(stations, cfg)
        self.predictor = predictor
        self._u_cache: dict[tuple[str, int], list[list[float]]] = {}

    # ------------------------------------------------------------- leg-1 predictor choice
    def leg1_projection(self, trip: Trip, leg1_hist: Optional[TrainHistory], now: int,
                        leg1_schedule=None) -> tuple[LegProjection, dict]:
        """The ONE leg-1 projection used everywhere (risk, timeline, alternatives).
        Returns (projection, info). info records mode, which predictor was used,
        model/feature-schema versions and the fallback reason - store it."""
        pc = self.cfg.prediction
        mode = "hybrid" if pc.mode == "ml" else pc.mode      # 'ml' never runs without the fallback
        p_math = project_leg1(leg1_hist, trip.leg1_train, trip.leg1_sched_arr, now, trip.leg1_prior, self.cfg)
        info = {"mode": mode, "used": "mathematical", "fallback_reason": None,
                "mathematical": {"q10": round(p_math.q(0.1), 1), "q50": round(p_math.q(0.5), 1),
                                 "q90": round(p_math.q(0.9), 1)}}
        if mode not in ("shadow", "hybrid"):
            return p_math, info
        if self.predictor is None:
            info["fallback_reason"] = "NO_MODEL"
            return p_math, info
        if p_math.confirmed:
            info["fallback_reason"] = "ALREADY_ARRIVED"
            return p_math, info
        try:
            p_ml, ml = self._ml_projection(trip, leg1_hist, now, leg1_schedule, p_math)
        except Exception as e:     # PredictorUnavailable, or anything unexpected: never break the tick
            info["fallback_reason"] = getattr(e, "reason", "MODEL_ERROR")
            info["fallback_detail"] = str(getattr(e, "detail", "") or e)[:200]
            return p_math, info
        info["ml"] = ml
        info["model_version"] = ml["model_version"]
        info["feature_schema_version"] = ml["feature_schema_version"]
        if mode == "hybrid":
            info["used"] = "ml"
            return p_ml, info
        return p_math, info        # shadow: recorded, not used

    def _ml_projection(self, trip, h, now, schedule, p_math):
        from backend.predictors.features import make_features
        from backend.predictors.interface import PredictorUnavailable
        from backend.predictors.quantile_dist import QuantileDist
        from .observations import reports_for_run
        pc = self.cfg.prediction
        if not trip.travel_date:
            raise PredictorUnavailable("NO_SERVICE_DATE", "trip has no leg-1 start date to identify its run")
        reps = reports_for_run(h, trip.travel_date)      # ONLY this run: never mix daily/overlapping runs
        if reps:
            reps = [r for r in reps if r.actual_arr <= now + 120 and r.reported_at <= now + 120]
            if not reps:
                raise PredictorUnavailable("FUTURE_REPORT", "no upstream report available at evaluation time")
        if not reps:
            other = bool(h is not None and h.stop_reports)
            raise PredictorUnavailable("OTHER_RUN_ONLY" if other else "NO_STOP_REPORT",
                                       "reports exist only for other runs of this train" if other
                                       else "no genuine upstream arrival reported yet")
        if schedule is None:
            raise PredictorUnavailable("NO_SCHEDULE", "leg-1 timetable needed for features")
        cur = reps[-1]
        prev = reps[-2] if len(reps) > 1 else None
        if cur.station_code == trip.interchange:
            raise PredictorUnavailable("AT_TARGET", "train already reported at the interchange")
        codes = [s.code for s in schedule.stops]
        if cur.station_code not in codes or trip.interchange not in codes or \
                codes.index(cur.station_code) >= codes.index(trip.interchange):
            raise PredictorUnavailable("NOT_UPSTREAM", f"{cur.station_code} is not before {trip.interchange}")
        age = (now - cur.actual_arr) / 60.0
        if age > pc.max_report_age_min:
            raise PredictorUnavailable("STALE_REPORT", f"last report {age:.0f} min old")
        f = make_features(trip.leg1_train, schedule.type_code, cur.station_code, cur.sched_arr, cur.actual_arr,
                          cur.arrival_delay_min, trip.interchange, trip.leg1_sched_arr,
                          prev.actual_arr if prev else None, prev.arrival_delay_min if prev else None)
        if f["remaining_sched_min"] <= 0:
            raise PredictorUnavailable("NOT_UPSTREAM", "target not after current stop")
        out = self.predictor.predict(f)
        base = cur.arrival_delay_min
        q10, q50, q90 = base + out.q10, base + out.q50, base + out.q90
        extra = pc.ml_blind_k * max(0.0, age - pc.ml_fresh_window_min)
        lo = p_math.dist.lo if p_math.dist is not None else -self.cfg.propagation.max_early_min
        dist = QuantileDist(q10, q50, q90, extra_sd=extra, lo=lo)
        sigma = (dist.sl + dist.sr) / 2.0
        p = LegProjection(role=p_math.role, train_no=p_math.train_no, sched_time=p_math.sched_time,
                          trust=p_math.trust, age_min=p_math.age_min, blind_min=p_math.blind_min,
                          n_points=p_math.n_points, reported_delay_min=p_math.reported_delay_min,
                          trend=0.0, resid_sd=0.0, platform=p_math.platform, cancelled=p_math.cancelled,
                          confirmed=False, fixed_delay=None, dist=dist, sigma=sigma, mode=q50)
        return p, {"q10": round(q10, 1), "q50": round(q50, 1), "q90": round(q90, 1),
                   "anchor_station": cur.station_code, "anchor_delay": base, "run_id": cur.service_date,
                   "previous_station": prev.station_code if prev else None,
                   "report_age_min": round(age, 1), "extra_sd": round(extra, 2),
                   "crossing_repaired": out.crossing_repaired, "model_version": out.model_version,
                   "feature_schema_version": out.feature_schema_version}

    # ------------------------------------------------------------- sampling
    def _uniforms(self, key: str) -> list[list[float]]:
        n = self.cfg.risk.n_samples
        ck = (key, n)
        if ck not in self._u_cache:
            u1, u2, u3 = lhs_uniforms(key, n, 3)
            rho = self.cfg.risk.leg_correlation
            if rho:
                # Gaussian copula: correlate leg-2 noise with leg-1 noise.
                k = math.sqrt(max(0.0, 1.0 - rho * rho))
                u2 = [phi(rho * phi_inv(a) + k * phi_inv(b)) for a, b in zip(u1, u2)]
            if len(self._u_cache) > 512:
                self._u_cache.clear()
            self._u_cache[ck] = [u1, u2, u3]
        return self._u_cache[ck]

    def _slacks(self, key: str, buffer_min: float, p1: LegProjection, p2: LegProjection,
                tdist: LogNormal) -> list[float]:
        u1, u2, u3 = self._uniforms(key)
        out = [buffer_min + p2.sample(b) - p1.sample(a) - tdist.ppf(c)
               for a, b, c in zip(u1, u2, u3)]
        out.sort()
        return out

    # ------------------------------------------------------------- main API
    def evaluate(self, trip: Trip, leg1_hist: Optional[TrainHistory],
                 leg2_hist: Optional[TrainHistory], now: int, leg1_schedule=None) -> RiskEvaluation:
        cfg = self.cfg
        p1, pinfo = self.leg1_projection(trip, leg1_hist, now, leg1_schedule)
        p2 = project_leg2(leg2_hist, trip.leg2_train, trip.leg2_sched_dep, now, cfg)

        # Platforms: live board beats timetable.
        from_pf = p1.platform or trip.leg1_platform
        to_pf = p2.platform or trip.leg2_platform
        tdist, test = self.transfer.estimate(trip.interchange, from_pf, to_pf, trip.mobility, now)

        slacks = self._slacks(trip.trip_id, trip.scheduled_buffer_min, p1, p2, tdist)
        n = len(slacks)
        misses = sum(1 for s in slacks if s < 0)
        p = misses / n
        se = math.sqrt(max(p * (1 - p), 0.25 / n) / n)   # conservative (LHS is better than this)

        trust = DataTrust.FRESH if p1.confirmed else p1.trust
        c1, src1 = cancel_state(leg1_hist, cfg)
        c2, src2 = cancel_state(leg2_hist, cfg)
        if c1 != CancelState.NONE or c2 != CancelState.NONE:
            terminal, treason = None, None     # the state machine handles cancellations
        else:
            terminal, treason = self._terminal(trip, p1, p2, p, now)
        creason = self._cancel_reason(trip, c1, src1, c2, src2)

        ev = RiskEvaluation(
            trip_id=trip.trip_id, evaluated_at=now,
            p_miss=round(p, 4), p_miss_se=round(se, 4),
            slack_expected_min=round(sum(slacks) / n, 2),
            slack_median_min=round(quantile(slacks, 0.5), 2),
            slack_p10_min=round(quantile(slacks, 0.10), 2),
            slack_p90_min=round(quantile(slacks, 0.90), 2),
            scheduled_buffer_min=round(trip.scheduled_buffer_min, 1),
            leg1=p1.to_estimate(), leg2=p2.to_estimate(), transfer=test,
            data_trust=trust, terminal=terminal, terminal_reason=treason, n_samples=n,
            leg1_cancel=c1, leg2_cancel=c2, cancel_reason=creason,
            model_status=cfg.calibration.status,
            p_miss_label=("Estimated chance of missing" if cfg.calibration.status == "CALIBRATED"
                          else "Estimated chance of missing (experimental model)"),
        )
        ev.prediction = pinfo
        ev.timeline = self._timeline(trip, p1, tdist, ev)
        ev.reasons = self._reasons(trip, ev, p1, p2, leg1_hist, leg2_hist)
        return ev

    # ------------------------------------------------------------- terminal
    def _terminal(self, trip: Trip, p1: LegProjection, p2: LegProjection, p: float,
                  now: int) -> tuple[Optional[str], Optional[str]]:
        decide = self.cfg.risk.missed_decision_p
        if p2.confirmed:
            if p >= decide:
                return TripStatus.MISSED.value, (
                    f"Train {trip.leg2_train} has left {trip.interchange}"
                    + ("" if p1.confirmed else f" and {trip.leg1_train} had not arrived"))
            return TripStatus.CONNECTED.value, f"Train {trip.leg2_train} has left; you very likely made it"
        # No departure confirmation, but it's long past any plausible departure.
        latest_dep = trip.leg2_sched_dep + max(p2.q(0.9), 0.0) * 60 + 30 * 60
        if now > latest_dep:
            if p >= decide:
                return TripStatus.MISSED.value, "Connection time has passed (no live confirmation)"
            return TripStatus.CONNECTED.value, "Connection time has passed (no live confirmation)"
        return None, None

    def _timeline(self, trip: Trip, p1: LegProjection, tdist: LogNormal, ev: RiskEvaluation) -> dict:
        """Everything a connection-timeline chart needs (epochs). 'ready' = when
        the passenger can be at the connecting train's door (arrival + transfer)."""
        u1, _, u3 = self._uniforms(trip.trip_id)
        ready = sorted(p1.sample(a) + tdist.ppf(c) for a, c in zip(u1, u3))
        base = trip.leg1_sched_arr
        at = lambda m: int(base + m * 60)
        return {
            "leg1_sched_arr": trip.leg1_sched_arr,
            "leg1_arr_p10": at(p1.q(0.1)), "leg1_arr_p50": at(p1.q(0.5)), "leg1_arr_p90": at(p1.q(0.9)),
            "ready_p50": at(quantile(ready, 0.5)), "ready_p90": at(quantile(ready, 0.9)),
            "transfer_median_min": ev.transfer.median_min,
            "leg2_sched_dep": trip.leg2_sched_dep, "leg2_dep_expected": ev.leg2.expected_time,
        }

    @staticmethod
    def _cancel_reason(trip: Trip, c1: CancelState, src1: str, c2: CancelState, src2: str) -> Optional[str]:
        def one(train, what, c, src):
            if c == CancelState.NONE:
                return None
            if c == CancelState.REPORTED:
                return f"NTES station board shows train {train} as cancelled {what} (one reading, not yet confirmed)"
            how = "NTES lists it as cancelled for this date" if src == "exceptions" else \
                "confirmed by consecutive station-board readings"
            return f"Train {train} is cancelled {what} ({how})"
        stn = trip.interchange
        parts = [x for x in (one(trip.leg1_train, f"and will not reach {stn}", c1, src1),
                             one(trip.leg2_train, f"from {stn}", c2, src2)) if x]
        return "; ".join(parts) or None

    # ------------------------------------------------------------- reasons
    def _reasons(self, trip: Trip, ev: RiskEvaluation, p1: LegProjection, p2: LegProjection,
                 h1: Optional[TrainHistory] = None, h2: Optional[TrainHistory] = None) -> list[Reason]:
        r: list[Reason] = []
        stn = trip.interchange
        if ev.terminal_reason:
            r.append(Reason("TERMINAL", ev.terminal_reason, 100))
        if ev.cancel_reason:
            r.append(Reason("CANCELLATION", ev.cancel_reason, 110))
        if ev.prediction.get("used") == "ml":
            ml = ev.prediction["ml"]
            r.append(Reason("PREDICTION_SOURCE",
                            f"Delay forecast from the historical-pattern model (experimental), based on its "
                            f"report at {ml['anchor_station']} ({ml['anchor_delay']:.0f} min late, "
                            f"{ml['report_age_min']:.0f} min ago)", 7))
        for h_ in (h1, h2):
            if h_ is not None and h_.exception_note:
                r.append(Reason("EXCEPTION_NOTE", h_.exception_note, 90))
            if h_ is not None and h_.schedule_shift_min:
                r.append(Reason("RETIMED", f"NTES now shows train {h_.train_no} scheduled "
                                           f"{abs(h_.schedule_shift_min):.0f} min "
                                           f"{'later' if h_.schedule_shift_min > 0 else 'earlier'} than when you "
                                           f"registered; we've adjusted for it", 60))
        l1 = ev.leg1
        if p1.confirmed:
            r.append(Reason("LEG1_ARRIVED",
                            f"Train {trip.leg1_train} arrived at {stn} at {fmt_ist(l1.expected_time)} "
                            f"({l1.projected_delay_min:+.0f} min)", 50))
        elif p1.n_points == 0:
            r.append(Reason("LEG1_PRIOR",
                            f"No live position for {trip.leg1_train} yet; using typical delays "
                            f"(likely {l1.p10_delay_min:.0f} to {l1.p90_delay_min:.0f} min late)", 30))
        else:
            ago = f", updated {l1.age_min:.0f} min ago" if l1.age_min is not None else ""
            r.append(Reason("LEG1_DELAY",
                            f"Train {trip.leg1_train} expected at {stn} {l1.projected_delay_min:.0f} min late "
                            f"(reported {p1.reported_delay_min:.0f}{ago})",
                            40 + max(0.0, l1.projected_delay_min)))
            change = _recent_change(h1)
            if change is not None and abs(change[0]) >= 5:
                verb = "grew" if change[0] > 0 else "improved"
                r.append(Reason("DELAY_CHANGE", f"Its delay {verb} by {abs(change[0]):.0f} min in the last "
                                                f"{change[1]:.0f} min", 38 if change[0] > 0 else 12))
            if p1.trend >= 0.1:
                r.append(Reason("DELAY_GROWING",
                                f"Its delay has been growing about {p1.trend*10:.0f} min every 10 min", 35))
            elif p1.trend <= -0.05:
                r.append(Reason("DELAY_RECOVERING",
                                f"It has been making up time (~{-p1.trend*10:.1f} min every 10 min)", 10))
        if not p1.confirmed and p1.trust in (DataTrust.AGING, DataTrust.STALE):
            gap = p1.age_min if p1.age_min is not None else p1.blind_min
            r.append(Reason("STALE_DATA" if p1.trust == DataTrust.STALE else "AGING_DATA",
                            f"No fresh update for {gap:.0f} min, so the estimate is less certain",
                            45 if p1.trust == DataTrust.STALE else 20))
        l2 = ev.leg2
        if p2.confirmed:
            r.append(Reason("LEG2_DEPARTED", f"Train {trip.leg2_train} departed at {fmt_ist(l2.expected_time)}", 60))
        elif p2.n_points and l2.projected_delay_min >= 1:
            r.append(Reason("LEG2_LATE_HELPS",
                            f"Connecting train {trip.leg2_train} is running ~{l2.projected_delay_min:.0f} min late, "
                            f"which gives you extra time (counted cautiously)", 25))
        else:
            r.append(Reason("LEG2_ON_TIME", f"Connecting train {trip.leg2_train} assumed to leave on time "
                                            f"at {fmt_ist(trip.leg2_sched_dep)}", 5))
        t = ev.transfer
        for note in t.notes:
            r.append(Reason("STATION_NOTE", note, 30))
        if t.route == "step_free":
            r.append(Reason("STEP_FREE", f"Using the step-free route (lifts/ramps) at {stn}", 9))
        mob = trip.mobility.value if isinstance(trip.mobility, Mobility) else str(trip.mobility)
        if t.platform_known:
            where = f"platform {t.from_platform} to {t.to_platform}"
        else:
            where = "platforms not announced yet, so we assumed a far platform"
        r.append(Reason("TRANSFER",
                        f"Changing trains at {stn} takes about {t.median_min:.0f} min "
                        f"(up to {t.p90_min:.0f}) for {mob} travel; {where}", 15 + t.median_min))
        if t.layout_source == "default":
            r.append(Reason("LAYOUT_UNKNOWN", f"We have no layout data for {stn}, so the walking time "
                                              f"is a rough estimate", 8))
        elif t.layout_source == "profile":
            r.append(Reason("LAYOUT_ESTIMATED", f"Walking time at {stn} is an estimate "
                                                f"(station layout not measured yet)", 6))
        r.append(Reason("SLACK",
                        f"Spare time after changing: about {ev.slack_median_min:.0f} min "
                        f"(80% range {ev.slack_p10_min:.0f} to {ev.slack_p90_min:.0f})", 12))
        r.sort(key=lambda x: -x.weight)
        return r

    # ------------------------------------------------------------- registration
    def design_check(self, trip: Trip) -> dict:
        """At POST /trips: is this connection risky even if leg 1 is on time?"""
        tdist, t = self.transfer.estimate(trip.interchange, trip.leg1_platform, trip.leg2_platform,
                                          trip.mobility)
        buf = trip.scheduled_buffer_min
        p_on_time = 1.0 - tdist.cdf(buf)
        if buf < t.median_min:
            verdict = "INFEASIBLE"
        elif buf < t.p90_min:
            verdict = "TIGHT"
        else:
            verdict = "OK"
        return {"verdict": verdict, "scheduled_buffer_min": round(buf, 1),
                "transfer_median_min": t.median_min, "transfer_p90_min": t.p90_min,
                "p_miss_if_on_time": round(p_on_time, 4),
                "tolerable_delay_min": round(buf - t.median_min, 1)}

    # ------------------------------------------------------------- alternatives
    def rank_alternatives(self, trip: Trip, leg1_hist: Optional[TrainHistory],
                          leg2_hist: Optional[TrainHistory], now: int, options: list[FallbackOption],
                          alt_histories: Optional[dict] = None, goal: Optional[str] = None,
                          leg2_cancel: CancelState = CancelState.NONE, leg1_schedule=None):
        """See alternatives.rank_alternatives. Returns (plan, replacements)."""
        from .alternatives import rank_alternatives
        return rank_alternatives(self, trip, leg1_hist, leg2_hist, now, options, alt_histories,
                                 goal, leg2_cancel, leg1_schedule)


def _recent_change(h: Optional[TrainHistory], window_min: float = 45.0):
    """(change in reported delay, minutes covered) over the recent window, or None."""
    if h is None or len(h.points) < 2:
        return None
    last = h.points[-1]
    first = next((p for p in h.points if p.t >= last.t - window_min * 60), None)
    if first is None or first is last or (last.t - first.t) < 10 * 60:
        return None
    return last.d - first.d, (last.t - first.t) / 60.0


# ----------------------------------------------------------------- cross-check
def analytic_p_miss(buffer_min: float, d1_mean: float, d1_sd: float, d2_mean: float, d2_sd: float,
                    t_mean: float, t_sd: float, rho: float = 0.0) -> float:
    """Gaussian approximation: slack ~ N(mu, s^2); P(miss) = Phi(-mu/s).
    Used by tests to check the Monte Carlo engine."""
    mu = buffer_min + d2_mean - d1_mean - t_mean
    var = d1_sd ** 2 + d2_sd ** 2 + t_sd ** 2 - 2 * rho * d1_sd * d2_sd
    if var <= 0:
        return 1.0 if mu < 0 else 0.0
    return 0.5 * (1.0 + math.erf((-mu / math.sqrt(var)) / math.sqrt(2.0)))
