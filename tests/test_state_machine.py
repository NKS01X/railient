"""AlertStateMachine: the 'when do we bother the user' rules."""
import glob
import os

import pytest

from backend.cli import check
from backend.core.models import (AlertKind, DataTrust, MonitorState, RiskTolerance, Trip,
                                 TripStatus, Urgency)
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine
from backend.core.timeutil import IST
from backend.core.transfer import default_registry
from backend.providers.replay import load_scenario, run_scenario
from tests.helpers import M, T0, fake_eval, trip

SM = AlertStateMachine()


def run(ps, tr=None, start=0, step=5, **kw):
    """Feed a sequence of P(miss) (or (p, kwargs) tuples) through the machine."""
    tr = tr or trip()
    st = MonitorState(trip_id=tr.trip_id)
    results = []
    for i, item in enumerate(ps):
        p, extra = (item if isinstance(item, tuple) else (item, {}))
        args = dict(kw)
        args.update(extra)
        ev = fake_eval(p, now_min=start + i * step, **args)
        res = SM.step(tr, st, ev, ev.evaluated_at)
        st = res.state
        results.append(res)
    return results


def alerts(results):
    return [r.alert for r in results if r.alert]


def test_silent_when_safe():
    assert alerts(run([0.01, 0.02, 0.05, 0.08, 0.03] * 6)) == []


def test_single_spike_does_not_escalate():
    res = run([0.02, 0.40, 0.03, 0.03])
    assert alerts(res) == [] and res[-1].state.status == TripStatus.SAFE


def test_two_ticks_escalate_once():
    res = run([0.02, 0.30, 0.32, 0.35, 0.33])
    al = alerts(res)
    assert len(al) == 1 and al[0].kind == AlertKind.RISK_ESCALATION and al[0].status == TripStatus.AT_RISK
    assert al[0].needs_fallbacks


def test_hysteresis_band_holds():
    res = run([0.30, 0.30, 0.12, 0.12, 0.11, 0.13])   # 0.12 is below enter(0.15) but above exit(0.10)
    assert res[-1].state.status == TripStatus.AT_RISK
    assert len(alerts(res)) == 1


def test_no_flapping_spam():
    seq = [0.05, 0.2, 0.08, 0.22, 0.09, 0.25, 0.07, 0.3, 0.06, 0.2, 0.08, 0.21] * 3
    al = alerts(run(seq))
    assert len([a for a in al if a.kind == AlertKind.RISK_ESCALATION]) <= 1


def test_immediate_escalation_when_sure_or_close():
    assert run([0.02, 0.9])[1].alert is not None                         # very sure
    res = run([0.02, 0.4], minutes_left=30)                               # departure close
    assert res[1].alert is not None and res[1].state.status == TripStatus.AT_RISK


def test_likely_miss_near_departure_is_urgent():
    res = run([0.7, 0.7], minutes_left=60)
    assert res[1].alert.status == TripStatus.LIKELY_MISS and res[1].alert.urgency == Urgency.URGENT


def test_escalation_ladder_and_recovery():
    seq = [0.3, 0.3, 0.7, 0.7, 0.7, 0.02, 0.02, 0.02, 0.02, 0.02]
    al = alerts(run(seq))
    kinds = [(a.kind, a.status) for a in al]
    assert kinds == [(AlertKind.RISK_ESCALATION, TripStatus.AT_RISK),
                     (AlertKind.RISK_ESCALATION, TripStatus.LIKELY_MISS),
                     (AlertKind.RISK_RECOVERY, TripStatus.SAFE)]
    assert [a.alert_seq for a in al] == [1, 2, 3]


def test_recovery_waits_for_gap_and_bounce_back_is_silent():
    # warn, quick dip to safe, straight back up: only the original warning goes out
    seq = [0.3, 0.3, 0.02, 0.02, 0.3, 0.3, 0.3]
    al = alerts(run(seq))
    assert len(al) == 1


def test_stale_notice_once_per_episode_on_40_min_gap():
    seq = [(0.06, {"trust": DataTrust.FRESH})] * 3
    seq += [(0.07, {"trust": DataTrust.AGING})] * 3
    seq += [(0.08, {"trust": DataTrust.STALE})] * 6          # 40+ min without data
    al = alerts(run(seq))
    assert [a.kind for a in al] == [AlertKind.STALE_DATA]
    assert al[0].urgency == Urgency.LOW


def test_stale_notice_skipped_when_risk_negligible():
    seq = [(0.001, {"trust": DataTrust.STALE, "slack_p10": 40.0})] * 6
    assert alerts(run(seq)) == []


def test_second_stale_episode_respects_cooldown():
    s = [(0.06, {"trust": DataTrust.STALE})] * 2 + [(0.06, {"trust": DataTrust.FRESH})] \
        + [(0.06, {"trust": DataTrust.STALE})] * 2 + [(0.06, {"trust": DataTrust.FRESH})] * 3 \
        + [(0.06, {"trust": DataTrust.STALE})] * 2
    al = alerts(run(s))
    # first at minute 0; minute 15 is within the 30 min cooldown; minute 40 is a new episode
    assert [a.created_at for a in al] == [T0, T0 + 40 * M]


def test_escalation_during_stale_carries_limited_confidence_and_no_extra_note():
    seq = [(0.4, {"trust": DataTrust.STALE})] * 4
    al = alerts(run(seq))
    assert len(al) == 1 and al[0].kind == AlertKind.RISK_ESCALATION and "cautious" in al[0].message


def test_missed_and_connected():
    res = run([0.9, (1.0, {"terminal": "MISSED", "leg2_confirmed": True})])
    assert res[1].alert.kind == AlertKind.MISSED and not res[1].ask_outcome
    res2 = run([0.02, (0.01, {"terminal": "CONNECTED"})])
    assert res2[1].alert is None and res2[1].ask_outcome and res2[1].state.closed


def _quiet_trip():
    # quiet hours covering T0's IST time-of-day +- 1 h
    from datetime import datetime
    m = datetime.fromtimestamp(T0, tz=IST)
    cur = m.hour * 60 + m.minute
    return trip(quiet_hours=[(cur - 60) % 1440, (cur + 60) % 1440])


def test_quiet_hours_hold_then_release():
    tr = _quiet_trip()
    res = run([0.3] * 16, tr=tr, minutes_left=300)        # 75 min: crosses the end of quiet hours
    held = [r for r in res if r.held_alert_reason == "quiet_hours"]
    al = alerts(res)
    assert held and len(al) == 1
    assert al[0].created_at >= T0 + 60 * M


def test_quiet_hours_do_not_block_urgent():
    tr = _quiet_trip()
    res = run([0.7, 0.7], tr=tr, minutes_left=60)
    assert res[1].alert is not None and res[1].alert.urgency == Urgency.URGENT


def test_prior_mode_holds_escalation_until_live_data():
    seq = [(0.4, {"trust": DataTrust.PRIOR})] * 3 + [(0.4, {"trust": DataTrust.FRESH})]
    res = run(seq)
    assert alerts(res[:3]) == [] and res[1].held_alert_reason == "awaiting_live_data"
    assert res[3].alert is not None


def test_alert_cap():
    seq = []
    for _ in range(10):
        seq += [0.3, 0.3, 0.3, 0.3] + [0.01] * 5
    al = alerts(run(seq))
    assert len(al) <= SM.cfg.alert.max_alerts_per_trip


def test_tolerance_and_no_alternatives_shift_thresholds():
    p = [0.12, 0.12]
    assert alerts(run(p)) == []                                                   # balanced
    assert len(alerts(run(p, tr=trip(risk_tolerance="cautious")))) == 1
    tr = trip()
    st = MonitorState(trip_id="t1")
    for i in range(2):
        r = SM.step(tr, st, fake_eval(0.12, now_min=5 * i), T0 + 5 * i * M, no_alternatives=True)
        st = r.state
    assert st.status == TripStatus.AT_RISK


def test_state_is_not_mutated_in_place():
    st = MonitorState(trip_id="t1")
    SM.step(trip(), st, fake_eval(0.9), T0)
    assert st.alert_seq == 0 and st.status == TripStatus.SAFE


# ------------------------------------------------------------------ full scenarios
SCN = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "data", "scenarios", "*.json")))


@pytest.mark.parametrize("path", SCN, ids=[os.path.basename(p)[:-5] for p in SCN])
def test_scenario_expectations(path):
    eng = RiskEngine(stations=default_registry())
    scn = load_scenario(path)
    recs = run_scenario(scn, eng, AlertStateMachine(eng.cfg))
    assert check(scn, recs) == []
