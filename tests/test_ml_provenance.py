"""ML provenance, evaluation-only artifacts, production refusal, data
normalisation, reproducible download manifest, one-time model loading.
All data here is SYNTHETIC: these tests prove the safety plumbing, not model quality."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

xgb = pytest.importorskip("xgboost")
pd = pytest.importorskip("pandas")

from backend.predictors import runtime
from backend.predictors.interface import PredictorUnavailable
from backend.predictors.quantile_predictor import QuantilePredictor, load_predictor
from ml import provenance as pv
from ml.evaluate import evaluate
from ml.fetch_dataset import fetch
from ml.make_synthetic import generate
from ml.prepare import input_provenance, make_examples
from ml.train import train
from tests.test_ml_pipeline import artifacts  # noqa: F401  (module fixture: trains once on synthetic data)



# ------------------------------------------------------------- production refusal
def test_synthetic_model_is_refused_for_live_use(artifacts):
    art, meta, _ = artifacts
    assert meta["data_provenance"]["kind"] == "synthetic" and "NOT REAL-WORLD EVIDENCE" in meta["warning"]
    pred, why = load_predictor(str(art))
    assert pred is None and why.startswith("SYNTHETIC_MODEL")
    assert load_predictor(str(art), allow_synthetic=True)[0] is not None      # tests / evaluation only


def test_training_refuses_data_of_unknown_origin(tmp_path):
    ex, _ = make_examples(generate(n_trains=1, n_days=5), k_targets=1)
    ex.to_parquet(tmp_path / "ex.parquet", index=False)
    with pytest.raises(ValueError, match="no provenance"):
        train(str(tmp_path / "ex.parquet"), str(tmp_path / "art"), rounds=3)


def test_evaluation_only_artifact_can_never_be_served(tmp_path):
    raw = generate(n_trains=2, n_days=200, seed=5)         # ~6.5 months, like the NTES config today
    ex, _ = make_examples(raw, k_targets=1)
    ex.to_parquet(tmp_path / "ex.parquet", index=False)
    meta = train(str(tmp_path / "ex.parquet"), str(tmp_path / "art"), rounds=10, early=5, max_depth=3,
                 provenance=pv.synthetic(), evaluation_only=True)
    assert meta["evaluation_only"] and meta["months_missing"]
    assert set(meta["months_seen"]).isdisjoint(meta["months_missing"])
    # pretend it was real data: evaluation_only must STILL block serving
    m = json.loads((tmp_path / "art" / "metadata.json").read_text())
    m["data_provenance"] = {"kind": "real"}
    (tmp_path / "art" / "metadata.json").write_text(json.dumps(m))
    pred, why = load_predictor(str(tmp_path / "art"))
    assert pred is None and why.startswith("EVALUATION_ONLY")
    p = QuantilePredictor(str(tmp_path / "art"), allow_evaluation_only=True)
    month = meta["months_missing"][0]
    with pytest.raises(PredictorUnavailable, match="month"):
        p.predict({**ex.iloc[0].to_dict(), "month": month})


@pytest.mark.parametrize("edit, reason", [
    (lambda m: m.pop("data_provenance"), "NO_MODEL"),
    (lambda m: m.__setitem__("data_provenance", {"kind": "made-up"}), "NO_MODEL"),
    (lambda m: m.__setitem__("split", {"train_end": "2026-05-01", "test_start": "2026-04-01"}), "NO_MODEL"),
    (lambda m: m.__setitem__("rows", {"train": 0, "val": 1, "test": 1}), "NO_MODEL"),
])
def test_training_and_provenance_metadata_validated(artifacts, tmp_path, edit, reason):
    art, _, _ = artifacts
    bad = tmp_path / "bad"
    shutil.copytree(art, bad)
    m = json.loads((bad / "metadata.json").read_text())
    edit(m)
    (bad / "metadata.json").write_text(json.dumps(m))
    pred, why = load_predictor(str(bad), allow_synthetic=True)
    assert pred is None and why.startswith(reason)


# ------------------------------------------------------------- evaluation report
def test_evaluation_report_is_saved_and_says_not_evidence(artifacts, tmp_path):
    art, meta, ex = artifacts
    src = meta["trained_on"]
    rep = evaluate(src, str(art), limit=300, out=str(tmp_path / "report.json"))
    saved = json.loads((tmp_path / "report.json").read_text())
    assert saved["data_provenance_kind"] == "synthetic" and saved["examples_match_training"] is True
    assert saved["recommendation"].startswith("NOT REAL-WORLD EVIDENCE")
    assert {"ml", "mathematical", "baselines", "split", "model_version"} <= set(saved)
    for k in ("pinball_0.1", "pinball_0.5", "pinball_0.9", "coverage80"):
        assert k in saved["ml"] and k in saved["mathematical"]


# ------------------------------------------------------------- one-time loading
def test_model_loaded_once_per_process(artifacts, monkeypatch):
    art, _, _ = artifacts
    from unittest.mock import Mock
    loader = Mock(wraps=load_predictor)
    monkeypatch.setattr("backend.predictors.quantile_predictor.load_predictor", loader)
    monkeypatch.setattr(runtime, "_CACHE", {})
    for _ in range(5):
        pred, status = runtime.get_predictor(str(art))
    assert loader.call_count == 1 and pred is None and status.startswith("SYNTHETIC_MODEL")
    eng, status = runtime.engine_from_env(environ={"FOG_MODEL_DIR": str(art), "FOG_PREDICTION_MODE": "hybrid"})
    assert eng.predictor is None and loader.call_count == 1      # still cached
    eng, status = runtime.engine_from_env(environ={})
    assert eng.predictor is None and status.startswith("mathematical")


# ------------------------------------------------------------- normalisation / dedupe
def _raw():
    raw = generate(n_trains=2, n_days=3, seed=9)
    return raw


def test_identities_normalised_and_duplicates_handled():
    raw = _raw()
    raw["station_code"] = raw["station_code"].str.lower() + " "
    first = raw.iloc[[0]].copy()
    raw = pd.concat([raw, first], ignore_index=True)                       # exact duplicate
    run = raw.iloc[5]
    conflict = raw.iloc[[5]].copy()
    conflict["arrival_delay_min"] = conflict["arrival_delay_min"] + 30     # conflicting duplicate
    raw = pd.concat([raw, conflict], ignore_index=True)
    junk = raw.iloc[[1]].copy()
    junk["train_number"] = "YOUR_TRAIN"
    raw = pd.concat([raw, junk], ignore_index=True)
    ex, st = make_examples(raw, k_targets=1)
    assert st["dropped_exact_duplicates"] == 1 and st["dropped_runs_conflicting_duplicates"] == 1
    assert st["dropped_bad_identity"] == 1
    assert ex["current_station"].str.fullmatch(r"[A-Z]+").all()
    assert not ((ex.train_number == str(run.train_number)) & (ex.run_date == str(run.start_date))).any()


def test_short_train_numbers_are_zero_padded_and_percentiles_reported():
    raw = _raw()
    raw["train_number"] = raw["train_number"].astype(str).str.lstrip("0").where(lambda s: s != "", "0")
    raw.loc[raw.index[:3], "train_number"] = "4321"
    ex, st = make_examples(raw, k_targets=1)
    assert (ex.train_number.str.len() == 5).all()
    assert "0.999" in st["delay_percentiles_min"] and "delay_max_min" in st


def test_historical_training_filter_is_configurable():
    raw = _raw()
    i = raw.index[raw["arrival_reported"].eq(True)][3]
    raw.loc[i, "arrival_delay_min"] = 728
    raw.loc[i, "actual_arrival"] = raw.loc[i, "scheduled_arrival"] + pd.Timedelta(minutes=728)
    ex, st = make_examples(raw, k_targets=1)
    assert st["training_delay_filter_min"] == [-120.0, 720.0] and st["dropped_above_max"] == 1
    ex2, st2 = make_examples(raw, k_targets=1, max_delay_min=800)
    assert st2["dropped_above_max"] == 0


# ------------------------------------------------------------- provenance of prepared data
def test_input_provenance_real_only_with_matching_manifest(tmp_path):
    f = tmp_path / "part-0.parquet"
    generate(n_trains=1, n_days=2).to_parquet(f, index=False)
    man = {"kind": "real", "source": {"repo": "pjay-in/indian-railways-delays", "revision": "abc123"},
           "license": "cc-by-4.0", "attribution": "x", "files": pv.file_manifest([f])}
    (tmp_path / "provenance.json").write_text(json.dumps(man))
    assert input_provenance([f], tmp_path / "provenance.json")["kind"] == "real"
    f.write_bytes(f.read_bytes() + b"tampered")
    assert input_provenance([f], tmp_path / "provenance.json")["kind"] == "unverified"
    g = tmp_path / "local.parquet"
    generate(n_trains=1, n_days=2).to_parquet(g, index=False)
    assert input_provenance([g])["kind"] == "unverified"            # no manifest, no sidecar
    pv.write(g, pv.synthetic())
    assert input_provenance([g])["kind"] == "synthetic"


# ------------------------------------------------------------- reproducible download (fake hub)
class FakeApi:
    card = {"license": "cc-by-4.0", "configs": [
        {"config_name": "2026-10-10_", "data_files": [{"split": "train", "path": "data/2026-*/*.parquet"}]},
        {"config_name": "2025-02-08_2026-02-07", "data_files": [{"split": "train", "path": "kaggle/*.parquet"}]}]}

    def __init__(self):
        self.revisions = []

    def dataset_info(self, repo, revision="main"):
        return SimpleNamespace(sha="0123abcd" * 5, card_data=self.card)

    def list_repo_files(self, repo, repo_type, revision):
        self.revisions.append(revision)
        return ["README.md", "data/2026-10-10/a.parquet", "data/2026-10-11/b.parquet", "kaggle/x.parquet"]


def test_fetch_pins_revision_and_records_licence(tmp_path):
    calls = []

    def download(repo_id, filename, repo_type, revision, local_dir):
        calls.append(revision)
        p = tmp_path / "dl" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        generate(n_trains=1, n_days=1).to_parquet(p, index=False)       # genuine Parquet bytes
        return str(p)
    api = FakeApi()
    prov = fetch(api, download, "2026-10-10_", str(tmp_path / "dl"))
    assert prov["kind"] == "real" and prov["license"] == "cc-by-4.0"
    assert prov["source"]["revision"] == "0123abcd" * 5 and set(calls) == {"0123abcd" * 5}
    assert prov["parquet_magic_verified"] and prov["files_in_config"] == 2
    assert api.revisions == ["0123abcd" * 5]
    assert [Path(f["path"]).relative_to(tmp_path / "dl").as_posix() for f in prov["files"]] == [
        "data/2026-10-10/a.parquet",
        "data/2026-10-11/b.parquet",
    ]
    assert all(len(f["sha256"]) == 64 for f in prov["files"])
    assert json.loads((tmp_path / "dl" / "provenance.json").read_text())["source"]["config"] == "2026-10-10_"
    with pytest.raises(ValueError, match="not on the dataset card"):
        fetch(api, download, "made-up", str(tmp_path / "x"))




def test_hf_globstar_matches_zero_or_more_folders():
    from ml.fetch_dataset import matches
    p = "data/**/*.parquet"
    assert matches("data/2026-10-11.parquet", p)               # zero folders (plain fnmatch missed this)
    assert matches("data/2026/10/2026-10-11.parquet", p)
    assert not matches("2025-02-08_2026-02-07/x.parquet", p)
    assert not matches("data/readme.md", p)


def test_parquet_magic_check(tmp_path):
    from ml.fetch_dataset import is_parquet
    good = tmp_path / "g.parquet"
    generate(n_trains=1, n_days=1).to_parquet(good, index=False)
    bad = tmp_path / "b.parquet"
    bad.write_text("<html>rate limited</html>")
    lfs = tmp_path / "l.parquet"
    lfs.write_text("version https://git-lfs.github.com/spec/v1\noid sha256:abc\nsize 123\n")
    assert is_parquet(good) and not is_parquet(bad) and not is_parquet(lfs)


def test_fetch_refuses_non_parquet_downloads(tmp_path):
    def download(repo_id, filename, repo_type, revision, local_dir):
        p = tmp_path / "dl" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("<html>error</html>")
        return str(p)
    with pytest.raises(RuntimeError, match="not genuine Parquet"):
        fetch(FakeApi(), download, "2026-10-10_", str(tmp_path / "dl"))


def test_list_reports_files_per_config():
    from ml.fetch_dataset import describe

    class Api(FakeApi):
        def list_repo_tree(self, repo, recursive, revision, repo_type):
            return [SimpleNamespace(path=p, size=2_000_000) for p in self.list_repo_files(repo, repo_type, revision)]
    d = describe(Api(), list_files=True)
    assert d["files"]["2026-10-10_"]["count"] == 2 and d["files"]["2026-10-10_"]["total_mb"] == 4.0
    assert d["files"]["2025-02-08_2026-02-07"]["count"] == 1 and d["license"] == "cc-by-4.0"


def test_inspect_dataset_summary():
    from ml.inspect_dataset import summarise
    raw = generate(n_trains=2, n_days=40, seed=2)
    s = summarise(raw, {"kind": "real", "files": [1, 2]})
    assert s["rows"] == len(raw) and s["runs_total"] == s["runs_completed"] == 80
    assert s["completed_runs_with_2plus_reported_arrivals"] <= s["runs_completed"]
    assert s["calendar_months_present"] and s["provenance"]["files_downloaded"] == 2
    assert "arrival_reported_share" in s and "rows_above_720" in s["reported_arrival_delay_min"]


def test_check_split_reports_without_training(tmp_path):
    from ml.train import check_split
    ex, _ = make_examples(generate(n_trains=2, n_days=75, seed=4), k_targets=1)   # ~2.5 months, like NTES today
    ex.to_parquet(tmp_path / "ex.parquet", index=False)
    r = check_split(str(tmp_path / "ex.parquet"))
    assert r["deployable_model_possible"] is False and len(r["months_missing_from_training"]) >= 9
    assert r["rows"]["train"] > 0 and "evaluation-only" in r["next"]
    assert not (tmp_path / "art").exists()


def test_evaluation_with_no_usable_test_rows_is_reported_not_crashed(tmp_path):
    """Like the NTES config today: training months Oct-Nov, test month Dec -> the
    served predictor refuses every test row. The report must say so plainly."""
    from datetime import date as _d
    raw = generate(n_trains=2, n_days=72, seed=6, start=_d(2026, 10, 7))
    ex, _ = make_examples(raw, k_targets=1)
    ex.to_parquet(tmp_path / "ex.parquet", index=False)
    meta = train(str(tmp_path / "ex.parquet"), str(tmp_path / "art"), rounds=10, early=5, max_depth=3,
                 provenance=pv.synthetic(), evaluation_only=True)
    from ml.train import check_split
    chk = check_split(str(tmp_path / "ex.parquet"))
    assert 12 in chk["test_months"] and 12 not in chk["target_months_in_training"]
    rep = evaluate(str(tmp_path / "ex.parquet"), str(tmp_path / "art"), out=str(tmp_path / "r.json"))
    assert chk["test_rows_with_month_seen_in_training"] == 0
    assert rep["n"] == 0 and rep["recommendation"].startswith("NO VALID EVALUATION")
    assert "OUT_OF_RANGE" in rep["refused_by_model"]
    assert json.loads((tmp_path / "r.json").read_text())["n"] == 0
    assert "test_months_seen" in meta["metrics"] and "test_note" in meta["metrics"]


def test_changed_examples_refused_before_training(tmp_path):
    path = tmp_path / "examples.parquet"
    path.write_bytes(b"original")
    pv.write(path, pv.synthetic())
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="differ from their provenance"):
        train(str(path), str(tmp_path / "art"))
