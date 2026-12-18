"""Held-out comparison: ML quantiles vs persistence vs delay-slope vs OUR CURRENT
MATHEMATICAL ENGINE, on the test period of the same split.

    python -m ml.evaluate ml/work/examples.parquet --artifacts ml/artifacts

The mathematical engine is given exactly the information the ML row has (the
current and previous genuine reports at their actual times) and forecasts the
target's delay at the moment of the current report. Live, it also sees board
pings, so this is a like-for-like comparison of the two predictors, not of the
full live system.

Recommendation printed at the end: switch PREDICTION_MODE to 'hybrid' only if ML
has lower pinball loss than the mathematical engine AND 80 % coverage within
0.75-0.85, ideally also on a winter (fog) slice. Otherwise stay in 'shadow'.
"""
from __future__ import annotations

import argparse
import json
import math

from backend.core.config import EngineConfig
from backend.core.models import DelayPoint, TrainHistory, TrainObservation
from backend.core.propagation import project_leg1
from backend.predictors.features import ALPHAS


def math_quantiles(row, cfg):
    """Engine forecast of the TARGET's total delay -> additional delay quantiles."""
    now = int(row["anchor_time"])
    sched_t = int(now + row["remaining_sched_min"] * 60 - row["current_delay_min"] * 60)
    h = TrainHistory(train_no=str(row["train_number"]), station_code=str(row["target_station"]))
    pts = []
    if isinstance(row["previous_delay_min"], float) and math.isfinite(row["previous_delay_min"]) and \
            isinstance(row["delay_slope"], float) and math.isfinite(row["delay_slope"]) and row["delay_slope"] != 0:
        dt = (row["current_delay_min"] - row["previous_delay_min"]) / row["delay_slope"] * 60
        pts.append(DelayPoint(int(now - dt), float(row["previous_delay_min"])))
    pts.append(DelayPoint(now, float(row["current_delay_min"])))
    h.points = pts
    h.latest = TrainObservation(train_no=h.train_no, station_code=h.station_code, observed_at=now, received_at=now)
    p = project_leg1(h, h.train_no, sched_t, now, None, cfg)
    return [p.q(a) - row["current_delay_min"] for a in ALPHAS]


def evaluate(examples: str, artifacts: str, limit: int = 20000, out: str = None):
    import numpy as np
    import pandas as pd
    from backend.predictors.interface import PredictorUnavailable
    from backend.predictors.quantile_predictor import QuantilePredictor
    from ml.train import baselines, metrics
    from ml import provenance as pv
    pred = QuantilePredictor(artifacts, allow_synthetic=True, allow_evaluation_only=True)
    meta = pred.meta
    df = pd.read_parquet(examples)
    df["run_date"] = pd.to_datetime(df["run_date"]).dt.date.astype(str)
    te = df[df.run_date >= meta["split"]["test_start"]].head(limit).copy()
    cfg = EngineConfig()
    ml_q, m_q, ys, refused, used = [], [], [], {}, []
    for _, r in te.iterrows():
        row = r.to_dict()
        row["anchor_time"] = 1_800_000_000          # any fixed epoch: only differences matter
        try:
            o = pred.predict(row)
        except PredictorUnavailable as e:
            refused[e.reason] = refused.get(e.reason, 0) + 1
            continue
        used.append(r)
        ml_q.append([o.q10, o.q50, o.q90])
        m_q.append(math_quantiles(row, cfg))
        ys.append(row["target"])
    if not ys:
        rep = {"n": 0, "refused_by_model": refused, "n_test_rows": int(len(te)),
               "recommendation": ("NO VALID EVALUATION: the model refused every test row ("
                                  + ", ".join(f"{k}: {v}" for k, v in refused.items()) + "). With "
                                  "OUT_OF_RANGE month, the test period's months were never in training: "
                                  "more historical data is needed (all 12 months in the training partition).")}
        rep.update(model_version=meta.get("model_version"), split=meta.get("split"),
                   data_provenance_kind=(meta.get("data_provenance") or {}).get("kind"),
                   evaluation_only=bool(meta.get("evaluation_only")), months_seen=meta.get("months_seen"))
        path = out or f"{artifacts}/evaluation_report.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1, default=str)
        rep["report_path"] = path
        return rep
    y, ml_q, m_q = np.array(ys), np.array(ml_q), np.sort(np.array(m_q), axis=1)
    rep = {"ml": metrics(y, ml_q), "mathematical": metrics(y, m_q),
           "baselines": baselines(pd.DataFrame(used)) if used else {},
           "refused_by_model": refused, "n": int(len(y))}
    better = rep["ml"]["pinball_0.5"] < rep["mathematical"]["pinball_0.5"] and \
        sum(rep["ml"][f"pinball_{a}"] for a in ALPHAS) < sum(rep["mathematical"][f"pinball_{a}"] for a in ALPHAS)
    calibrated = 0.75 <= rep["ml"]["coverage80"] <= 0.85
    rep["recommendation"] = ("hybrid: ML beats the mathematical engine on held-out data and is calibrated"
                             if better and calibrated else
                             "stay in shadow: " + ("not better than the mathematical engine" if not better
                                                   else "80% coverage outside 0.75-0.85"))
    prov = meta.get("data_provenance") or {}
    ex_sha = pv.sha256_file(examples)
    rep.update(model_version=meta.get("model_version"), split=meta.get("split"),
               data_provenance_kind=prov.get("kind"), data_source=prov.get("source"),
               evaluation_only=bool(meta.get("evaluation_only")), months_missing=meta.get("months_missing"),
               examples_sha256=ex_sha, examples_match_training=(ex_sha == meta.get("examples_sha256")),
               test_period=[min(r["run_date"] for r in used), max(r["run_date"] for r in used)])
    if prov.get("kind") != "real":
        rep["recommendation"] = pv.NOT_EVIDENCE.format(kind=prov.get("kind")) + " Do not switch modes on this."
    elif meta.get("evaluation_only"):
        rep["recommendation"] = (f"evaluation only (real data, months {meta.get('months_seen')}): "
                                 f"not deployable. Was: {rep['recommendation']}")
    if not rep["examples_match_training"]:
        rep["recommendation"] = "Evaluation data differs from the training split. Do not switch modes."
        rep["warning"] = ("examples file differs from the one the model was trained on: test rows may overlap "
                          "training rows, so these metrics may be optimistic")
    path = out or f"{artifacts}/evaluation_report.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=1, default=str)
    rep["report_path"] = path
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("examples")
    ap.add_argument("--artifacts", default="ml/artifacts")
    ap.add_argument("--out", help="report path (default <artifacts>/evaluation_report.json)")
    a = ap.parse_args(argv)
    print(json.dumps(evaluate(a.examples, a.artifacts, out=a.out), indent=1, default=str))


if __name__ == "__main__":
    main()
