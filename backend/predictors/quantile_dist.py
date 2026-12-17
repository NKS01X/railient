"""A distribution built from three predicted quantiles.

Below the median: normal with sd_L = (Q50 - Q10) / z90; above: sd_R = (Q90 - Q50) / z90,
each half carrying half the mass. Skew is kept (the PDF's single normal,
sd = (Q90-Q10)/2.5631, would force symmetry). Tails beyond Q10/Q90 are
normal-shaped: that part is an ASSUMPTION, not learned.

EXACTNESS - read before relying on it:
  * With extra_sd = 0 and no lower bound, F(Q10)=0.1, F(Q50)=0.5, F(Q90)=0.9 exactly
    (after crossing repair; each half-sd is also floored at MIN_SD = 0.5 min).
  * extra_sd > 0 (used for stale reports) WIDENS both halves: the median stays Q50
    but the effective 10th/90th percentiles move outward beyond the model's Q10/Q90.
  * lo (a physical lower bound, e.g. "not arrived yet" / max-early) TRUNCATES and
    renormalises: every effective quantile moves up (the median too, if lo cuts
    into the left half). The result is still a proper, monotone distribution.
  So the risk engine works with the model's quantiles ADJUSTED for staleness and
  facts; RiskEvaluation.prediction["ml"] reports the model's raw (calibrated) ones.

Same interface as stats.SplitNormal (ppf/cdf, optional exact lower truncation),
so the existing Monte Carlo uses it unchanged.
"""
from __future__ import annotations

import math

from backend.core.stats import phi, phi_inv

Z90 = 1.2815515655446004
MIN_SD = 0.5


class QuantileDist:
    def __init__(self, q10: float, q50: float, q90: float, extra_sd: float = 0.0, lo: float | None = None):
        q10, q50, q90 = sorted((float(q10), float(q50), float(q90)))   # repair crossing
        self.m = q50
        sl = max(MIN_SD, (q50 - q10) / Z90)
        sr = max(MIN_SD, (q90 - q50) / Z90)
        self.sl = math.sqrt(sl * sl + extra_sd * extra_sd)
        self.sr = math.sqrt(sr * sr + extra_sd * extra_sd)
        self.lo = lo
        self._f_lo = min(self._cdf_raw(lo), 1 - 1e-9) if lo is not None else 0.0

    def _cdf_raw(self, x: float) -> float:
        return phi((x - self.m) / (self.sl if x < self.m else self.sr))

    def _ppf_raw(self, u: float) -> float:
        z = phi_inv(u)
        return self.m + z * (self.sl if u < 0.5 else self.sr)

    def cdf(self, x: float) -> float:
        if self.lo is not None:
            if x < self.lo:
                return 0.0
            return (self._cdf_raw(x) - self._f_lo) / (1.0 - self._f_lo)
        return self._cdf_raw(x)

    def ppf(self, u: float) -> float:
        if self.lo is not None:
            u = self._f_lo + u * (1.0 - self._f_lo)
        x = self._ppf_raw(u)
        return max(x, self.lo) if self.lo is not None else x
