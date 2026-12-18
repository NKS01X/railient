"""Small, dependency-free statistics used by the engine (stdlib only)."""
from __future__ import annotations

import math
from statistics import NormalDist, median

_STD = NormalDist()
_EPS = 1e-12


def phi(z: float) -> float:
    """Standard normal CDF via math.erf."""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def phi_inv(u: float) -> float:
    u = min(max(u, _EPS), 1.0 - _EPS)
    return _STD.inv_cdf(u)


# ---------------------------------------------------------------- split normal
class SplitNormal:
    """Two-piece normal: mode m, left spread sl, right spread sr.

    Used for delays: right-skewed (sr > sl) because a delay grows easily
    (fog, crossings, signals) and shrinks slowly (schedule slack).
    Supports an optional lower truncation bound `lo` (exact, by inverse-CDF).
    """

    def __init__(self, m: float, sl: float, sr: float, lo: float | None = None):
        if sl <= 0 or sr <= 0:
            raise ValueError("spreads must be positive")
        self.m, self.sl, self.sr = float(m), float(sl), float(sr)
        self.p_left = sl / (sl + sr)
        self.lo = lo
        self._f_lo = self._cdf_raw(lo) if lo is not None else 0.0
        if self._f_lo >= 1.0 - 1e-9:
            # Bound far in the right tail: distribution collapses onto the bound.
            self._f_lo = 1.0 - 1e-9

    @classmethod
    def from_sigma(cls, m: float, sigma: float, skew: float, lo: float | None = None) -> "SplitNormal":
        """sigma = average of the two half-spreads; skew = sr/sl (>= 1 => right skew)."""
        sigma = max(sigma, 1e-6)
        skew = max(skew, 1e-6)
        sl = 2.0 * sigma / (1.0 + skew)
        sr = 2.0 * sigma * skew / (1.0 + skew)
        return cls(m, sl, sr, lo)

    def _cdf_raw(self, x: float) -> float:
        if x < self.m:
            return 2.0 * self.sl / (self.sl + self.sr) * phi((x - self.m) / self.sl)
        return self.p_left + 2.0 * self.sr / (self.sl + self.sr) * (phi((x - self.m) / self.sr) - 0.5)

    def _ppf_raw(self, u: float) -> float:
        if u < self.p_left:
            return self.m + self.sl * phi_inv(u * (self.sl + self.sr) / (2.0 * self.sl))
        return self.m + self.sr * phi_inv(0.5 + (u - self.p_left) * (self.sl + self.sr) / (2.0 * self.sr))

    def cdf(self, x: float) -> float:
        if self.lo is not None:
            if x < self.lo:
                return 0.0
            return (self._cdf_raw(x) - self._f_lo) / (1.0 - self._f_lo)
        return self._cdf_raw(x)

    def ppf(self, u: float) -> float:
        """Quantile function. With truncation: maps u in (0,1) into [lo, inf)."""
        if self.lo is not None:
            u = self._f_lo + u * (1.0 - self._f_lo)
        x = self._ppf_raw(u)
        if self.lo is not None and x < self.lo:
            x = self.lo
        return x

    def untruncated_mean(self) -> float:
        return self.m + math.sqrt(2.0 / math.pi) * (self.sr - self.sl)


# ---------------------------------------------------------------- lognormal
class LogNormal:
    """Transfer time: positive, right-skewed. Parametrised by median and log-sd."""

    def __init__(self, median_: float, log_sd: float, floor: float = 0.0):
        self.median = max(float(median_), 1e-6)
        self.s = max(float(log_sd), 1e-6)
        self.mu = math.log(self.median)
        self.floor = floor

    def ppf(self, u: float) -> float:
        return max(self.floor, math.exp(self.mu + self.s * phi_inv(u)))

    def cdf(self, x: float) -> float:
        if x <= 0:
            return 0.0
        return phi((math.log(x) - self.mu) / self.s)

    def mean(self) -> float:
        return math.exp(self.mu + 0.5 * self.s ** 2)

    def var(self) -> float:
        return (math.exp(self.s ** 2) - 1.0) * math.exp(2 * self.mu + self.s ** 2)


# ---------------------------------------------------------------- robust trend
def theil_sen(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Robust slope + intercept. points = [(x, y), ...].

    Median of pairwise slopes: one junk reading can't swing it (unlike least
    squares). Returns (slope, intercept). Requires >= 2 distinct x.
    """
    slopes = []
    n = len(points)
    for i in range(n):
        for j in range(i + 1, n):
            dx = points[j][0] - points[i][0]
            if dx != 0:
                slopes.append((points[j][1] - points[i][1]) / dx)
    if not slopes:
        return 0.0, median([p[1] for p in points]) if points else 0.0
    b = median(slopes)
    a = median([y - b * x for x, y in points])
    return b, a


def mad_sd(residuals: list[float]) -> float:
    """Robust standard deviation estimate from residuals (1.4826 * MAD)."""
    if len(residuals) < 3:
        return 0.0
    med = median(residuals)
    return 1.4826 * median([abs(r - med) for r in residuals])


def quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated quantile of an already sorted list."""
    if not sorted_vals:
        raise ValueError("empty")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac
