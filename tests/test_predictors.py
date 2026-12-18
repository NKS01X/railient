"""Optional ML path: interface, modes, fallbacks, quantile distribution, feature parity.
Uses StaticPredictor (deterministic stand-in) - no XGBoost needed here."""
import math

import pytest

from backend.core.config import EngineConfig
from backend.core.models import MonitorState, StopReport, TrainHistory
from backend.core.observations import ingest_stop_report
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import ist_epoch
from backend.predictors.features import FEATURES, encode_row, make_features, unseen_categories
from backend.predictors.interface import PredictorUnavailable, StaticPredictor
from backend.predictors.quantile_dist import QuantileDist
from backend.providers.ntes_parse import stop_report_from_live_status
from backend.timetable.schedule import Stop, TrainSchedule
from tests.helpers import M, T0, hist, trip

D = "2026-12-21"
SCHED = TrainSchedule(number="12004", type_code="SHT", stops=[
    Stop("NDLS", 1, 1, None, "06:10"), Stop("ALJN", 2, 1, "07:45", "07:47"),
    Stop("CNB", 3, 1, "11:23", "11:28"), Stop("LKO", 4, 1, "13:00", None)])


def _trip(**kw):
    d = dict(trip_id="ml1", interchange="CNB", leg1_train="12004", leg1_sched_arr=ist_epoch(D, "11:23"),
             leg2_sched_dep=ist_epoch(D, "11:53"), travel_date=D, leg1_platform="1", leg2_platform="2")
    d.update(kw)
    return trip(**d)


def _report(station="ALJN", sched="07:45", delay=30, reported="08:16", service_date=D, day=None):
    day = day or D
    s = ist_epoch(day, sched)
    return StopReport(station_code=station, sched_arr=s, actual_arr=s + delay * 60,
                      arrival_delay_min=delay, reported_at=ist_epoch(day, reported) if reported else s + delay * 60 + 60,
                      service_date=service_date)


def _engine(mode, predictor=StaticPredictor(5, 25, 45)):
    cfg = EngineConfig()
    cfg.prediction.mode = mode
    return RiskEngine(cfg, predictor=predictor)


def _hist_with_report(**kw):
    h, out = ingest_stop_report(TrainHistory(train_no="12004", station_code="CNB"), _report(**kw))
    assert out == "FOUND"
    return h


NOW = ist_epoch(D, "08:30")


def test_mathematical_mode_ignores_predictor():
    ev = _engine("mathematical").evaluate(_trip(), _hist_with_report(), None, NOW, leg1_schedule=SCHED)
    assert ev.prediction["used"] == "mathematical" and "ml" not in ev.prediction


def test_shadow_records_ml_but_decides_with_math():
    tr, h = _trip(), _hist_with_report()
    math_only = _engine("mathematical").evaluate(tr, h, None, NOW, leg1_schedule=SCHED)
    shadow = _engine("shadow").evaluate(tr, h, None, NOW, leg1_schedule=SCHED)
    assert shadow.p_miss == math_only.p_miss                      # decisions unchanged
    assert shadow.prediction["ml"]["q50"] == 55                   # 30 now + 25 additional
    assert shadow.prediction["used"] == "mathematical" and shadow.prediction["model_version"] == "static-0"


def test_hybrid_uses_ml_quantiles_exactly():
    ev = _engine("hybrid").evaluate(_trip(), _hist_with_report(), None, NOW, leg1_schedule=SCHED)
    assert ev.prediction["used"] == "ml"
    assert (ev.leg1.p10_delay_min, ev.leg1.projected_delay_min, ev.leg1.p90_delay_min) == (35, 55, 75)
    assert any(r.code == "PREDICTION_SOURCE" for r in ev.reasons)


@pytest.mark.parametrize("setup,reason", [
    (dict(h=None), "NO_STOP_REPORT"),
    (dict(schedule=None), "NO_SCHEDULE"),
    (dict(report=dict(station="CNB", sched="11:23", reported="11:55"), now="11:56"), "AT_TARGET"),
    (dict(report=dict(station="LKO", sched="13:00", reported="13:35"), now="13:40"), "NOT_UPSTREAM"),
    (dict(now="11:00"), "STALE_REPORT"),
])
def test_fallback_reasons(setup, reason):
    h = setup.get("h", "x")
    if h == "x":
        h = _hist_with_report(**setup.get("report", {}))
    now = ist_epoch(D, setup.get("now", "08:30"))
    sched = setup["schedule"] if "schedule" in setup else SCHED
    ev = _engine("hybrid").evaluate(_trip(), h, None, now, leg1_schedule=sched)
    assert ev.prediction["used"] == "mathematical" and ev.prediction["fallback_reason"] == reason


def test_model_refusal_and_crash_fall_back():
    class Refuses:
        name, model_version, feature_schema_version = "r", "r1", "fog-fq-1"

        def predict(self, f):
            raise PredictorUnavailable("UNSEEN_CATEGORY", "current_station")

    class Crashes(Refuses):
        def predict(self, f):
            raise RuntimeError("boom")
    for p, why in ((Refuses(), "UNSEEN_CATEGORY"), (Crashes(), "MODEL_ERROR")):
        ev = _engine("hybrid", p).evaluate(_trip(), _hist_with_report(), None, NOW, leg1_schedule=SCHED)
        assert ev.prediction["used"] == "mathematical" and ev.prediction["fallback_reason"] == why


def test_alternatives_use_the_same_leg1_projection():
    from backend.core.models import FallbackOption
    eng, tr, h = _engine("hybrid"), _trip(leg2_sched_arr_dest=ist_epoch(D, "13:30")), _hist_with_report()
    opt = FallbackOption(train_no="12554", sched_dep=ist_epoch(D, "12:20"), sched_arr_dest=ist_epoch(D, "14:10"),
                         type_code="SUF")
    r = evaluate_tick(eng, AlertStateMachine(eng.cfg), tr, h, None, MonitorState(trip_id=tr.trip_id), NOW,
                      options=[opt], leg1_schedule=SCHED)
    assert r.evaluation.prediction["used"] == "ml"
    assert r.plan.p_catch == pytest.approx(1 - r.evaluation.p_miss, abs=1e-9)   # identical draws & projection


def test_quantile_dist_reproduces_quantiles_and_skew():
    d = QuantileDist(35, 55, 95)
    assert [round(d.ppf(u), 6) for u in (0.1, 0.5, 0.9)] == [35, 55, 95]
    assert d.cdf(55) == pytest.approx(0.5) and d.sr > d.sl
    crossed = QuantileDist(40, 35, 60)                         # Q10 > Q50 from the model
    assert crossed.ppf(0.1) <= crossed.ppf(0.5) <= crossed.ppf(0.9)
    t = QuantileDist(35, 55, 75, lo=50)
    assert min(t.ppf((i + .5) / 100) for i in range(100)) >= 50
    wide = QuantileDist(35, 55, 75, extra_sd=10)
    assert wide.ppf(0.5) == pytest.approx(55) and wide.ppf(0.9) > 75


def test_feature_parity_training_row_equals_live_report():
    """The SAME function builds a historical example and a live feature row."""
    prev, cur = _report("NDLS", "06:10", 10, "06:21"), _report("ALJN", "07:45", 30, "08:16")
    live = make_features("12004", "SHT", cur.station_code, cur.sched_arr, cur.actual_arr, cur.arrival_delay_min,
                         "CNB", ist_epoch(D, "11:23"), prev.actual_arr, prev.arrival_delay_min)
    # what ml/prepare.py computes from dataset columns for the same stops:
    hist_row = make_features("12004", "SHT", "ALJN", ist_epoch(D, "07:45"), ist_epoch(D, "08:15"), 30.0,
                             "CNB", ist_epoch(D, "11:23"), ist_epoch(D, "06:20"), 10.0)
    assert live == hist_row
    assert live["delay_slope"] == pytest.approx(20 / 115) and live["remaining_sched_min"] == 218
    assert (live["month"], live["hour"], live["weekday"]) == (12, 11, 0)
    assert list(live) == FEATURES


def test_encoding_and_unseen_categories():
    f = make_features("99999", "SHT", "ALJN", T0, T0, 5, "CNB", T0 + 3600)
    vocab = {"train_number": ["12004"], "category": ["SHT"], "current_station": ["ALJN"], "target_station": ["CNB"]}
    row = encode_row(f, vocab)
    assert math.isnan(row[0]) and row[1:4] == [0.0, 0.0, 0.0] and math.isnan(row[5])
    assert unseen_categories(f, vocab) == []                         # new train number is allowed
    assert unseen_categories({**f, "current_station": "PNBE"}, vocab) == ["current_station"]


def test_stop_reports_only_from_genuine_arrivals():
    arr = {"TrainNo": "12004", "CurrentStation": "ALJN", "LastUpdate": "Train has arrived at ALIGARH JN",
           "DelayArr": "00:30"}
    r = stop_report_from_live_status(arr, SCHED, D, ist_epoch(D, "08:16"))
    assert r.station_code == "ALJN" and r.arrival_delay_min == 30 and r.actual_arr == ist_epoch(D, "08:15")
    dep = dict(arr, LastUpdate="Train has departed from ALIGARH JN")
    run = dict(arr, LastUpdate="Train is running late by 30 minutes", CurrentStation="ALJN")
    assert stop_report_from_live_status(dep, SCHED, D, 0) is None
    assert stop_report_from_live_status(run, SCHED, D, 0) is None


def test_stop_report_ingestion_rules():
    h = TrainHistory(train_no="12004", station_code="CNB")
    h, o1 = ingest_stop_report(h, _report("NDLS", "06:10", 10, "06:21"))
    h, o2 = ingest_stop_report(h, _report("NDLS", "06:10", 10, "06:25"))
    h, o3 = ingest_stop_report(h, _report("ALJN", "07:45", 30, "08:16"))
    h, o4 = ingest_stop_report(h, _report("NDLS", "06:10", 12, "08:20"))
    bad = _report("ALJN", "07:45", 30, "08:16")
    bad.arrival_delay_min = 90                     # inconsistent with actual - scheduled
    _, o5 = ingest_stop_report(h, bad)
    assert (o1, o2, o3, o5) == ("FOUND", "DUPLICATE", "FOUND", "INVALID") and o4 in ("DUPLICATE", "OUT_OF_ORDER")
    assert [r.station_code for r in h.stop_reports] == ["NDLS", "ALJN"]


def test_backend_never_imports_heavy_ml_libraries_at_load_time():
    """The Lambda core must run without xgboost/pandas/numpy (they're lazy, predictor-only)."""
    import ast
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "backend"
    bad = []
    for p in root.rglob("*.py"):
        for n in ast.parse(p.read_text()).body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
                if any(x.split(".")[0] in ("xgboost", "pandas", "numpy", "sklearn") for x in names if x):
                    bad.append(str(p))
    assert bad == []


# ------------------------------------------------------------------ v4.1: effective quantiles
def _grid(d, n=400):
    return [d.ppf((i + 0.5) / n) for i in range(n)]


def test_raw_quantiles_exact_only_without_widening_or_truncation():
    plain = QuantileDist(35, 55, 95)
    assert [plain.ppf(u) for u in (0.1, 0.5, 0.9)] == pytest.approx([35, 55, 95], abs=1e-9)
    wide = QuantileDist(35, 55, 95, extra_sd=10)
    assert wide.ppf(0.5) == pytest.approx(55)                       # median kept
    assert wide.ppf(0.1) < 35 and wide.ppf(0.9) > 95                # effective Q10/Q90 move OUTWARD
    cut = QuantileDist(35, 55, 95, lo=45)                           # bound inside the left half
    assert cut.ppf(0.1) > 35 and cut.ppf(0.5) > 55 and cut.ppf(0.9) > 95   # all move UP


@pytest.mark.parametrize("q,extra,lo", [((35, 55, 95), 0, None), ((35, 55, 95), 12, None),
                                        ((35, 55, 95), 0, 45), ((35, 55, 95), 8, 60),
                                        ((40, 35, 60), 3, 30), ((10, 10, 10), 0, 9)])
def test_distribution_stays_proper_after_widening_and_truncation(q, extra, lo):
    d = QuantileDist(*q, extra_sd=extra, lo=lo)
    xs = _grid(d)
    assert all(b >= a for a, b in zip(xs, xs[1:]))                  # ppf monotone
    if lo is not None:
        assert min(xs) >= lo and d.cdf(lo - 1e-9) == 0.0           # nothing below the bound
    assert d.cdf(-1e6) == 0.0 and d.cdf(1e6) == pytest.approx(1.0)  # normalised
    cs = [d.cdf(x) for x in range(-50, 250, 5)]
    assert all(b >= a - 1e-12 for a, b in zip(cs, cs[1:]))          # cdf monotone
    for u in (0.05, 0.3, 0.5, 0.7, 0.95):
        assert d.cdf(d.ppf(u)) == pytest.approx(u, abs=1e-6)        # ppf and cdf are inverses


def test_engine_reports_raw_model_quantiles_and_uses_adjusted_ones():
    eng = _engine("hybrid")
    late = ist_epoch(D, "09:30")                                   # report 75 min old -> widened
    ev = eng.evaluate(_trip(), _hist_with_report(), None, late, leg1_schedule=SCHED)
    ml = ev.prediction["ml"]
    assert (ml["q10"], ml["q50"], ml["q90"]) == (35, 55, 75) and ml["extra_sd"] > 0
    assert ev.leg1.p10_delay_min < 35 and ev.leg1.p90_delay_min > 75



# ------------------------------------------------------------------ v4.1: run identity
class Recording:
    """Stand-in model that records the features it was given."""
    name, model_version, feature_schema_version = "rec", "rec-1", "fog-fq-1"

    def __init__(self):
        self.seen = []

    def predict(self, f):
        self.seen.append(dict(f))
        return StaticPredictor(5, 25, 45).predict(f)


TUE = "2026-12-22"


def test_daily_train_runs_never_share_reports():
    """Monday's run reports NDLS and ALJN; Tuesday's run reports ALJN. Tuesday's
    forecast must not use Monday's NDLS report as its 'previous' observation."""
    h = TrainHistory(train_no="12004", station_code="CNB")
    for rep in (_report("NDLS", "06:10", 10, "06:21"), _report("ALJN", "07:45", 30, "08:16"),
                _report("ALJN", "07:45", 5, "07:51", service_date=TUE, day=TUE)):
        h, out = ingest_stop_report(h, rep)
        assert out == "FOUND"                                   # Tuesday's ALJN is NOT a duplicate of Monday's
    rec = Recording()
    eng = _engine("hybrid", rec)
    tue = _trip(trip_id="tue", travel_date=TUE, leg1_sched_arr=ist_epoch(TUE, "11:23"),
                leg2_sched_dep=ist_epoch(TUE, "11:53"))
    ev = eng.evaluate(tue, h, None, ist_epoch(TUE, "08:00"), leg1_schedule=SCHED)
    f = rec.seen[-1]
    assert ev.prediction["used"] == "ml" and ev.prediction["ml"]["run_id"] == TUE
    assert f["current_delay_min"] == 5 and math.isnan(f["previous_delay_min"]) and math.isnan(f["delay_slope"])
    mon = eng.evaluate(_trip(), h, None, NOW, leg1_schedule=SCHED)            # Monday's trip: Monday only
    f2 = rec.seen[-1]
    assert mon.prediction["ml"]["run_id"] == D and f2["current_delay_min"] == 30 and f2["previous_delay_min"] == 10


def test_trip_with_only_other_runs_reports_falls_back():
    h, _ = ingest_stop_report(TrainHistory(train_no="12004", station_code="CNB"),
                              _report("ALJN", "07:45", 5, "07:51", service_date=TUE, day=TUE))
    ev = _engine("hybrid").evaluate(_trip(), h, None, NOW, leg1_schedule=SCHED)
    assert ev.prediction["used"] == "mathematical" and ev.prediction["fallback_reason"] == "OTHER_RUN_ONLY"
    ev2 = _engine("hybrid").evaluate(_trip(travel_date=""), h, None, NOW, leg1_schedule=SCHED)
    assert ev2.prediction["fallback_reason"] == "NO_SERVICE_DATE"


OVN = TrainSchedule(number="12560", type_code="SUF", stops=[
    Stop("NDLS", 1, 1, None, "22:00"), Stop("ALJN", 2, 1, "23:50", "23:52"),
    Stop("TDL", 3, 2, "01:30", "01:32"), Stop("CNB", 4, 2, "04:10", "04:15"), Stop("LKO", 5, 2, "06:00", None)])


def test_overnight_run_keeps_its_reports_across_midnight():
    """Run starting Monday 22:00: ALJN Mon 23:50 and TDL Tue 01:30 belong to the SAME run
    (service_date Monday) and form a valid slope, although the calendar date changed."""
    h = TrainHistory(train_no="12560", station_code="CNB")
    aljn = ist_epoch(D, "23:50")
    h, o1 = ingest_stop_report(h, StopReport("ALJN", aljn, aljn + 600, 10.0, aljn + 660, service_date=D))
    tdl = ist_epoch(TUE, "01:30")
    h, o2 = ingest_stop_report(h, StopReport("TDL", tdl, tdl + 1500, 25.0, tdl + 1560, service_date=D))
    assert (o1, o2) == ("FOUND", "FOUND")
    rec = Recording()
    tr = trip(trip_id="ovn", interchange="CNB", leg1_train="12560", travel_date=D,
              leg1_sched_arr=ist_epoch(TUE, "04:10"), leg2_sched_dep=ist_epoch(TUE, "04:50"),
              leg1_platform="1", leg2_platform="2")
    ev = _engine("hybrid", rec).evaluate(tr, h, None, tdl + 1600, leg1_schedule=OVN)
    f = rec.seen[-1]
    assert ev.prediction["used"] == "ml" and ev.prediction["ml"]["previous_station"] == "ALJN"
    assert f["current_delay_min"] == 25 and f["previous_delay_min"] == 10
    assert f["delay_slope"] == pytest.approx(15 / 115)       # 23:60 -> 01:55 = 115 min of clock
    assert f["remaining_sched_min"] == 160                   # TDL 01:30 -> CNB 04:10 (scheduled)


def test_overlapping_daily_runs_are_kept_apart():
    """Tuesday's run (service_date Tue) reports ALJN at Tue 23:55 while Monday's
    overnight run's TDL report (Tue 01:30) is still in history: neither contaminates the other."""
    h = TrainHistory(train_no="12560", station_code="CNB")
    a1 = ist_epoch(D, "23:50")
    t1 = ist_epoch(TUE, "01:30")
    a2 = ist_epoch(TUE, "23:50")
    for rep in (StopReport("ALJN", a1, a1 + 600, 10.0, a1 + 660, service_date=D),
                StopReport("TDL", t1, t1 + 1500, 25.0, t1 + 1560, service_date=D),
                StopReport("ALJN", a2, a2 + 300, 5.0, a2 + 360, service_date=TUE)):
        h, out = ingest_stop_report(h, rep)
        assert out == "FOUND"
    from backend.core.observations import reports_for_run
    assert [r.station_code for r in reports_for_run(h, D)] == ["ALJN", "TDL"]
    assert [r.station_code for r in reports_for_run(h, TUE)] == ["ALJN"]
    # A report claiming Monday's run but scheduled far outside that run's days is rejected.
    far = ist_epoch("2026-12-28", "10:00")
    _, out = ingest_stop_report(h, StopReport("CNB", far, far, 0.0, far + 60, service_date=D))
    assert out == "INVALID"


def test_run_history_is_bounded_per_run():
    h = TrainHistory(train_no="12004", station_code="CNB")
    for k, day in enumerate(["2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"]):
        for j, (stn, hhmm) in enumerate([("NDLS", "06:10"), ("ALJN", "07:45")]):
            s = ist_epoch(day, hhmm)
            h, _ = ingest_stop_report(h, StopReport(stn, s, s + 300, 5.0, s + 360, service_date=day))
    assert sorted({r.service_date for r in h.stop_reports}) == ["2026-12-19", "2026-12-20", "2026-12-21"]


def test_bundled_model_is_offline_only():
    from pathlib import Path
    from backend.predictors.runtime import engine_from_env

    path = Path(__file__).resolve().parents[1] / "ml" / "artifacts_eval"
    tr, h = _trip(), _hist_with_report()
    baseline = _engine("mathematical").evaluate(tr, h, None, NOW, leg1_schedule=SCHED)
    for mode in ("shadow", "hybrid"):
        engine, status = engine_from_env(environ={"FOG_PREDICTION_MODE": mode, "FOG_MODEL_DIR": str(path)})
        assert engine.predictor is None and status.startswith("EVALUATION_ONLY")
        ev = engine.evaluate(tr, h, None, NOW, leg1_schedule=SCHED)
        assert ev.prediction["used"] == "mathematical"
        assert ev.prediction["fallback_reason"] == "NO_MODEL"
        assert ev.p_miss == baseline.p_miss


def test_bundled_quantiles_and_input_guards():
    from pathlib import Path
    from backend.predictors.quantile_predictor import QuantilePredictor

    pytest.importorskip("xgboost")
    path = Path(__file__).resolve().parents[1] / "ml" / "artifacts_eval"
    predictor = QuantilePredictor(str(path), allow_evaluation_only=True)
    tr, report = _trip(), _report()
    features = make_features(tr.leg1_train, SCHED.type_code, report.station_code, report.sched_arr,
                             report.actual_arr, report.arrival_delay_min, tr.interchange, tr.leg1_sched_arr)
    out = predictor.predict(features)
    assert out.model_version == "fq-20261218-292e46d846ce"
    assert all(math.isfinite(q) for q in (out.q10, out.q50, out.q90))
    assert out.q10 <= out.q50 <= out.q90
    assert (out.q10, out.q50, out.q90) == pytest.approx((-27.241, -1.026, 30.740), abs=0.001)
    with pytest.raises(PredictorUnavailable, match="OUT_OF_RANGE"):
        predictor.predict({**features, "month": 1})
    with pytest.raises(PredictorUnavailable, match="MISSING_INPUT"):
        predictor.predict({**features, "remaining_sched_min": None})
