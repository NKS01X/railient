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

Provenance: the examples file's sidecar (<examples>.provenance.json, written by
ml/prepare.py) is copied into metadata["data_provenance"]. Without it, training
refuses. The live loader refuses non-"real" models (see ml/provenance.py).

--evaluation-only: train/evaluate even though the training partition lacks some
calendar months (e.g. the NTES config, which covers only a few months so far).
The artifact is marked evaluation_only and can NEVER be loaded for production;
its metrics are real-data evidence only for the months it covers.
"""
from __future__ import annotations

import argparse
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


def split(df, train_end: str | None = None, test_start: str | None = None):
    """Chronological split by run (origin) date (default 70/15/15), with run-overlap purging:
      * training runs still running at validation's first day (IST midnight) are dropped;
      * validation runs still running at test's first day are dropped.
    So no run - e.g. a long overnight train - contributes to two partitions' time
    windows, and the test period is independent of tuning/calibration."""
    days = sorted(df["run_date"].unique())
    if len(days) < 10:
        raise ValueError(f"need >= 10 distinct run dates, got {len(days)}")
    a = train_end or days[int(len(days) * 0.70)]
    b = test_start or days[int(len(days) * 0.85)]
    if not (a < b):
        raise ValueError(f"train_end ({a}) must be before test_start ({b})")
    tr, va, te = df[df.run_date < a], df[(df.run_date >= a) & (df.run_date < b)], df[df.run_date >= b]
    a_s, b_s = _ist_midnight(str(a)), _ist_midnight(str(b))
    n_tr, n_va = len(tr), len(va)
    tr = tr[tr.run_end < a_s]           # purge training runs overlapping validation
    va = va[va.run_end < b_s]           # purge validation runs overlapping test
    return tr, va, te, {"train_end": str(a), "test_start": str(b),
                        "purged_train_rows": int(n_tr - len(tr)), "purged_val_rows": int(n_va - len(va))}


def check_months(tr, evaluation_only: bool = False) -> list:
    """All 12 calendar months must be in the TRAINING partition (not just the source
    data): a numeric month the model never saw is routed to another season's trees.
    With a 70/15/15 chronological split this needs roughly 17+ months of source runs."""
    months = sorted(int(x) for x in tr["month"].dropna().unique())
    missing = sorted(REQUIRED_MONTHS - set(months))
    if missing and not evaluation_only:
        raise ValueError(f"training partition lacks calendar months {missing} (has {months}); "
                         f"need all 12 - use more source data (about 17+ months for a 70/15/15 split)")
    return months


def check_split(path: str, train_end: str | None = None, test_start: str | None = None) -> dict:
    """No training: what the chronological split and the 12-month rule look like."""
    import pandas as pd
    df = pd.read_parquet(path)
    df["run_date"] = pd.to_datetime(df["run_date"]).dt.date.astype(str)
    days = sorted(df.run_date.unique())
    tr, va, te, cut = split(df, train_end=train_end, test_start=test_start)
    months = sorted(int(x) for x in tr["month"].dropna().unique())
    missing = sorted(REQUIRED_MONTHS - set(months))
    return {"examples": int(len(df)), "distinct_run_dates": len(days),
            "run_date_range": [days[0], days[-1]] if days else None, **cut,
            "rows": {"train": int(len(tr)), "val": int(len(va)), "test": int(len(te))},
            "train_runs": int(tr.groupby(["train_number", "run_date"]).ngroups) if len(tr) else 0,
            "test_runs": int(te.groupby(["train_number", "run_date"]).ngroups) if len(te) else 0,
            "target_months_in_training": months, "months_missing_from_training": missing,
            # the predictor REFUSES months it never saw, so only these test rows can be scored
            "test_rows_with_month_seen_in_training": int(te["month"].isin(months).sum()),
            "test_months": sorted(int(x) for x in te["month"].dropna().unique()),
            "deployable_model_possible": not missing,
            "next": ("train normally" if not missing else
                     "only `--evaluation-only` is possible: the artifact can never serve live predictions")}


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


def train(path: str, out_dir: str, rounds: int = 600, early: int = 30, max_depth: int = 6, seed: int = 42,
          provenance: dict = None, evaluation_only: bool = False,
          train_end: str | None = None, test_start: str | None = None,
          learning_rate: float = 0.05, max_cat_threshold: int | None = None):
    import numpy as np
    import pandas as pd
    import xgboost as xgb
    from ml import provenance as pv
    prov = provenance if provenance is not None else pv.read(path)
    if prov is None:
        raise ValueError(f"no provenance for {path} (expected {pv.sidecar(path)}): run ml/prepare.py, which "
                         f"writes it, or pass provenance= explicitly. Data of unknown origin is not trained on.")
    examples_sha256 = pv.sha256_file(path)
    if prov.get("sha256", examples_sha256) != examples_sha256:
        raise ValueError("examples differ from their provenance sidecar")
    df = pd.read_parquet(path)
    df["run_date"] = pd.to_datetime(df["run_date"]).dt.date.astype(str)
    tr, va, te, cut = split(df, train_end=train_end, test_start=test_start)
    if tr.empty or va.empty or te.empty:
        raise ValueError("split must leave nonempty training, validation and test partitions")
    months = check_months(tr, evaluation_only)
    vocab = {c: sorted(tr[c].dropna().astype(str).unique().tolist()) for c in CAT}
    Xtr, Xva, Xte = encode_frame(tr, vocab), encode_frame(va, vocab), encode_frame(te, vocab)
    for k in range(min(50, len(te))):                            # train/serve encoder parity
        a, b = encode_row(te.iloc[k][FEATURES].to_dict(), vocab), Xte[k]
        assert all((math.isnan(x) and math.isnan(y)) or abs(x - y) < 1e-4 for x, y in zip(a, b)), k
    kw = dict(feature_names=FEATURES, feature_types=feature_types(), enable_categorical=True)
    dtr = xgb.QuantileDMatrix(Xtr, tr["target"].to_numpy(), **kw)
    dva = xgb.QuantileDMatrix(Xva, va["target"].to_numpy(), ref=dtr, **kw)
    params = {"objective": "reg:quantileerror", "quantile_alpha": np.array(ALPHAS), "tree_method": "hist",
              "max_depth": max_depth, "learning_rate": learning_rate, "subsample": 0.8, "colsample_bytree": 0.8,
              "seed": seed, "max_cat_to_onehot": 1}
    if max_cat_threshold is not None:
        params["max_cat_threshold"] = max_cat_threshold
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
    seen = te["month"].isin(months).to_numpy()
    m = {"test": metrics(y, q), "test_uncalibrated": metrics(y, q_uncal), "conformal_widen_min": widen,
         "test_note": ("'test' scores ALL test rows with the raw booster, including target months the served "
                       "predictor would REFUSE; 'test_months_seen' scores only rows satisfying the month check"),
         "test_months_seen": metrics(y[seen], q[seen]) if seen.any() else {"n": 0},
         "conformal_widen_raw": widen_raw,
         "raw_crossing_rate": crossing, "baselines": baselines(te)}
    h = te["remaining_sched_min"].to_numpy()
    m["test_by_horizon"] = {name: metrics(y[sel], q[sel]) for name, sel in
                            (("0-60", h < 60), ("60-180", (h >= 60) & (h < 180)), ("180+", h >= 180)) if sel.sum()}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(out / "delay_quantiles.json"))
    digest = pv.sha256_file(out / "delay_quantiles.json")
    meta = {"model_version": f"fq-{datetime.now(timezone.utc):%Y%m%d}-{digest[:12]}", "model_sha256": digest,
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
            "metrics": m, "trained_on": str(path),
            "examples_sha256": examples_sha256,
            "data_provenance": prov,
            "evaluation_only": bool(evaluation_only),
            "months_missing": sorted(REQUIRED_MONTHS - set(months)),
            "training_period": {"first_run_date": str(tr.run_date.min()), "last_run_date": str(tr.run_date.max()),
                                "test_period": [str(te.run_date.min()), str(te.run_date.max())]},
            "feature_definitions": "backend/predictors/features.py make_features (schema "
                                   f"{FEATURE_SCHEMA_VERSION}); target = {TARGET}"}
    if prov.get("kind") != "real":
        meta["warning"] = pv.NOT_EVIDENCE.format(kind=prov.get("kind"))
    (out / "metadata.json").write_text(json.dumps(meta, indent=1))
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("examples")
    ap.add_argument("--out", default="ml/artifacts")
    ap.add_argument("--rounds", type=int, default=600)
    ap.add_argument("--max-depth", type=int, default=6)
    ap.add_argument("--lr", type=float, default=0.05)
    ap.add_argument("--max-cat-threshold", type=int, default=None)
    ap.add_argument("--evaluation-only", action="store_true",
                    help="allow missing calendar months; artifact can never be used in production")
    ap.add_argument("--train-end", help="override chronological train/val boundary YYYY-MM-DD")
    ap.add_argument("--test-start", help="override chronological val/test boundary YYYY-MM-DD")
    ap.add_argument("--check", action="store_true", help="report the split and month coverage; do not train")
    a = ap.parse_args(argv)
    if a.check:
        print(json.dumps(check_split(a.examples, train_end=a.train_end, test_start=a.test_start), indent=1))
        return
    meta = train(a.examples, a.out, a.rounds, max_depth=a.max_depth, evaluation_only=a.evaluation_only,
                 train_end=a.train_end, test_start=a.test_start, learning_rate=a.lr,
                 max_cat_threshold=a.max_cat_threshold)
    print(json.dumps({k: meta.get(k) for k in ("model_version", "rows", "evaluation_only", "months_missing",
                                                "warning", "metrics")}, indent=1))


if __name__ == "__main__":
    main()
