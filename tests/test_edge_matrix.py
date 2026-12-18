"""The 53-item edge-case checklist, one entry each.

Items covered by a test elsewhere point to it (COVERED); items that only make
sense in another teammate's code say who owns them (OWNER). Everything else is
tested right here. test_matrix_is_complete() fails if an item is ever dropped.
"""
import pytest

from backend.core.models import (CancelState, DataTrust, FallbackOption, MonitorState, StationBoard,
                                 TrainHistory, TripStatus)
from backend.core.observations import LEG1, LEG2, apply_exception_check, cancel_state, ingest
from backend.core.propagation import project_leg1, project_leg2
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.transfer import TransferModel
from backend.providers.ntes_parse import parse_delay_text, parse_station_board
from tests.helpers import M, T0, board, hist, obs, trip

ENG = RiskEngine()
SCHED = T0 + 120 * M

MATRIX = {
    # 1. Train data and timing
    "1.1 malformed train number": "COVERED test_v2.py::test_read_through_cache_rules",
    "1.2 same number, two operating dates": "COVERED test_v2.py::test_wrong_day_run_is_ignored",
    "1.3 crosses midnight": "COVERED test_v2.py::test_resolve_overnight_connection_picks_right_leg2_run",
    "1.4 selected weekdays only": "COVERED test_v2.py::test_resolve_errors_are_clear",
    "1.5 timetable changes after registration": "HERE test_retimed_train_is_rebased",
    "1.6 empty but successful board": "COVERED test_v3.py::test_outcomes_are_explicit",
    "1.7 malformed / unexpected response": "HERE test_malformed_board",
    "1.8 out-of-order observation": "COVERED test_v3.py::test_outcomes_are_explicit",
    "1.9 provider clock differs": "COVERED test_v3.py::test_clock_skew_rejected",
    # 2. Delay and uncertainty
    "2.1 delay missing but listed": "HERE test_listed_without_delay",
    "2.2 delay exactly zero": "HERE test_zero_delay",
    "2.3 running early": "HERE test_running_early_is_bounded",
    "2.4 jumps by 90": "HERE test_jump_90",
    "2.5 improves by 60": "HERE test_improves_60_needs_confirmation",
    "2.6 over the 12 h junk threshold": "COVERED test_engine.py::test_ingest_rules",
    "2.7 duplicate timestamps": "COVERED test_v3.py::test_outcomes_are_explicit",
    "2.8 fewer than four observations": "COVERED test_math.py::test_two_readings_comfortable_change_waits_for_confirmation",
    "2.9 updates stop for hours": "HERE test_hours_without_updates",
    "2.10 incoming train already arrived": "COVERED test_math.py::test_arrived_train_is_certain",
    # 3. Connection and transfer
    "3.1 connecting train already departing": "COVERED test_engine.py::test_missed_and_connected_after_departure",
    "3.2 both delayed the same": "COVERED scenario both_delayed",
    "3.3 connecting train becomes more delayed": "HERE test_leg2_more_delayed_helps_only_when_confirmed",
    "3.4 connecting train recovers": "HERE test_leg2_recovery_believed_immediately",
    "3.5 unknown platform on one train": "HERE test_one_platform_unknown",
    "3.6 both platforms unknown": "COVERED test_math.py::test_transfer_known_vs_unknown_and_matrix",
    "3.7 same platform": "COVERED test_v3.py::test_same_platform_still_includes_coach_and_boarding",
    "3.8 different station complexes": "COVERED test_math.py::test_transfer_known_vs_unknown_and_matrix",
    "3.9 wheelchair, no lift": "COVERED test_math.py::test_transfer_mobility_order_and_no_lift",
    "3.10 buffer zero or negative": "HERE test_zero_or_negative_buffer_rejected",
    # 4. Cancellations and alerts
    "4.1 one false cancel flag": "COVERED scenario cancel_false_alarm",
    "4.2 two repeated cancel flags": "COVERED scenario leg2_cancelled",
    "4.3 confirmed by exceptions": "COVERED scenario cancel_confirmed_by_exceptions",
    "4.4 cancellation retracted": "COVERED scenario cancel_retracted",
    "4.5 only incoming train cancelled": "COVERED test_v2.py::test_leg1_cancel_alert_has_no_interchange_alternatives",
    "4.6 only connecting train cancelled": "COVERED test_v2.py::test_confirmed_cancel_alerts_once",
    "4.7 partial cancellation not affecting interchange": "COVERED test_v2.py::test_cancel_flags_are_role_specific",
    "4.8 diverted away from interchange": "HERE test_diversion_is_surfaced_not_guessed",
    "4.9 quiet hours vs urgent risk": "COVERED test_state_machine.py::test_quiet_hours_do_not_block_urgent",
    "4.10 two Lambdas evaluate same tick": "COVERED test_v3.py::test_two_lambdas_same_tick_make_identical_decisions",
    "4.11 delivery ok but DB write fails": "COVERED outbox design (send only after commit); OWNER Person 3 wiring",
    "4.12 delivery fails after state write": "COVERED test_v3.py::test_outbox_retry_backoff_then_dead_letter",
    # 5. Alternatives and operation
    "5.1 no alternative exists": "COVERED test_v2.py::test_no_feasible_alternatives_makes_thresholds_cautious",
    "5.2 all alternatives cancelled": "HERE test_all_alternatives_cancelled_or_departed",
    "5.3 every alternative departed": "HERE test_all_alternatives_cancelled_or_departed",
    "5.4 reserved-only alternative": "COVERED test_v2.py::test_reserved_only_ranked_below_equal_unreserved_and_labelled",
    "5.5 alternative doesn't reach destination": "HERE test_alternative_without_destination_time_skipped",
    "5.6 alternative has no live update": "HERE test_alternative_without_live_data",
    "5.7 alternative with overnight wait": "HERE test_overnight_wait_penalised",
    "5.8 timetable provider unavailable": "COVERED test_v2.py::test_read_through_cache_rules",
    "5.9 stale cached schedule": "COVERED test_v2.py::test_read_through_cache_rules",
    "5.10 trip created twice": "COVERED test_v3.py::test_trip_fingerprint_is_idempotent",
    "5.11 passenger changes or deletes trip": "OWNER Person 3 (new trip_id -> fresh MonitorState; delete stops polling)",
    "5.12 replay restarted from saved state": "COVERED test_engine.py::test_replay_provider_state_round_trip",
}


def test_matrix_is_complete():
    assert len(MATRIX) == 53
    for k, v in MATRIX.items():
        assert v.split()[0] in ("COVERED", "HERE", "OWNER"), k
        if v.startswith("HERE"):
            assert v.split()[1] in globals(), f"{k}: missing {v}"


# 1.5
def test_retimed_train_is_rebased():
    o = obs("11111", 0, 20, sched_arr=SCHED + 30 * M)     # NTES now: scheduled 30 min later, 20 late
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), board("CNB", 0, [o]), LEG1,
               expected_sched=SCHED)
    assert h.points[-1].d == 50 and h.schedule_shift_min == 30   # 50 min after the TRIP's time
    ev = ENG.evaluate(trip(), h, None, T0)
    assert any(r.code == "RETIMED" for r in ev.reasons)


# 1.7
def test_malformed_board():
    assert not parse_station_board({"TrainsAtStation": "oops"}, "CNB", T0).ok
    assert not parse_station_board(["not", "a", "dict"], "CNB", T0).ok
    b = parse_station_board({"TrainsAtStation": [{"TrainNumber": ""}, "x", {"TrainNumber": "12345",
                                                  "DelayArr": "late-ish"}]}, "CNB", T0)
    assert b.ok and len(b.observations) == 1 and len(b.warnings) == 3


# 2.1
def test_listed_without_delay():
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), board("CNB", 0, [obs("11111", 0, None)]), LEG1)
    assert h.latest is not None and h.points == []
    ev = ENG.evaluate(trip(), h, None, T0)
    assert any(r.code == "LEG1_PRIOR" for r in ev.reasons)


# 2.2
def test_zero_delay():
    assert parse_delay_text("On Time") == (0.0, None)
    assert ENG.evaluate(trip(buffer_min=40), hist("11111", [(0, 0)]), None, T0).p_miss < 0.05


# 2.3
def test_running_early_is_bounded():
    p = project_leg1(hist("1", [(-20, -15), (-10, -15), (0, -15)]), "1", SCHED, T0)
    assert min(p.sample((i + .5) / 200) for i in range(200)) >= -10 - 1e-9


# 2.4
def test_jump_90():
    p = project_leg1(hist("1", [(-20, 5), (-15, 5), (-10, 5), (-5, 5), (0, 95)]), "1", SCHED, T0)
    assert p.mode >= 95


# 2.5
def test_improves_60_needs_confirmation():
    one = project_leg1(hist("1", [(-20, 70), (-15, 70), (-10, 70), (-5, 70), (0, 10)]), "1", SCHED, T0)
    assert one.mode >= 69
    three = project_leg1(hist("1", [(-25, 70), (-20, 70), (-15, 70), (-10, 10), (-5, 10), (0, 10)]), "1", SCHED, T0)
    assert three.mode < 40


# 2.9
def test_hours_without_updates():
    h = hist("1", [(-200, 10), (-195, 10), (-190, 10)])
    p = project_leg1(h, "1", SCHED, T0)
    assert p.trust == DataTrust.STALE and p.sigma > 30
    ev = ENG.evaluate(trip(buffer_min=30), h, None, T0)
    assert 0.2 < ev.p_miss < 0.9 and ev.data_trust == DataTrust.STALE


# 3.3
def test_leg2_more_delayed_helps_only_when_confirmed():
    sched2 = T0 + 150 * M
    once = project_leg2(hist("2", [(-15, 0), (-10, 0), (-5, 0), (0, 40)]), "2", sched2, T0)
    twice = project_leg2(hist("2", [(-15, 0), (-10, 0), (-5, 40), (0, 40)]), "2", sched2, T0)
    assert once.mode < 5 and twice.mode > 15


# 3.4
def test_leg2_recovery_believed_immediately():
    p = project_leg2(hist("2", [(-15, 40), (-10, 40), (-5, 40), (0, 10)]), "2", T0 + 150 * M, T0)
    assert p.mode <= 10


# 3.5
def test_one_platform_unknown():
    tm = TransferModel()
    both = tm.estimate("CNB", "1", "4")[1]
    one = tm.estimate("CNB", "1", None)[1]
    none_ = tm.estimate("CNB", None, None)[1]
    # Unknown platform = upper-quartile walk over the possibilities, never better than a known near platform.
    assert not one.platform_known and both.median_min <= one.median_min and both.median_min <= none_.median_min
    assert one.log_sd > both.log_sd


# 3.10
@pytest.mark.parametrize("buf", [0, -10])
def test_zero_or_negative_buffer_rejected(buf):
    with pytest.raises(ValueError):
        trip(buffer_min=buf).validate()


# 4.8
def test_diversion_is_surfaced_not_guessed():
    from backend.providers.ntes_parse import parse_exceptions
    rep = parse_exceptions("22222", T0, response={"Exceptions": [{"ExceptionDate": "20-Dec-2026",
                                                                  "ExceptionType": "DIVERTED"}]})
    assert rep.cancelled_on("2026-12-20") is None
    h2 = apply_exception_check(TrainHistory(train_no="22222", station_code="CNB"),
                               rep.cancelled_on("2026-12-20"), T0, rep.note_on("2026-12-20"))
    assert cancel_state(h2)[0] == CancelState.NONE
    ev = ENG.evaluate(trip(), None, h2, T0)
    assert any(r.code == "EXCEPTION_NOTE" and "DIVERTED" in r.text for r in ev.reasons)


# 5.x helpers
def _opt(no, dep, arr, **kw):
    return FallbackOption(train_no=no, sched_dep=T0 + dep * M, sched_arr_dest=T0 + arr * M, **kw)


def _rank(options, alt_h=None):
    tr = trip(buffer_min=20, leg2_sched_arr_dest=T0 + 300 * M)
    return ENG.rank_alternatives(tr, hist(tr.leg1_train, [(0, 40)]), None, T0, options, alt_h)


# 5.2 / 5.3
def test_all_alternatives_cancelled_or_departed():
    gone = ingest(TrainHistory(train_no="30002", station_code="CNB"),
                  board("CNB", 0, [obs("30002", 0, 0, has_departed=True)]), LEG2)
    plan, alts = _rank([_opt("30001", 230, 400, cancelled=True), _opt("30002", 240, 400)], {"30002": gone})
    assert alts == [] and plan is not None
    tr = trip(buffer_min=20, leg2_sched_arr_dest=T0 + 300 * M)
    r = evaluate_tick(ENG, AlertStateMachine(), tr, hist(tr.leg1_train, [(0, 40)]), None,
                      MonitorState(trip_id=tr.trip_id), T0, options=[_opt("30001", 230, 400, cancelled=True)])
    assert r.alternatives == [] and r.alert is not None and "Best option" not in r.alert.message


# 5.5
def test_alternative_without_destination_time_skipped():
    plan, alts = _rank([_opt("30003", 230, 0), _opt("30004", 240, 200)])   # no / impossible arrival
    assert alts == []


# 5.6
def test_alternative_without_live_data():
    plan, alts = _rank([_opt("30005", 230, 400, type_code="MEX")])
    assert alts[0].live_status.startswith("no live data yet")
    assert alts[0].live_trust in ("PRIOR", "AGING", "STALE")       # never FRESH without data


# 5.7
def test_overnight_wait_penalised():
    from backend.core.timeutil import ist_epoch
    base = ist_epoch("2026-12-20", "21:00")
    tr = trip(buffer_min=20, arr_in_min=0, leg1_sched_arr=base, leg2_sched_dep=base + 20 * 60,
              leg2_sched_arr_dest=base + 5 * 3600)
    day = FallbackOption(train_no="30006", sched_dep=base + 100 * 60, sched_arr_dest=base + 9 * 3600, type_code="MEX")
    night = FallbackOption(train_no="30007", sched_dep=base + 5 * 3600, sched_arr_dest=base + 8 * 3600 + 50 * 60,
                           type_code="MEX")
    from backend.core.models import DelayPoint
    h1 = hist(tr.leg1_train, [(0, 40)])
    h1.points = [DelayPoint(base, 40.0)]
    h1.latest.observed_at = h1.latest.received_at = base
    plan, alts = ENG.rank_alternatives(tr, h1, None, base, [day, night])
    n = next(o for o in alts if o.train_no == "30007")
    assert n.night_wait_min > 60 and alts[0].train_no == "30006"
