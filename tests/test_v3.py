"""v3: outbox delivery, step-free/overrides, timeline, headline, validation, explanations."""
import pytest

from backend.core.models import (AlertKind, DataTrust, MonitorState, ObservationOutcome, StationBoard,
                                 TrainHistory, TripStatus, check_epoch_seconds, trip_fingerprint)
from backend.core.observations import LEG1, LEG2, ingest
from backend.core.outbox import (claim, due, expire, make_outbox_item, mark_failed, mark_sent,
                                 retraction_still_needed, supersede)
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick, headline
from backend.core.transfer import StationProfile, StationRegistry, TransferModel
from tests.helpers import M, T0, board, fake_eval, hist, obs, trip

SM = AlertStateMachine()


def _alert(p=0.9, kind_terminal=None, now_min=0, seq_state=None):
    st = seq_state or MonitorState(trip_id="t1")
    r = SM.step(trip(), st, fake_eval(p, now_min=now_min, terminal=kind_terminal), T0 + now_min * M)
    return r.alert, r.state


# ------------------------------------------------------------------ outbox
def test_outbox_retry_backoff_then_dead_letter():
    a, _ = _alert()
    i = make_outbox_item(a)
    assert [x.key for x in due([i], T0)] == ["t1#1"]
    for k in range(6):
        i = claim(i, T0)
        assert due([i], T0) == []                       # leased: nobody else sends it
        i = mark_failed(i, T0, "SNS throttled")
    assert i.status == "FAILED" and i.attempts == 6


def test_outbox_crash_while_sending_is_retried_after_lease():
    a, _ = _alert()
    i = claim(make_outbox_item(a), T0)
    assert due([i], T0 + 30) == [] and due([i], T0 + 61)[0].key == i.key
    assert mark_sent(i, T0 + 62).status == "SENT"


def test_outbox_supersede_and_expire():
    a1, st = _alert(0.3)                    # AT_RISK escalation needs 2 ticks: build them
    st = MonitorState(trip_id="t1")
    r1 = SM.step(trip(), st, fake_eval(0.9), T0)
    r2 = SM.step(trip(), r1.state, fake_eval(1.0, terminal="MISSED", leg2_confirmed=True), T0 + 5 * M)
    old, new = make_outbox_item(r1.alert), make_outbox_item(r2.alert)
    upd = supersede([old], new)
    assert upd[0].status == "SUPERSEDED"                   # risk note made pointless by MISSED
    crit = make_outbox_item(r2.alert)
    assert supersede([crit], make_outbox_item(r1.alert))[0].status == "PENDING"   # never drop MISSED
    assert expire([old], T0 + 31 * M)[0].status == "EXPIRED"
    assert expire([crit], T0 + 300 * M)[0].status == "PENDING"


def test_undelivered_cancel_and_its_retraction_cancel_out():
    tr = trip(arr_in_min=-10, buffer_min=40)
    st = MonitorState(trip_id=tr.trip_id)
    r1 = SM.step(tr, st, fake_eval(0.02, leg2_cancel="REPORTED", minutes_left=30), T0)
    r2 = SM.step(tr, r1.state, fake_eval(0.02, now_min=5, minutes_left=25), T0 + 5 * M)
    rep, ret = make_outbox_item(r1.alert), make_outbox_item(r2.alert)
    assert ret.kind == "CANCEL_RETRACTED"
    assert supersede([rep], ret)[0].status == "SUPERSEDED"
    assert not retraction_still_needed([rep], ret)
    assert retraction_still_needed([mark_sent(rep, T0)], ret)


def test_two_lambdas_same_tick_make_identical_decisions():
    eng = RiskEngine()
    tr = trip(buffer_min=20)
    h1 = hist(tr.leg1_train, [(0, 30)])
    st = MonitorState(trip_id=tr.trip_id)
    a = evaluate_tick(eng, SM, tr, h1, None, st, T0)
    b = evaluate_tick(RiskEngine(), AlertStateMachine(), tr, h1, None, st, T0)
    assert a.to_dict() == b.to_dict()
    assert a.alert.idempotency_key == b.alert.idempotency_key   # conditional write lets only one win


# ------------------------------------------------------------------ transfer
def _tm():
    reg = StationRegistry({"LKO": StationProfile(code="LKO", tier="NSG1", n_platforms=9,
                                                 walk_matrix_step_free={"1|5": 9.0}, has_lift=True)})
    return TransferModel(reg)


def test_step_free_route_used_for_wheelchair_and_lift_outage_override():
    tm = _tm()
    _, sf = tm.estimate("LKO", "1", "5", "wheelchair", now=T0)
    assert sf.route == "step_free" and sf.walk_min == 9.0
    tm.set_override("LKO", until=T0 + 3600, lift_available=False)
    _, out = tm.estimate("LKO", "1", "5", "wheelchair", now=T0)
    assert out.route == "standard" and out.median_min > sf.median_min and out.notes
    _, later = tm.estimate("LKO", "1", "5", "wheelchair", now=T0 + 7200)   # override expired
    assert later.route == "step_free"
    _, solo = tm.estimate("LKO", "1", "5", "solo", now=T0)
    assert solo.route == "standard"


def test_same_platform_still_includes_coach_and_boarding():
    _, e = TransferModel().estimate("CNB", "3", "3", "solo")
    assert e.median_min >= e.coach_min + e.boarding_min


def test_crowd_override():
    tm = _tm()
    base = tm.estimate("LKO", "1", "2", "solo", now=T0)[1].median_min
    tm.set_override("LKO", crowd_factor=1.8)
    assert tm.estimate("LKO", "1", "2", "solo", now=T0)[1].median_min > base


# ------------------------------------------------------------------ evaluation extras
def test_timeline_is_ordered_and_explanations_present():
    eng = RiskEngine()
    tr = trip(buffer_min=20)
    h1 = hist(tr.leg1_train, [(-30, 10), (-20, 14), (-10, 18), (0, 22)])
    ev = eng.evaluate(tr, h1, None, T0)
    t = ev.timeline
    assert t["leg1_arr_p10"] <= t["leg1_arr_p50"] <= t["leg1_arr_p90"]
    assert t["leg1_arr_p50"] < t["ready_p50"] <= t["ready_p90"]
    codes = {r.code: r.text for r in ev.reasons}
    assert "grew by 12 min" in codes["DELAY_CHANGE"]
    assert ev.model_status == "UNCALIBRATED" and "experimental" in ev.p_miss_label


@pytest.mark.parametrize("status,trust,expect", [
    (TripStatus.SAFE, DataTrust.FRESH, "looks safe"),
    (TripStatus.SAFE, DataTrust.STALE, "updates are old"),
    (TripStatus.AT_RISK, DataTrust.FRESH, "at risk"),
    (TripStatus.AT_RISK, DataTrust.STALE, "uncertain"),
    (TripStatus.CANCEL_REPORTED, DataTrust.FRESH, "not confirmed"),
])
def test_headline_shows_risk_and_confidence(status, trust, expect):
    assert expect in headline(status, trust)


def test_alert_text_labels_probability_as_estimate():
    r = SM.step(trip(), MonitorState(trip_id="t1"), fake_eval(0.9), T0)
    assert "Estimated chance" in r.alert.message and "experimental" in r.alert.message


# ------------------------------------------------------------------ validation
def test_milliseconds_rejected_everywhere():
    with pytest.raises(ValueError, match="MILLISECONDS"):
        check_epoch_seconds("x", T0 * 1000)
    with pytest.raises(ValueError, match="MILLISECONDS"):
        trip(leg1_sched_arr=T0 * 1000).validate()
    bad = obs("11111", 0, 5)
    bad.observed_at = bad.received_at = T0 * 1000
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), StationBoard("CNB", T0, True, [bad]), LEG1)
    assert h.last_outcome == "INVALID" and h.latest is None


def test_clock_skew_rejected():
    o = obs("11111", 0, 5)
    o.received_at = o.observed_at = T0 + 3 * 3600     # 3 h off from the poll time
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), StationBoard("CNB", T0, True, [o]), LEG1)
    assert h.last_outcome == "INVALID" and "skew" in h.last_outcome_detail


def test_outcomes_are_explicit():
    h = TrainHistory(train_no="11111", station_code="CNB")
    h = ingest(h, StationBoard("CNB", T0, False, error="timeout"), LEG1)
    assert h.last_outcome == ObservationOutcome.POLL_FAILED.value
    h = ingest(h, StationBoard("CNB", T0, True, []), LEG1)                       # empty but successful
    assert h.last_outcome == "NOT_LISTED" and h.last_poll_ok_at == T0
    h = ingest(h, StationBoard("LKO", T0, True, []), LEG1)
    assert h.last_outcome == "WRONG_STATION"
    yday = obs("11111", 0, 5, sched_arr=T0 - 20 * 3600)
    h = ingest(h, StationBoard("CNB", T0, True, [yday]), LEG1, expected_sched=T0 + 3600)
    assert h.last_outcome == "AMBIGUOUS_RUN"
    o = obs("11111", 0, 5)
    h = ingest(h, board("CNB", 0, [o]), LEG1)
    assert h.last_outcome == "FOUND"
    h = ingest(h, board("CNB", 0, [obs("11111", 0, 5)]), LEG1)
    assert h.last_outcome == "DUPLICATE" and len(h.points) == 1
    h = ingest(h, board("CNB", 0, [obs("11111", 0, 8)]), LEG1)
    assert h.last_outcome == "CORRECTED" and h.points[-1].d == 8 and len(h.points) == 1
    h = ingest(h, board("CNB", 1, [obs("11111", -5, 3)]), LEG1)
    assert h.last_outcome == "OUT_OF_ORDER"
    assert h.outcome_counts["FOUND"] == 1


def test_trip_fingerprint_is_idempotent():
    a = trip_fingerprint("u1", "11111", "22222", "2026-12-20", "CNB")
    assert a == trip_fingerprint("u1", "11111", "22222", "2026-12-20", "CNB")
    assert a != trip_fingerprint("u1", "11111", "22222", "2026-12-21", "CNB")


# ------------------------------------------------------------------ v3.1 parser hardening
from backend.providers.ntes_parse import parse_board_time, parse_station_board, warning_counts
from backend.core.timeutil import ist_epoch


@pytest.mark.parametrize("raw,err", [
    ({"message": "Service temporarily unavailable"}, "missing TrainsAtStation"),
    ({"TrainsAtStation": None}, "must be a list"),
    ({"TrainsAtStation": {"a": 1}}, "must be a list"),
    ("<html>", "unexpected"),
])
def test_unexpected_board_is_a_failed_poll_not_an_empty_board(raw, err):
    b = parse_station_board(raw, "CNB", T0)
    assert not b.ok and err in b.error
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), b, LEG1)
    assert h.last_outcome == "POLL_FAILED" and h.last_poll_ok_at is None


def test_explicit_empty_list_is_a_successful_empty_board():
    b = parse_station_board({"TrainsAtStation": []}, "CNB", T0)
    assert b.ok and b.observations == []


def test_unknown_cancel_flag_is_unknown_and_warned():
    b = parse_station_board({"TrainsAtStation": [
        {"TrainNumber": "12301", "STA": "10:00 20-Dec", "DelayArr": "00:05", "Cancel": "MAYBE"},
        {"TrainNumber": "12302", "STA": "11:00 20-Dec", "DelayArr": "00:05"}]}, "CNB", ist_epoch("2026-12-20", "09:00"))
    o1, o2 = b.observations
    assert o1.cancelled is None and o2.cancelled is None            # unknown, NOT False
    assert {"code": "UNREADABLE_CANCEL_FLAG", "train_no": "12301", "field": "Cancel", "value": "MAYBE"} in b.warnings
    assert warning_counts(b) == {"UNREADABLE_CANCEL_FLAG": 1}
    h = ingest(TrainHistory(train_no="12301", station_code="CNB"), b, LEG1)
    assert h.cancel_streak == 0                                      # unknown is not a cancellation either


def test_leap_day_board_time():
    ref = ist_epoch("2028-02-29", "08:00")                            # 2028 is a leap year
    assert parse_board_time("09:15 29-Feb", ref) == ist_epoch("2028-02-29", "09:15")
    ref2 = ist_epoch("2029-01-02", "08:00")                           # Feb-29 exists only in 2028 here
    assert parse_board_time("09:15 29-Feb", ref2) == ist_epoch("2028-02-29", "09:15")


def test_corrected_readings_keep_an_audit_trail():
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), board("CNB", 0, [obs("11111", 0, 5)]), LEG1)
    h = ingest(h, board("CNB", 0, [obs("11111", 0, 9)]), LEG1)
    assert h.last_outcome == "CORRECTED"
    c = h.corrections[-1]
    assert c["old"]["delay_arr_min"] == 5 and c["new"]["delay_arr_min"] == 9


def test_long_running_train_old_update_is_kept_but_stale():
    o = obs("11111", 0, 30)
    o.observed_at = T0 - 20 * 3600        # NTES last real update 20 h ago (long-distance train)
    h = ingest(TrainHistory(train_no="11111", station_code="CNB"), StationBoard("CNB", T0, True, [o]), LEG1)
    assert h.last_outcome == "FOUND"
    from backend.core.propagation import project_leg1
    assert project_leg1(h, "11111", T0 + 3600, T0).trust == DataTrust.STALE
