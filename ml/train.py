"""Train XGBoost quantile regression (Q10/Q50/Q90 of ADDITIONAL arrival delay).

    python -m ml.train ml/work/examples.parquet --out ml/artifacts

* Chronological split by run date (70/15/15); a run never spans splits; training
  runs that FINISH after the validation start are purged (no look-ahead).
* Encoding = backend.predictors.features.encode_row (the inference encoder),
  vectorised here and parity-checked on sample rows.
* Reports raw quantile-crossing rate, then sorts; evaluates on the held-out test
  period against persistence and delay-slope baselines; writes everything into
  metadata.json (versions, vocab, ranges for out-of-range refusal, metrics).
These are starter hyper-parameters, not tuned values.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from backend.predictors.features import (ALPHAS, CAT, FEATURE_SCHEMA_VERSION, FEATURES, NUM, TARGET,
                                         encode_row, feature_types)


def encode_frame(df, vocab):
    import numpy as np
    import pandas as pd
    cols = []
    for c in CAT:
        codes = pd.Categorical(df[c].astype(str), categories=vocab[c]).codes.astype("float32")
        codes[codes < 0] = np.nan
        cols.append(codes)
    for c in NUM:
        cols.append(pd.to_numeric(df[c], errors="coerce").astype("float32").to_numpy())
    return np.column_stack(cols)


REQUIRED_MONTHS = set(range(1, 13))


def _ist_midnight(day: str) -> int:
    from datetime import datetime
    from backend.core.timeutil import IST
    return int(datetime.fromisoformat(f"{day}T00:00:00").replace(tzinfo=IST).timestamp())


def split(df):
    """Chronological 70/15/15 by run (origin) date, with run-overlap purging:
      * training runs still running at validation's first day (IST midnight) are dropped;
      * validation runs still running at test's first day are dropped.
    So no run - e.g. a long overnight train - contributes to two partitions' time
    windows, and the test period is independent of tuning/calibration."""
    days = sorted(df["run_date"].unique())
    if len(days) < 10:
        raise ValueError(f"need >= 10 distinct run dates, got {len(days)}")
    a, b = days[int(len(days) * 0.70)], days[int(len(days) * 0.85)]
    tr, va, te = df[df.run_date < a], df[(df.run_date >= a) & (df.run_date < b)], df[df.run_date >= b]
    a_s, b_s = _ist_midnight(str(a)), _ist_midnight(str(b))
    n_tr, n_va = len(tr), len(va)
    tr = tr[tr.run_end < a_s]           # purge training runs overlapping validation
    va = va[va.run_end < b_s]           # purge validation runs overlapping test
    return tr, va, te, {"train_end": str(a), "test_start": str(b),
                        "purged_train_rows": int(n_tr - len(tr)), "purged_val_rows": int(n_va - len(va))}


def check_months(tr) -> list:
    """All 12 calendar months must be in the TRAINING partition (not just the source
    data): a numeric month the model never saw is routed to another season's trees.
    With a 70/15/15 chronological split this needs roughly 17+ months of source runs."""
    months = sorted(int(x) for x in tr["month"].dropna().unique())
    missing = sorted(REQUIRED_MONTHS - set(months))
    if missing:
        raise ValueError(f"training partition lacks calendar months {missing} (has {months}); "
                         f"need all 12 - use more source data (about 17+ months for a 70/15/15 split)")
    return months


def pinball(y, q, alpha):
    import numpy as np
    d = y - q
    return float(np.mean(np.maximum(alpha * d, (alpha - 1) * d)))


def metrics(y, q):
    import numpy as np
    out = {"n": int(len(y)), "mae_median": float(np.mean(np.abs(y - q[:, 1]))),
           "coverage80": float(np.mean((y >= q[:, 0]) & (y <= q[:, 2]))),
           "mean_width": float(np.mean(q[:, 2] - q[:, 0]))}
    for i, a in enumerate(ALPHAS):
        out[f"pinball_{a}"] = pinball(y, q[:, i], a)
        out[f"frac_below_q{int(a * 100)}"] = float(np.mean(y <= q[:, i]))
    return out


def baselines(te):
    import numpy as np
    y = te["target"].to_numpy()
    slope = np.nan_to_num(te["delay_slope"].to_numpy(), nan=0.0).clip(-0.25, 0.75)
    slope_pred = slope * te["remaining_sched_min"].to_numpy()
    return {"persistence_mae": float(np.mean(np.abs(y))),
            "slope_mae": float(np.mean(np.abs(y - slope_pred)))}


def train(path: str, out_dir: str, rounds: int = 600, early: int = 30, max_depth: int = 6, seed: int = 42):
    import numpy as np
    import pandas as pd
    import xgboost as xgb
    df = pd.read_parquet(path)
    df["run_date"] = pd.to_datetime(df["run_date"]).dt.date.astype(str)
    tr, va, te, cut = split(df)
    months = check_months(tr)
    vocab = {c: sorted(tr[c].dropna().astype(str).unique().tolist()) for c in CAT}
    Xtr, Xva, Xte = encode_frame(tr, vocab), encode_frame(va, vocab), encode_frame(te, vocab)
    for k in range(min(50, len(te))):                            # train/serve encoder parity
        a, b = encode_row(te.iloc[k][FEATURES].to_dict(), vocab), Xte[k]
        assert all((math.isnan(x) and math.isnan(y)) or abs(x - y) < 1e-4 for x, y in zip(a, b)), k
    kw = dict(feature_names=FEATURES, feature_types=feature_types(), enable_categorical=True)
    dtr = xgb.QuantileDMatrix(Xtr, tr["target"].to_numpy(), **kw)
    dva = xgb.QuantileDMatrix(Xva, va["target"].to_numpy(), ref=dtr, **kw)
    params = {"objective": "reg:quantileerror", "quantile_alpha": np.array(ALPHAS), "tree_method": "hist",
              "max_depth": max_depth, "learning_rate": 0.05, "subsample": 0.8, "colsample_bytree": 0.8,
              "seed": seed, "max_cat_to_onehot": 1}
    booster = xgb.train(params, dtr, num_boost_round=rounds, evals=[(dva, "validation")],
                        early_stopping_rounds=early, verbose_eval=False)
    booster = booster[: booster.best_iteration + 1]
    raw = booster.predict(xgb.DMatrix(Xte, **kw))
    crossing = float(np.mean(np.any(np.diff(raw, axis=1) < 0, axis=1)))
    q_uncal = np.sort(raw, axis=1)
    # Conformalised quantile regression (CQR): on the VALIDATION period, measure how
    # far truths fall outside [Q10, Q90]; widen both ends by the conformal quantile of
    # that score so the 80 % band covers ~80 % (under exchangeability - a seasonal
    # shift can still break it, which the test metrics will show).
    qv = np.sort(booster.predict(xgb.DMatrix(Xva, **kw)), axis=1)
    yv = va["target"].to_numpy()
    scores = np.maximum(qv[:, 0] - yv, yv - qv[:, 2])
    level = min(1.0, 0.8 * (1 + 1 / max(1, len(scores))))
    widen_raw = float(np.quantile(scores, level)) if len(scores) else 0.0
    widen = max(0.0, widen_raw)         # calibration may only WIDEN the band, never narrow it
    q = q_uncal.copy()
    q[:, 0] -= widen
    q[:, 2] += widen
    y = te["target"].to_numpy()
    m = {"test": metrics(y, q), "test_uncalibrated": metrics(y, q_uncal), "conformal_widen_min": widen,
         "conformal_widen_raw": widen_raw,
         "raw_crossing_rate": crossing, "baselines": baselines(te)}
    h = te["remaining_sched_min"].to_numpy()
    m["test_by_horizon"] = {name: metrics(y[sel], q[sel]) for name, sel in
                            (("0-60", h < 60), ("60-180", (h >= 60) & (h < 180)), ("180+", h >= 180)) if sel.sum()}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(out / "delay_quantiles.json"))
    digest = hashlib.sha256((out / "delay_quantiles.json").read_bytes()).hexdigest()[:12]
    meta = {"model_version": f"fq-{datetime.now(timezone.utc):%Y%m%d}-{digest}",
            "feature_schema_version": FEATURE_SCHEMA_VERSION, "features": FEATURES, "alphas": list(ALPHAS),
            "target": TARGET, "vocab": vocab, "xgboost_version": xgb.__version__, "params": {
                k: (v.tolist() if hasattr(v, "tolist") else v) for k, v in params.items()},
            "best_iteration": int(booster.num_boosted_rounds()), "split": cut,
            "rows": {"train": len(tr), "val": len(va), "test": len(te)},
            # inputs outside what the model saw are refused at inference (mathematical fallback)
            "ranges": {"remaining_sched_min": [float(tr.remaining_sched_min.min()), float(tr.remaining_sched_min.max())],
                       "current_delay_min": [float(tr.current_delay_min.min()), float(tr.current_delay_min.max())]},
            # month is numeric: an UNSEEN month (e.g. January when training ended in December)
            # gets silently routed to another season's branch. Refuse those at inference.
            "months_seen": months,
            "conformal_widen_min": widen,     # applied by QuantilePredictor to Q10/Q90
            "metrics": m, "trained_on": str(path)}
    (out / "metadata.json").write_text(json.dumps(meta, indent=1))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("examples")
    ap.add_argument("--out", default="ml/artifacts")
    ap.add_argument("--rounds", type=int, default=600)
    a = ap.parse_args(argv)
    meta = train(a.examples, a.out, a.rounds)
    print(json.dumps({k: meta[k] for k in ("model_version", "rows", "metrics")}, indent=1))


if __name__ == "__main__":
    main()
