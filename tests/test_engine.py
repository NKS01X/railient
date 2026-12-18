"""RiskEngine: Monte Carlo correctness, determinism, terminal outcomes, fallbacks."""
import pytest

from backend.core.config import EngineConfig
from backend.core.models import DataTrust, FallbackOption, Mobility, TripStatus
from backend.core.observations import LEG1, LEG2, assess_trust, ingest, relevant_delay
from backend.core.propagation import LegProjection
from backend.core.risk_engine import RiskEngine, analytic_p_miss
from backend.core.stats import LogNormal, SplitNormal
from tests.helpers import M, T0, board, hist, obs, trip


def _proj(mode, sigma, role="leg1"):
    d = SplitNormal.from_sigma(mode, sigma, 1.0) if sigma > 0 else None
    return LegProjection(role=role, train_no="x", sched_time=T0, trust=DataTrust.FRESH, age_min=0,
                         blind_min=0, n_points=3, reported_delay_min=mode, trend=0, resid_sd=0,
                         platform=None, cancelled=False, confirmed=False,
                         fixed_delay=None if sigma > 0 else mode, dist=d, sigma=sigma, mode=mode)


@pytest.mark.parametrize("buf,d1,s1,d2,s2,tm", [
    (30, 10, 6, 0, 0, 10), (20, 15, 8, 5, 4, 8), (25, 30, 10, 20, 5, 12), (15, 0, 3, 0, 0, 9),
    (40, 35, 12, 0, 0, 10),
])
def test_monte_carlo_matches_analytic_gaussian(buf, d1, s1, d2, s2, tm):
    eng = RiskEngine()
    t_sd_log = 0.02   # near-deterministic transfer so the Gaussian formula is exact enough
    tdist = LogNormal(tm, t_sd_log)
    slacks = eng._slacks("k", buf, _proj(d1, s1), _proj(d2, s2, "leg2"), tdist)
    p_mc = sum(1 for s in slacks if s < 0) / len(slacks)
    p_an = analytic_p_miss(buf, d1, s1, d2, s2, tdist.mean(), tdist.var() ** 0.5)
    assert p_mc == pytest.approx(p_an, abs=0.012)


def test_correlation_option_matches_analytic():
    cfg = EngineConfig()
    cfg.risk.leg_correlation = 0.5
    eng = RiskEngine(cfg)
    tdist = LogNormal(10, 0.02)
    slacks = eng._slacks("k", 20, _proj(15, 8), _proj(10, 8, "leg2"), tdist)
    p_mc = sum(1 for s in slacks if s < 0) / len(slacks)
    assert p_mc == pytest.approx(analytic_p_miss(20, 15, 8, 10, 8, 10, 0.2, rho=0.5), abs=0.015)


def _eval(eng, tr, p1pts, now_min, p2pts=None, **latest):
    h1 = hist(tr.leg1_train, p1pts, **latest) if p1pts is not None else None
    h2 = hist(tr.leg2_train, p2pts) if p2pts is not None else None
    return eng.evaluate(tr, h1, h2, T0 + now_min * M)


def test_deterministic_same_inputs_same_output():
    eng1, eng2 = RiskEngine(), RiskEngine()
    tr = trip()
    a = _eval(eng1, tr, [(-10, 8), (-5, 9), (0, 10)], 0)
    b = _eval(eng2, tr, [(-10, 8), (-5, 9), (0, 10)], 0)
    assert a.to_dict() == b.to_dict()


def test_p_miss_monotone_in_delay_and_buffer():
    eng = RiskEngine()
    ps = [_eval(eng, trip(), [(0, d)], 0).p_miss for d in (0, 5, 10, 15, 20, 30, 45)]
    assert ps == sorted(ps) and ps[0] < 0.05 and ps[-1] > 0.95
    pb = [_eval(eng, trip(buffer_min=b), [(0, 10)], 0).p_miss for b in (15, 25, 35, 50)]
    assert pb == sorted(pb, reverse=True)


def test_leg2_delay_offsets_leg1_delay():
    eng = RiskEngine()
    alone = _eval(eng, trip(buffer_min=20), [(0, 40)], 0)
    both = _eval(eng, trip(buffer_min=20), [(0, 40)], 0, p2pts=[(0, 45)])
    assert alone.p_miss > 0.99 and both.p_miss < 0.3


def test_cancel_flags_are_reported_not_terminal():
    eng = RiskEngine()
    tr = trip()
    h2 = hist(tr.leg2_train, [(0, 0)], cancelled=True)
    h2.cancel_streak = 1
    ev = eng.evaluate(tr, hist(tr.leg1_train, [(0, 5)]), h2, T0)
    assert ev.terminal is None and ev.leg2_cancel.value == "REPORTED" and "not yet confirmed" in ev.cancel_reason


def test_missed_and_connected_after_departure():
    eng = RiskEngine()
    tr = trip(buffer_min=30)
    dep = tr.leg2_sched_dep
    h2 = hist(tr.leg2_train, [(150, 0)], has_departed=True, actual_dep=dep)
    late = hist(tr.leg1_train, [(150, 40)])                               # still 40 late, not arrived
    assert eng.evaluate(tr, late, h2, dep + 60).terminal == TripStatus.MISSED.value
    early = hist(tr.leg1_train, [(118, 0)], has_arrived=True, actual_arr=tr.leg1_sched_arr)
    assert eng.evaluate(tr, early, h2, dep + 60).terminal == TripStatus.CONNECTED.value


def test_time_passed_without_confirmation_resolves():
    eng = RiskEngine()
    tr = trip(buffer_min=30)
    ev = _eval(eng, tr, [(100, 2)], 150 + 31)       # long after departure, no leg-2 data
    assert ev.terminal == TripStatus.CONNECTED.value


def test_reasons_and_outputs_are_sane():
    eng = RiskEngine()
    ev = _eval(eng, trip(), [(-10, 8), (-5, 9), (0, 10)], 0)
    assert 0 <= ev.p_miss <= 1
    assert ev.slack_p10_min <= ev.slack_median_min <= ev.slack_p90_min
    assert ev.reasons and ev.reasons[0].weight >= ev.reasons[-1].weight
    assert ev.leg1.p10_delay_min <= ev.leg1.projected_delay_min <= ev.leg1.p90_delay_min


def test_design_check():
    eng = RiskEngine()
    assert eng.design_check(trip(buffer_min=4))["verdict"] == "INFEASIBLE"
    assert eng.design_check(trip(buffer_min=12, mobility=Mobility.SOLO))["verdict"] in ("TIGHT", "OK")
    assert eng.design_check(trip(buffer_min=60))["verdict"] == "OK"


# ------------------------------------------------------------------ ingestion
def test_ingest_rules():
    cfg = EngineConfig()
    h = hist("11111", [])
    h.latest = None
    h = ingest(h, board("CNB", 0, [obs("11111", 0, 5)]), LEG1, cfg)
    assert [p.d for p in h.points] == [5]
    h = ingest(h, board("CNB", 5, [], ok=False), LEG1, cfg)           # failed poll: no change
    assert h.last_poll_ok_at == T0
    h = ingest(h, board("CNB", 6, [obs("11111", 6, 9999)]), LEG1, cfg)  # junk delay ignored
    assert [p.d for p in h.points] == [5] and h.latest.observed_at == T0 + 6 * M
    h = ingest(h, board("CNB", 7, [obs("11111", 3, 7)]), LEG1, cfg)     # out-of-order ignored
    assert h.latest.observed_at == T0 + 6 * M
    for i in range(10):
        h = ingest(h, board("CNB", 10 + i, [obs("11111", 10 + i, 10 + i)]), LEG1, cfg)
    assert len(h.points) == cfg.propagation.history_points
    h = ingest(h, board("CNB", 30, [obs("11111", 30, 20, has_departed=True)]), LEG1, cfg)
    h = ingest(h, board("CNB", 35, [obs("11111", 35, 20)]), LEG1, cfg)
    assert h.latest.has_departed                                       # sticky


def test_relevant_delay_none_is_not_zero():
    o = obs("1", 0, None)
    assert relevant_delay(o, LEG1) is None and relevant_delay(o, LEG2) is None


def test_trust_for_never_seen_train():
    sched = T0 + 300 * M
    assert assess_trust(None, sched, T0)[0] == DataTrust.PRIOR             # 5 h away, 4 h window
    assert assess_trust(None, sched, T0 + 80 * M)[0] == DataTrust.AGING
    assert assess_trust(None, sched, T0 + 100 * M)[0] == DataTrust.STALE


def test_replay_provider_state_round_trip():
    from backend.providers.replay import ReplayProvider, load_scenario
    import os
    scn = load_scenario(os.path.join(os.path.dirname(__file__), "..", "data", "scenarios", "demo_story.json"))
    p = ReplayProvider(scn)
    p.drop_pings("leg1", 2)
    p.station_board("HWH", p.base)
    q = ReplayProvider.from_state(scn, p.to_state())
    assert q.to_state() == p.to_state()
