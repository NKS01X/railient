"""Contracts other teammates depend on: serialisation, validation, time handling,
plus a fuzz test that the engine never crashes or returns nonsense."""
import json
import random
from decimal import Decimal

import pytest

from backend.core.config import EngineConfig
from backend.core.models import (Alert, AlertKind, DataTrust, MonitorState, TickResult, TrainHistory,
                                 Trip, TripStatus, Urgency)
from backend.core.observations import LEG1, LEG2, ingest
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import fmt_pct, in_quiet_hours, ist_epoch, parse_hhmm_delay
from tests.helpers import M, T0, board, hist, obs, trip


def test_trip_validation_catches_midnight_bugs():
    with pytest.raises(ValueError, match="BEFORE"):
        trip(buffer_min=-5).validate()
    with pytest.raises(ValueError, match="24 h"):
        trip(buffer_min=25 * 60).validate()
    with pytest.raises(ValueError):
        trip(leg2_train="11111").validate()
    trip(buffer_min=30).validate()


def test_ist_epoch_and_day_offset():
    a = ist_epoch("2026-12-20", "23:55")
    b = ist_epoch("2026-12-20", "00:10", day_offset=1)
    assert b - a == 15 * 60
    assert ist_epoch("2026-12-20", "05:30") % 86400 == 0     # 05:30 IST == 00:00 UTC


def test_parse_ntes_delay_strings():
    assert parse_hhmm_delay("01:25") == 85
    assert parse_hhmm_delay("00:00") == 0
    assert parse_hhmm_delay("") is None and parse_hhmm_delay(None) is None
    assert parse_hhmm_delay("RT") is None                    # "right time" text etc. -> unknown


def test_quiet_hours_wrap_midnight():
    q = (23 * 60, 6 * 60)
    assert in_quiet_hours(ist_epoch("2026-12-20", "23:30"), q)
    assert in_quiet_hours(ist_epoch("2026-12-20", "02:00"), q)
    assert not in_quiet_hours(ist_epoch("2026-12-20", "07:00"), q)
    assert not in_quiet_hours(ist_epoch("2026-12-20", "07:00"), None)


def test_fmt_pct_never_claims_certainty():
    assert fmt_pct(0.0) == "<1%" and fmt_pct(1.0) == ">99%" and fmt_pct(0.42) == "42%"


def test_full_tick_round_trips_json_and_dynamo():
    eng, sm = RiskEngine(), AlertStateMachine()
    tr = trip()
    res = evaluate_tick(eng, sm, tr, hist(tr.leg1_train, [(-10, 20), (-5, 25), (0, 30)]), None,
                        MonitorState(trip_id=tr.trip_id), T0)
    d = json.loads(json.dumps(res.to_dict()))
    back = TickResult.from_dict(d)
    assert back.to_dict() == res.to_dict()
    item = res.state.to_dynamo()
    assert not any(isinstance(v, float) for v in item.values())
    assert MonitorState.from_dynamo(item).to_dict() == res.state.to_dict()
    tr_back = Trip.from_dynamo(tr.to_dynamo())
    assert tr_back == tr
    h = hist("1", [(0, 1.5)])
    assert TrainHistory.from_dynamo(h.to_dynamo()).to_dict() == h.to_dict()


def test_alert_idempotency_key():
    a = Alert(trip_id="t9", alert_seq=3, kind=AlertKind.MISSED, status=TripStatus.MISSED,
              urgency=Urgency.URGENT, created_at=0, p_miss=1.0, title="", message="",
              data_trust=DataTrust.FRESH)
    assert a.idempotency_key == "t9#3"


def test_config_override_from_json():
    cfg = EngineConfig.from_dict({"alert": {"confirm_ticks": 3}, "risk": {"n_samples": 500}})
    assert cfg.alert.confirm_ticks == 3 and cfg.risk.n_samples == 500
    with pytest.raises(KeyError):
        EngineConfig.from_dict({"alert": {"typo": 1}})


FUZZ_SLOW = bool(__import__("os").environ.get("FOG_SLOW"))


def test_fuzz_engine_never_breaks():
    """Random patchy histories, cancellations and alternatives: no exceptions,
    probabilities in [0,1], ordered quantiles, valid ranking, alert_seq 1..n.
    Fast by default (200 Monte Carlo samples, 25 trips) - these are invariants,
    not statistics. FOG_SLOW=1 runs the production sample size and 60 trips."""
    rng = random.Random(42)
    cfg = EngineConfig()
    cfg.risk.n_samples = 2000 if FUZZ_SLOW else 200
    eng, sm = RiskEngine(cfg), AlertStateMachine(cfg)
    for k in range(60 if FUZZ_SLOW else 25):
        buf = rng.choice([5, 10, 20, 30, 45, 90])
        tr = trip(buffer_min=buf, trip_id=f"f{k}", mobility=rng.choice(["solo", "luggage", "wheelchair"]),
                  leg1_platform=rng.choice([None, "1", "7"]), leg2_platform=rng.choice([None, "2", "12"]))
        h1 = TrainHistory(train_no=tr.leg1_train, station_code="CNB")
        h2 = TrainHistory(train_no=tr.leg2_train, station_code="CNB")
        st = MonitorState(trip_id=tr.trip_id)
        from backend.core.models import FallbackOption
        opts = [FallbackOption(train_no=f"3{k:02d}{j:02d}", sched_dep=T0 + (130 + buf + 15 * j) * M,
                               sched_arr_dest=T0 + (300 + buf + rng.choice([-40, 0, 60, 200])) * M,
                               type_code=rng.choice(["MEX", "RAJ", "PAS", ""]), platform=rng.choice([None, "5"]))
                for j in range(rng.randint(0, 5))]
        ah = {o.train_no: TrainHistory(train_no=o.train_no, station_code="CNB") for o in opts}
        d1 = rng.uniform(-5, 60)
        seqs = []
        for minute in range(0, 120 + buf + 30, 5):
            o = []
            if rng.random() < 0.6:
                d1 = max(-5, d1 + rng.gauss(0.5, 3))
                o.append(obs(tr.leg1_train, minute, round(d1),
                             has_arrived=minute >= 120 + d1 and rng.random() < 0.8,
                             platform=rng.choice([None, "3"])))
            if rng.random() < 0.4:
                o.append(obs(tr.leg2_train, minute, rng.choice([None, 0, 5, 30]),
                             cancelled=rng.random() < 0.01))
            for f in opts:
                if rng.random() < 0.3:
                    o.append(obs(f.train_no, minute, rng.choice([None, 0, 20, 90]),
                                 cancelled=rng.random() < 0.05))
            b = board("CNB", minute, o, ok=rng.random() > 0.1)
            h1, h2 = ingest(h1, b, LEG1), ingest(h2, b, LEG2)
            ah = {no: ingest(h, b, LEG2) for no, h in ah.items()}
            res = evaluate_tick(eng, sm, tr, h1, h2, st, T0 + minute * M, options=opts, alt_histories=ah)
            ev = res.evaluation
            alts = res.alternatives
            assert not any(x.is_plan for x in alts) and (res.plan is None or res.plan.is_plan)
            ranks = [x.rank for x in alts]
            assert ranks == list(range(1, len(ranks) + 1))
            assert res.headline
            for x in alts + ([res.plan] if res.plan else []):
                assert 0.0 <= (x.p_catch or 0.0) <= 1.0
                assert x.tier in ("YOUR_PLAN", "BEST", "BACKUP", "LONG_WAIT", "LONG_SHOT")
                if x.tier in ("BEST", "BACKUP", "LONG_WAIT"):
                    assert x.feasible
            arrs = [x.expected_arr_dest for x in alts if x.expected_arr_dest]
            for x in alts:
                if x.expected_arr_with_backup:
                    assert x.expected_arr_with_backup >= min(arrs) - 1   # can't beat the fastest option
            assert 0.0 <= ev.p_miss <= 1.0
            assert ev.slack_p10_min <= ev.slack_median_min <= ev.slack_p90_min
            assert ev.leg1.p10_delay_min <= ev.leg1.p90_delay_min + 1e-9
            if res.alert:
                seqs.append(res.alert.alert_seq)
            st = res.state
            if st.closed:
                break
        assert seqs == list(range(1, len(seqs) + 1))
