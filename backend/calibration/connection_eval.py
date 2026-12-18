"""Score P(miss) against REAL outcomes (needs passengers' "Did you make it?").

record = {"trip_id", "p_miss", "missed": bool, "evaluated_at", "minutes_before_departure"}
Use the prediction made at a fixed lead (e.g. the last tick >= 30 min before
leg-2 departure) so trips aren't counted many times.

  brier        mean (p - outcome)^2           (0 = perfect; 0.25 = coin flip at 50 %)
  brier_skill  1 - brier / brier(base rate)    (> 0 means better than always guessing the base rate)
  reliability  per probability bin: mean predicted vs observed miss rate
Until this has been run on real trips, label P(miss) in the UI as an
"estimated chance (experimental model)".
"""
from __future__ import annotations

import math


def score(records: list[dict], bins: int = 10) -> dict:
    rs = [r for r in records if r.get("p_miss") is not None and r.get("missed") is not None]
    n = len(rs)
    if not n:
        return {"n": 0}
    y = [1.0 if r["missed"] else 0.0 for r in rs]
    p = [min(max(float(r["p_miss"]), 0.0), 1.0) for r in rs]
    brier = sum((a - b) ** 2 for a, b in zip(p, y)) / n
    base = sum(y) / n
    brier_ref = sum((base - b) ** 2 for b in y) / n
    eps = 1e-6
    logloss = -sum(b * math.log(max(a, eps)) + (1 - b) * math.log(max(1 - a, eps)) for a, b in zip(p, y)) / n
    table = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        idx = [k for k, a in enumerate(p) if lo <= a < hi or (i == bins - 1 and a == 1.0)]
        if idx:
            table.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(idx),
                          "mean_predicted": round(sum(p[k] for k in idx) / len(idx), 3),
                          "observed_rate": round(sum(y[k] for k in idx) / len(idx), 3)})
    return {"n": n, "base_rate": round(base, 3), "brier": round(brier, 4),
            "brier_skill": round(1 - brier / brier_ref, 3) if brier_ref > 0 else None,
            "log_loss": round(logloss, 4), "reliability": table}
