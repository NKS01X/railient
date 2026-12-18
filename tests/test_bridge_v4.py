"""Bridge review items (v4): never crash, prefer timestamps, keep unknowns unknown,
overnight exception dates conservative, explicit station verification, and one
full Person-1-object -> history -> risk -> state-transition integration test."""
import pytest

from backend.adapters.person1_bridge import (board_from_delay_readings, exception_check_from_result,
                                             parse_delay_value, profile_from_tier, registry_with_tiers)
from backend.core.models import MonitorState, TrainHistory, Trip, TripStatus
from backend.core.observations import LEG1, ingest
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import ist_epoch
from backend.core.transfer import StationProfile, StationRegistry, TransferModel, verify_station
from backend.providers.ntes_parse import parse_exceptions
from tests.test_person1_bridge import START, TIERS, iso, reading


@pytest.mark.parametrize("v,expect,code", [
    ("00:05", 5, "DELAY_NOT_NUMERIC"), ("01:25", 85, "DELAY_NOT_NUMERIC"), ("57:18", None, "JUNK_DELAY"),
    ("On Time", 0, "DELAY_NOT_NUMERIC"), ("invalid", None, "UNREADABLE_DELAY"), (12, 12, None),
    (3438, None, "JUNK_DELAY"), (True, None, "DELAY_NOT_NUMERIC"), (None, None, None),
])
def test_delay_values_never_crash(v, expect, code):
    assert parse_delay_value(v) == (expect, code)


def test_string_delays_in_a_board_warn_and_continue():
    rs = [reading("12001", iso(START, "11:00"), None, delay="01:25"),
          reading("12002", iso(START, "11:00"), None, delay="57:18"),
          reading("12003", iso(START, "11:00"), None, delay="garbage"),
          reading("12004", iso(START, "11:00"), None, delay=object())]       # anything at all
    b = board_from_delay_readings(rs, "CNB")
    by = {o.train_no: o for o in b.observations}
    assert b.ok and by["12001"].delay_arr_min == 85 and by["12002"].delay_arr_min is None
    assert by["12003"].delay_arr_min is None
    codes = {w["code"] for w in b.warnings}
    assert {"DELAY_NOT_NUMERIC", "JUNK_DELAY", "UNREADABLE_DELAY"} <= codes


def test_timestamps_win_over_delay_min():
    b = board_from_delay_readings([reading("12001", iso(START, "11:00"), iso(START, "12:25"), delay=1)], "CNB")
    assert b.observations[0].delay_arr_min == 85


def test_delay_side_is_not_guessed():
    only_dep = reading("12001", None, None, delay=15, sched_dep=iso(START, "11:05"))
    both = reading("12002", iso(START, "11:00"), None, delay=15, sched_dep=iso(START, "11:05"))
    nosched = reading("12003", None, None, delay=15)
    b = board_from_delay_readings([only_dep, both, nosched], "CNB")
    by = {o.train_no: o for o in b.observations}
    assert by["12001"].delay_arr_min is None and by["12001"].delay_dep_min == 15
    assert by["12002"].delay_arr_min == 15 and by["12002"].delay_dep_min is None
    assert by["12003"].delay_arr_min is None and by["12003"].delay_dep_min is None
    codes = [w["code"] for w in b.warnings]
    assert "AMBIGUOUS_DELAY_SIDE" in codes and "DELAY_WITHOUT_SCHEDULE" in codes


def test_future_observation_time():
    near = reading("12001", iso(START, "11:00"), None, delay=5, observed_at=iso(START, "10:01"))   # +60 s
    far = reading("12002", iso(START, "11:00"), None, delay=5, observed_at=iso(START, "10:15"))    # +15 min
    b = board_from_delay_readings([near, far], "CNB")
    assert [o.train_no for o in b.observations] == ["12001"]
    assert b.observations[0].observed_at == ist_epoch(START, "10:00")
    codes = [w["code"] for w in b.warnings]
    assert "FUTURE_OBSERVATION_CLAMPED" in codes and "FUTURE_OBSERVATION_TIME" in codes


def test_overnight_exception_dates_are_conservative():
    nxt = "2026-12-22"
    res = lambda recs: {"train_no": "1", "status": "OK", "outcome": "FOUND", "records": recs}
    only_start = res([{"date": START, "type": "CANCELLED"}])
    both = res([{"date": START, "type": "CANCELLED"}, {"date": nxt, "type": "CANCELLED"}])
    assert exception_check_from_result(only_start, START)[0] is True               # same-day run
    c, note = exception_check_from_result(only_start, START, station_date=nxt)     # overnight run
    assert c is None and "unverified" in note
    assert exception_check_from_result(both, START, station_date=nxt)[0] is True
    rep = parse_exceptions("1", 0, response={"Exceptions": [{"ExceptionDate": "21-Dec-2026", "ExceptionType": "CANCELLED"}]})
    assert rep.cancelled_on(START) is True and rep.cancelled_on(START, station_date=nxt) is None


def test_station_tier_never_verifies_and_explicit_verification_works():
    reg = registry_with_tiers(StationRegistry({"CNB": StationProfile(code="CNB", verified=True)}), TIERS)
    assert not reg.get("CNB").verified                       # estimate can't keep/grant verification
    with pytest.raises(ValueError):
        verify_station(reg.get("CNB"), {"1|4": 7.5}, "estimate from map", "p1", "2026-12-19", 3)
    v = verify_station(reg.get("CNB"), {"1|4": 7.5, "1|8": 11.0}, "timed walk, 3 runs each",
                       "team", "2026-12-19", 6)
    assert v.verified and v.verification["pairs"] == ["1|4", "1|8"]
    assert TransferModel(StationRegistry({"CNB": v})).estimate("CNB", "1", "4")[1].layout_source == "measured"


def test_unknown_station_gets_conservative_default():
    _, e = TransferModel(registry_with_tiers(StationRegistry(), TIERS)).estimate("PNBE", None, None)
    _, known_tier = TransferModel(registry_with_tiers(StationRegistry(), TIERS)).estimate("CNB", None, None)
    assert e.layout_source == "default" and e.log_sd >= known_tier.log_sd


def test_person1_reading_to_state_transition():
    """Person 1 object -> bridge -> history -> risk -> AT_RISK transition with an alert."""
    sched = ist_epoch(START, "11:00")
    tr = Trip(trip_id="p1-int", user_id="u", interchange="CNB", leg1_train="12004", leg1_sched_arr=sched,
              leg2_train="12554", leg2_sched_dep=sched + 25 * 60, travel_date=START,
              leg1_platform="1", leg2_platform="2")
    eng, sm = RiskEngine(stations=registry_with_tiers(StationRegistry(), TIERS)), AlertStateMachine()
    h1 = TrainHistory(train_no="12004", station_code="CNB")
    st = MonitorState(trip_id=tr.trip_id)
    statuses, alerts = [], []
    for k, late in enumerate([5, 12, 18, 22]):
        fetched = iso(START, f"10:{k * 5:02d}")
        r = reading("12004", iso(START, "11:00"), None, delay=late, fetched=fetched, observed_at=fetched)
        board = board_from_delay_readings([r], "CNB")
        h1 = ingest(h1, board, LEG1, expected_sched=sched)
        assert h1.last_outcome == "FOUND"
        res = evaluate_tick(eng, sm, tr, h1, None, st, ist_epoch(START, f"10:{k * 5:02d}"))
        st = res.state
        statuses.append(st.status)
        if res.alert:
            alerts.append(res.alert.kind.value)
    assert statuses[0] == TripStatus.SAFE and statuses[-1] in (TripStatus.AT_RISK, TripStatus.LIKELY_MISS)
    assert alerts and alerts[0] == "RISK_ESCALATION"
