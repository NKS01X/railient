"""End-to-end ML pipeline on SYNTHETIC data in the dataset's schema:
prepare -> train -> QuantilePredictor -> RiskEngine(hybrid). Proves the plumbing
and the safety refusals, NOT model quality. Skipped where xgboost/pandas aren't installed
(the Lambda and the core tests never need them)."""
import json
import shutil

import pytest

xgb = pytest.importorskip("xgboost")
pd = pytest.importorskip("pandas")

from backend.core.config import EngineConfig
from backend.core.models import StopReport, TrainHistory
from backend.core.observations import ingest_stop_report
from backend.core.risk_engine import RiskEngine
from backend.predictors.features import FEATURES, make_features
from backend.predictors.interface import PredictorUnavailable
from backend.predictors.quantile_predictor import QuantilePredictor
from backend.timetable.schedule import Stop, TrainSchedule
from ml.make_synthetic import generate
from ml.prepare import make_examples
from ml.train import train


@pytest.fixture(scope="session")
def artifacts(tmp_path_factory):
    d = tmp_path_factory.mktemp("ml")
    # ~18 months so that all 12 calendar months fall in the 70 % TRAINING partition
    raw = generate(n_trains=3, n_days=560, seed=3)
    ex, stats = make_examples(raw, k_targets=2)
    assert stats["dropped_inconsistent_delay"] == 0 and stats["examples"] > 1000
    ex.to_parquet(d / "ex.parquet", index=False)
    from ml import provenance as pv
    pv.write(d / "ex.parquet", pv.synthetic(n_trains=3, n_days=560, seed=3))
    meta = train(str(d / "ex.parquet"), str(d / "art"), rounds=40, early=10, max_depth=4)
    return d / "art", meta, ex


def test_older_config_is_refused():
    raw = generate(n_trains=1, n_days=3)
    raw["arrival_reported"] = None
    with pytest.raises(ValueError, match="OLDER"):
        make_examples(raw)


def test_training_writes_versioned_metadata(artifacts):
    art, meta, _ = artifacts
    assert meta["feature_schema_version"] == "fog-fq-1" and meta["features"] == FEATURES
    assert meta["model_version"].startswith("fq-") and meta["months_seen"]
    m = meta["metrics"]
    assert 0 <= m["raw_crossing_rate"] <= 1 and "persistence_mae" in m["baselines"] and "test_uncalibrated" in m


def test_predictor_loads_and_refuses_unsafe_inputs(artifacts, tmp_path):
    art, meta, ex = artifacts
    p = QuantilePredictor(str(art), allow_synthetic=True)
    month = meta["months_seen"][0]
    row = ex[ex["month"] == month].iloc[0][FEATURES].to_dict()
    out = p.predict(row)
    assert out.q10 <= out.q50 <= out.q90 and out.model_version == meta["model_version"]
    with pytest.raises(PredictorUnavailable) as e:
        p.predict({**row, "current_station": "PNBE"})
    assert e.value.reason == "UNSEEN_CATEGORY"
    for key in ("train_number", "current_station", "target_station", "category",
                "month", "hour", "weekday", "current_delay_min", "remaining_sched_min"):
        with pytest.raises(PredictorUnavailable, match="MISSING_INPUT"):
            p.predict({k: v for k, v in row.items() if k != key})
    with pytest.raises(PredictorUnavailable, match="MISSING_INPUT"):
        p.predict({**row, "current_delay_min": float("nan")})
    assert meta["months_seen"] == list(range(1, 13))          # enforced at training time
    fewer = tmp_path / "fewer"                                 # simulate a model lacking month 1
    shutil.copytree(art, fewer)
    md = json.loads((fewer / "metadata.json").read_text())
    md["months_seen"] = [m for m in md["months_seen"] if m != 1]
    (fewer / "metadata.json").write_text(json.dumps(md))
    # A missing month blocks live loading even if the evaluation flag was cleared.
    assert load_predictor(str(fewer), allow_synthetic=True)[1].startswith("EVALUATION_ONLY")
    offline = QuantilePredictor(str(fewer), allow_synthetic=True, allow_evaluation_only=True)
    with pytest.raises(PredictorUnavailable) as e:
        offline.predict({**row, "month": 1})
    assert e.value.reason == "OUT_OF_RANGE"
    bad = tmp_path / "bad"
    shutil.copytree(art, bad)
    md = json.loads((bad / "metadata.json").read_text())
    md["feature_schema_version"] = "fog-fq-0"
    (bad / "metadata.json").write_text(json.dumps(md))
    with pytest.raises(PredictorUnavailable) as e:
        QuantilePredictor(str(bad), allow_synthetic=True)
    assert e.value.reason == "SCHEMA_MISMATCH"


def test_engine_hybrid_with_real_model(artifacts):
    art, meta, ex = artifacts
    row = ex[ex["month"] == meta["months_seen"][0]].iloc[0]
    # Build a live situation matching a training-like row: report at current_station, target ahead.
    from backend.core.timeutil import IST
    from datetime import datetime
    tgt_sched = int(datetime(2025, int(row["month"]), 3, int(row["hour"]), 0, tzinfo=IST).timestamp())
    run_day = f"2025-{int(row['month']):02d}-02"        # the run's start date (identity of the run)
    cur_sched = int(tgt_sched - row["remaining_sched_min"] * 60)
    cur_act = int(cur_sched + row["current_delay_min"] * 60)
    sched = TrainSchedule(number=str(row["train_number"]), type_code=str(row["category"]), stops=[
        Stop(str(row["current_station"]), 1, 1, "00:01", "00:02"), Stop(str(row["target_station"]), 2, 1, "23:58", None)])
    h, out = ingest_stop_report(TrainHistory(train_no=str(row["train_number"]), station_code=str(row["target_station"])),
                                StopReport(station_code=str(row["current_station"]), sched_arr=cur_sched,
                                           actual_arr=cur_act, arrival_delay_min=float(row["current_delay_min"]),
                                           reported_at=cur_act + 60, service_date=run_day))
    assert out == "FOUND"
    from tests.helpers import trip
    tr = trip(trip_id="mlx", interchange=str(row["target_station"]), leg1_train=str(row["train_number"]),
              travel_date=run_day,
              leg1_sched_arr=tgt_sched, leg2_sched_dep=tgt_sched + 40 * 60, leg1_platform="1", leg2_platform="2")
    cfg = EngineConfig()
    cfg.prediction.mode = "hybrid"
    ev = RiskEngine(cfg, predictor=QuantilePredictor(str(art), allow_synthetic=True)).evaluate(tr, h, None, cur_act + 120,
                                                                          leg1_schedule=sched)
    assert ev.prediction["used"] == "ml", ev.prediction
    assert ev.prediction["model_version"] == meta["model_version"] and 0 <= ev.p_miss <= 1



# ------------------------------------------------------------------ v4.1 regression tests
from ml.train import check_months, split
from backend.predictors.quantile_predictor import load_predictor, validate_metadata


def test_training_refuses_partition_missing_months():
    raw = generate(n_trains=2, n_days=200, seed=5)        # ~6.5 months: can never cover 12 in training
    ex, _ = make_examples(raw, k_targets=1)
    with pytest.raises(ValueError, match="lacks calendar months"):
        check_months(split(ex.assign(run_date=pd.to_datetime(ex.run_date).dt.date.astype(str)))[0])
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ex.to_parquet(f"{d}/ex.parquet", index=False)
        from ml import provenance as pv
        with pytest.raises(ValueError, match="lacks calendar months"):
            train(f"{d}/ex.parquet", f"{d}/art", rounds=5, provenance=pv.synthetic())


def test_split_purges_overlapping_runs_on_both_boundaries():
    from ml.train import _ist_midnight
    days = [f"2026-01-{d:02d}" for d in range(1, 21)]          # 20 run dates
    rows = []
    for d in days:
        start = _ist_midnight(d) + 20 * 3600                    # each run starts 20:00 IST
        rows.append({"run_date": d, "run_end": start + 2 * 3600, "month": 1})      # short run
        rows.append({"run_date": d, "run_end": start + 30 * 3600, "month": 1})     # overnight: ends next day
    df = pd.DataFrame(rows)
    tr, va, te, cut = split(df)
    a, b = _ist_midnight(cut["train_end"]), _ist_midnight(cut["test_start"])
    assert (tr.run_end < a).all() and (va.run_end < b).all()
    assert cut["purged_train_rows"] >= 1 and cut["purged_val_rows"] >= 1   # the overnight runs at each edge
    assert len(te) == 2 * sum(1 for d in days if d >= cut["test_start"])  # test itself is never purged


def test_negative_conformal_score_never_narrows(artifacts):
    _, meta, _ = artifacts
    assert meta["conformal_widen_min"] >= 0.0
    assert meta["metrics"]["conformal_widen_min"] == max(0.0, meta["metrics"]["conformal_widen_raw"])


@pytest.mark.parametrize("edit,reason", [
    (lambda m: m.pop("evaluation_only"), "NO_MODEL"),
    (lambda m: m.update(model_sha256="0" * 64), "NO_MODEL"),
    (lambda m: m.update(target="total_delay"), "SCHEMA_MISMATCH"),
    (lambda m: m.pop("conformal_widen_min"), "NO_MODEL"),
    (lambda m: m.update(conformal_widen_min=-1.0), "NO_MODEL"),
    (lambda m: m.update(conformal_widen_min=float("nan")), "NO_MODEL"),
    (lambda m: m.update(ranges={"remaining_sched_min": [500.0, 10.0]}), "NO_MODEL"),
    (lambda m: m.update(ranges={"remaining_sched_min": [0.0, float("inf")]}), "NO_MODEL"),
    (lambda m: m["vocab"]["current_station"].append(m["vocab"]["current_station"][0]), "NO_MODEL"),
    (lambda m: m.update(months_seen=[0, 13]), "NO_MODEL"),
    (lambda m: m.update(xgboost_version="1.7.6"), "SCHEMA_MISMATCH"),
    (lambda m: m.update(features=list(reversed(m["features"]))), "SCHEMA_MISMATCH"),
])
def test_malformed_artifacts_fail_safely(artifacts, tmp_path, edit, reason):
    art, _, _ = artifacts
    bad = tmp_path / "bad"
    shutil.copytree(art, bad)
    md = json.loads((bad / "metadata.json").read_text())
    edit(md)
    (bad / "metadata.json").write_text(json.dumps(md))
    pred, why = load_predictor(str(bad), allow_synthetic=True)
    assert pred is None and why.startswith(reason)


@pytest.mark.parametrize("damage", ["missing", "empty", "corrupt"])
def test_missing_or_corrupt_model_file_falls_back(artifacts, tmp_path, damage):
    art, _, _ = artifacts
    bad = tmp_path / "bad"
    shutil.copytree(art, bad)
    f = bad / "delay_quantiles.json"
    if damage == "missing":
        f.unlink()
    elif damage == "empty":
        f.write_text("")
    else:
        f.write_text("{not a model")
    pred, why = load_predictor(str(bad), allow_synthetic=True)
    assert pred is None and why.startswith("NO_MODEL")
    # ...and the engine keeps working on the mathematical projection
    cfg = EngineConfig()
    cfg.prediction.mode = "hybrid"
    from tests.helpers import T0, hist, trip
    ev = RiskEngine(cfg, predictor=pred).evaluate(trip(), hist("11111", [(0, 10)]), None, T0)
    assert ev.prediction["used"] == "mathematical" and ev.prediction["fallback_reason"] == "NO_MODEL"
