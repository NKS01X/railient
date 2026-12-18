"""Delay projection ("delay propagation") for each leg AT THE INTERCHANGE.

Leg 1 (incoming), from the newest reading (t0, d0):
  1. Robust trend v = Theil-Sen slope over the recent readings, capped to
     [leg1_trend_min, leg1_trend_max] so one spike can't explode the forecast.
  2. Damped-trend projection to the moment of arrival. The arrival time itself
     depends on the delay, so we solve the fixed point
         D = d0 + v * tau * (1 - exp(-h(D)/tau)),   h(D) = sched_arr + D - t0
     (a contraction because |v| < 1, so simple iteration converges).
  3. Uncertainty (minutes^2):
         var = obs_sd^2 + q * H + (blind_k * blind)^2 + resid_sd^2
     H     = minutes from the last reading to the projected arrival
             (includes the time we've already been blind: a random walk
             doesn't stop because we stopped watching),
     blind = minutes without data beyond the normal ping interval
             (missing pings in fog are correlated with trouble),
     resid = scatter of readings around the trend (noisy/jumpy data).
  4. Right-skewed split-normal around D, truncated below by facts:
     a train that was "not arrived" at time t cannot arrive before t, and
     cannot be more than max_early_min early.

Leg 2 (connecting) is handled CONSERVATIVELY because its lateness HELPS:
  * no data -> assume it leaves exactly on time (it can't leave early),
  * never extrapolate it getting later (trend capped at 0),
  * its delay credit decays as its data ages,
  * symmetric spread (no right-skew bonus), clamped - not renormalised - at
   its earliest possible departure.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .config import EngineConfig, DEFAULT_CONFIG
from .models import DataTrust, DelayPrior, LegEstimate, TrainHistory
from .observations import LEG1, LEG2, assess_trust
from statistics import median

from .stats import SplitNormal, mad_sd, theil_sen


@dataclass
class LegProjection:
    role: str
    train_no: str
    sched_time: int
    trust: DataTrust
    age_min: Optional[float]
    blind_min: float
    n_points: int
    reported_delay_min: Optional[float]
    trend: float
    resid_sd: float
    platform: Optional[str]
    cancelled: bool
    confirmed: bool                 # arrival (leg1) / departure (leg2) actually happened
    fixed_delay: Optional[float]    # deterministic delay (confirmed, or leg2 with no data)
    dist: Optional[SplitNormal]
    sigma: float
    mode: float
    floor: Optional[float] = None   # clamp (not renormalise) samples below this

    def sample(self, u: float) -> float:
        if self.fixed_delay is not None:
            return self.fixed_delay
        x = self.dist.ppf(u)
        if self.floor is not None and x < self.floor:
            x = self.floor
        return x

    def q(self, p: float) -> float:
        return self.sample(p)

    def to_estimate(self) -> LegEstimate:
        med = self.q(0.5)
        return LegEstimate(
            train_no=self.train_no, role=self.role, trust=self.trust,
            age_min=None if self.age_min is None else round(self.age_min, 1),
            n_points=self.n_points,
            reported_delay_min=self.reported_delay_min,
            projected_delay_min=round(med, 1),
            sigma_min=round(self.sigma, 2),
            p10_delay_min=round(self.q(0.10), 1),
            p90_delay_min=round(self.q(0.90), 1),
            trend_min_per_min=round(self.trend, 3),
            expected_time=int(self.sched_time + med * 60),
            confirmed=self.confirmed,
            platform=self.platform,
        )


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _level_trend(points, t0: int, cfg: EngineConfig, danger_up: bool,
                 v_bounds: tuple = (-1.0, 1.0)) -> tuple[float, float, float]:
    """Robust (level at t0, trend, residual sd) from recent readings.

    * Theil-Sen line through the recent readings (median of pairwise slopes).
    * Trend is used only with >= min_points over >= min_span, and is SHRUNK by
      its own significance: v_eff = v * v^2 / (v^2 + se^2). A steady creep
      (se ~ 0) keeps its full slope; jittery data (se ~ v) gets ~no trend.
    * Level is the fitted value at the newest reading, except that a newest
      reading beyond the noise band in the dangerous direction is taken as-is.
    """
    pc = cfg.propagation
    latest = points[-1].d
    recent = [p for p in points if p.t >= t0 - pc.history_max_age_min * 60]
    if len(recent) < 3:
        # Too few readings for a robust fit. With two, a change in the
        # comfortable direction waits for confirmation (same rule as below).
        if len(recent) == 2:
            prev = recent[-2].d
            return (max(prev, latest) if danger_up else min(prev, latest)), 0.0, 0.0
        return latest, 0.0, 0.0
    xy = [((p.t - t0) / 60.0, p.d) for p in recent]
    v, a = theil_sen(xy)
    resid = mad_sd([y - (a + v * x) for x, y in xy])     # noise around the free fit
    # The LEVEL must respect the same trend limits as the projection: otherwise
    # a steep fitted line (one jump at the end) leaks into the level. Refit the
    # intercept with the slope clamped to this leg's allowed range.
    vc = min(max(v, v_bounds[0]), v_bounds[1])
    if vc != v:
        a = median([y - vc * x for x, y in xy])
    span = (recent[-1].t - recent[0].t) / 60.0
    if len(recent) >= pc.min_points_for_trend and span >= pc.min_span_for_trend_min and v != 0.0:
        xm = sum(x for x, _ in xy) / len(xy)
        sxx = sum((x - xm) ** 2 for x, _ in xy)
        se = resid / math.sqrt(sxx) if sxx > 0 else 0.0
        v_eff = v * (v * v) / (v * v + se * se)
    else:
        v_eff = 0.0
    thr = max(pc.jump_k * resid, pc.jump_min_min)
    jump = latest - a
    if (danger_up and jump > thr) or (not danger_up and -jump > thr):
        level = latest
    else:
        level = a
    if not danger_up:
        # Connecting train: never assume it is later than its latest report
        # (a steep fitted line can overshoot the newest reading).
        level = min(level, latest)
    return level, v_eff, resid


def _solve_damped(d0: float, v: float, sched: int, t0: int, tau: float) -> tuple[float, float]:
    """Fixed point D = d0 + v*tau*(1-exp(-h/tau)), h = max(0, (sched - t0)/60 + D).
    Returns (D, h)."""
    base = (sched - t0) / 60.0
    d = d0
    for _ in range(100):
        h = max(0.0, base + d)
        nd = d0 + v * tau * (1.0 - math.exp(-h / tau))
        if abs(nd - d) < 1e-7:
            d = nd
            break
        d = nd
    return d, max(0.0, base + d)


def _variance(h: float, blind: float, resid: float, cfg: EngineConfig) -> float:
    pc = cfg.propagation
    return pc.obs_sd_min ** 2 + pc.diffusion_min2_per_min * h + (pc.blind_k * blind) ** 2 + resid ** 2


def project_leg1(hist: Optional[TrainHistory], train_no: str, sched_arr: int, now: int,
                 prior: Optional[DelayPrior] = None,
                 cfg: EngineConfig = DEFAULT_CONFIG) -> LegProjection:
    pc = cfg.propagation
    trust, age, blind = assess_trust(hist, sched_arr, now, cfg)
    latest = hist.latest if hist else None
    points = list(hist.points) if hist else []
    reported = points[-1].d if points else None
    platform = latest.platform if latest else None
    cancelled = bool(latest and (latest.cancelled or latest.arr_cancelled))
    common = dict(role=LEG1, train_no=train_no, sched_time=sched_arr, age_min=age,
                  n_points=len(points), reported_delay_min=reported, platform=platform,
                  cancelled=cancelled)

    # Confirmed arrival -> no uncertainty left on leg 1.
    if latest is not None and latest.has_arrived is True:
        if latest.actual_arr:
            d = (latest.actual_arr - sched_arr) / 60.0
        elif reported is not None:
            d = reported
        else:  # arrived at some point before this reading: assume the latest possible
            d = (latest.observed_at - sched_arr) / 60.0
        d = max(d, -pc.max_early_min)
        return LegProjection(trust=DataTrust.FRESH, blind_min=0.0, trend=0.0, resid_sd=0.0,
                             confirmed=True, fixed_delay=d, dist=None, sigma=0.0, mode=d, **common)

    # Hard lower bound from facts (only when the provider EXPLICITLY said "not arrived").
    lo = -pc.max_early_min
    if latest is not None and latest.has_arrived is False:
        lo = max(lo, (latest.observed_at - sched_arr) / 60.0)

    if not points:
        p = prior or DelayPrior()
        mode = p.mean_min
        sigma = math.sqrt(p.sd_min ** 2 + (pc.blind_k * blind) ** 2)
        v, resid = 0.0, 0.0
    else:
        t0 = points[-1].t
        d0, v, resid = _level_trend(points, t0, cfg, danger_up=True,
                                    v_bounds=(pc.leg1_trend_min, pc.leg1_trend_max))
        v = _clamp(v, pc.leg1_trend_min, pc.leg1_trend_max)
        mode, h = _solve_damped(d0, v, sched_arr, t0, pc.trend_damping_min)
        sigma = math.sqrt(_variance(h, blind, resid, cfg))
    dist = SplitNormal.from_sigma(mode, sigma, pc.right_skew, lo=lo)
    return LegProjection(trust=trust, blind_min=blind, trend=v, resid_sd=resid,
                         confirmed=False, fixed_delay=None, dist=dist, sigma=sigma, mode=mode,
                         **common)


def project_leg2(hist: Optional[TrainHistory], train_no: str, sched_dep: int, now: int,
                 cfg: EngineConfig = DEFAULT_CONFIG) -> LegProjection:
    pc = cfg.propagation
    trust, age, blind = assess_trust(hist, sched_dep, now, cfg)
    latest = hist.latest if hist else None
    points = list(hist.points) if hist else []
    reported = points[-1].d if points else None
    platform = latest.platform if latest else None
    cancelled = bool(latest and (latest.cancelled or latest.dep_cancelled))
    common = dict(role=LEG2, train_no=train_no, sched_time=sched_dep, age_min=age,
                  n_points=len(points), reported_delay_min=reported, platform=platform,
                  cancelled=cancelled)

    if latest is not None and latest.has_departed is True:
        if latest.actual_dep:
            d = (latest.actual_dep - sched_dep) / 60.0
        elif reported is not None:
            d = reported
        else:
            d = 0.0   # departed, time unknown: earliest possible = conservative
        d = max(0.0, d)
        return LegProjection(trust=DataTrust.FRESH, blind_min=0.0, trend=0.0, resid_sd=0.0,
                             confirmed=True, fixed_delay=d, dist=None, sigma=0.0, mode=d, **common)

    # Fact: if it had not departed at observed_at, it departs no earlier than that.
    lo = 0.0
    if latest is not None and latest.has_departed is False:
        lo = max(lo, (latest.observed_at - sched_dep) / 60.0)

    if not points:
        # No delay info: assume on time (or the factual lower bound). Most conservative.
        return LegProjection(trust=trust, blind_min=blind, trend=0.0, resid_sd=0.0,
                             confirmed=False, fixed_delay=lo, dist=None, sigma=0.0, mode=lo,
                             **common)

    t0 = points[-1].t
    d0, v, resid = _level_trend(points, t0, cfg, danger_up=False,
                                v_bounds=(pc.leg2_trend_min, pc.leg2_trend_max))
    v = _clamp(v, pc.leg2_trend_min, pc.leg2_trend_max)
    d, h = _solve_damped(d0, v, sched_dep, t0, pc.trend_damping_min)
    stale_extra = max(0.0, (age or 0.0) - cfg.trust.fresh_max_min)
    credit = math.exp(-stale_extra / pc.leg2_credit_tau_min)
    mode = max(lo, d * credit)
    sigma = math.sqrt(_variance(h, blind, resid, cfg))
    # Symmetric spread around the (already conservative) projection, CLAMPED at
    # the lower bound rather than renormalised: mass that would mean "leaves
    # before it can" becomes "leaves on time". Renormalising would quietly
    # credit the passenger with connecting-train delay nobody reported.
    # (We keep P(miss) unbiased here; caution lives in the alert thresholds.)
    dist = SplitNormal.from_sigma(mode, sigma, 1.0)
    return LegProjection(trust=trust, blind_min=blind, trend=v, resid_sd=resid,
                         confirmed=False, fixed_delay=None, dist=dist, sigma=sigma, mode=mode,
                         floor=lo, **common)
