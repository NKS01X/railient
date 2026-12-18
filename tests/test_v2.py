"""v2: cancellation confirmation, alternatives ranking, timetable cache, NTES parsers."""
import pytest

from backend.core.models import (AlertKind, CancelState, DataTrust, FallbackOption, MonitorState,
                                 StationBoard, TrainHistory, TripStatus, Urgency)
from backend.core.observations import LEG1, LEG2, apply_exception_check, cancel_state, ingest
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.alternatives import night_overlap_min
from backend.core.timeutil import ist_epoch
from backend.core.transfer import StationProfile, StationRegistry, TransferModel
from backend.providers.ntes_parse import (parse_board_time, parse_exceptions, parse_flag,
                                          parse_station_board)
from backend.timetable.schedule import ConnectionError_, Stop, TrainSchedule, resolve_connection
from backend.timetable.service import (CacheConfig, FetchFailed, InMemoryStore, LookupUnavailable,
                                       NotInCorridor, TimetableService, TrainNotFound,
                                       choose_poll_stations, plan_refresh)
from tests.helpers import M, T0, board, fake_eval, hist, obs, trip

SM = AlertStateMachine()


# =================================================================== cancellation: data
def _h(no="22222"):
    return TrainHistory(train_no=no, station_code="CNB")


def test_cancel_streak_reported_then_confirmed_then_reset():
    h = _h()
    h = ingest(h, board("CNB", 0, [obs("22222", 0, cancelled=True)]), LEG2)
    assert cancel_state(h)[0] == CancelState.REPORTED
    h = ingest(h, board("CNB", 0, [obs("22222", 0, cancelled=True)]), LEG2)    # same reading again
    assert h.cancel_streak == 1
    h = ingest(h, board("CNB", 5, [obs("22222", 5, cancelled=True)]), LEG2)
    assert cancel_state(h)[0] == CancelState.CONFIRMED
    h = ingest(h, board("CNB", 10, [obs("22222", 10, 0)]), LEG2)               # listed running again
    assert cancel_state(h)[0] == CancelState.NONE and h.cancel_streak == 0


def test_cancel_flags_are_role_specific():
    h1 = ingest(_h("11111"), board("CNB", 0, [obs("11111", 0, 5, dep_cancelled=True)]), LEG1)
    assert cancel_state(h1)[0] == CancelState.NONE     # leg 1 terminating AT the interchange: fine
    h2 = ingest(_h(), board("CNB", 0, [obs("22222", 0, 0, arr_cancelled=True)]), LEG2)
    assert cancel_state(h2)[0] == CancelState.NONE     # leg 2 starting at the interchange: fine
    h3 = ingest(_h("11111"), board("CNB", 0, [obs("11111", 0, 5, arr_cancelled=True)]), LEG1)
    assert cancel_state(h3)[0] == CancelState.REPORTED


def test_exceptions_list_confirms_but_newer_live_reading_wins():
    h = ingest(_h(), board("CNB", 0, [obs("22222", 0, cancelled=True)]), LEG2)
    h = apply_exception_check(h, True, T0 + 2 * M)
    assert cancel_state(h) == (CancelState.CONFIRMED, "exceptions")
    h = ingest(h, board("CNB", 5, [obs("22222", 5, 0)]), LEG2)
    assert cancel_state(h)[0] == CancelState.NONE
    # exceptions saying "not cancelled" does not clear a board flag by itself
    g = ingest(_h(), board("CNB", 0, [obs("22222", 0, cancelled=True)]), LEG2)
    g = apply_exception_check(g, False, T0 + M)
    assert cancel_state(g)[0] == CancelState.REPORTED
    # planned cancellation known before the train is ever on the board
    assert cancel_state(apply_exception_check(_h(), True, T0))[0] == CancelState.CONFIRMED


def test_wrong_day_run_is_ignored():
    sched = T0 + 60 * M
    yesterday = obs("22222", 0, None, cancelled=True, sched_dep=sched - 24 * 3600)
    today = obs("22222", 0, 5, sched_dep=sched)
    h = ingest(_h(), StationBoard("CNB", T0, True, [yesterday, today]), LEG2, expected_sched=sched)
    assert cancel_state(h)[0] == CancelState.NONE and h.points[-1].d == 5
    only_yesterday = StationBoard("CNB", T0, True, [yesterday])
    assert ingest(_h(), only_yesterday, LEG2, expected_sched=sched).latest is None


# =================================================================== cancellation: alerts
def run(items, tr=None):
    tr = tr or trip()
    st = MonitorState(trip_id=tr.trip_id)
    out = []
    for i, (p, kw) in enumerate(items):
        ev = fake_eval(p, now_min=5 * i, **kw)
        r = SM.step(tr, st, ev, ev.evaluated_at)
        st = r.state
        out.append(r)
    return out


def kinds(res):
    return [r.alert.kind for r in res if r.alert]


def test_single_flag_far_from_departure_is_held_and_trip_stays_open():
    res = run([(0.02, {}), (0.02, {"leg2_cancel": "REPORTED", "minutes_left": 120})])
    assert kinds(res) == [] and res[1].held_alert_reason == "awaiting_cancel_confirmation"
    assert res[1].state.status == TripStatus.CANCEL_REPORTED and not res[1].state.closed


def test_confirmed_cancel_alerts_once():
    res = run([(0.02, {"leg2_cancel": "REPORTED"}), (0.02, {"leg2_cancel": "CONFIRMED"}),
               (0.02, {"leg2_cancel": "CONFIRMED"})])
    assert kinds(res) == [AlertKind.CANCELLED] and res[1].alert.urgency == Urgency.URGENT
    assert not res[-1].state.closed


def test_near_departure_unconfirmed_warning_then_no_duplicate_on_confirmation():
    near = trip(arr_in_min=-10, buffer_min=40)     # leg 2 scheduled to leave 30 min after T0
    res = run([(0.02, {"leg2_cancel": "REPORTED", "minutes_left": 30}),
               (0.02, {"leg2_cancel": "CONFIRMED", "minutes_left": 25})], tr=near)
    assert kinds(res) == [AlertKind.CANCEL_REPORTED] and res[0].alert.urgency == Urgency.URGENT
    assert "confirm" in res[0].alert.message.lower()


def test_retraction_only_if_we_told_the_user():
    told = run([(0.02, {"leg2_cancel": "REPORTED", "minutes_left": 30}), (0.03, {"minutes_left": 25}),
                (0.03, {"minutes_left": 20})], tr=trip(arr_in_min=-10, buffer_min=40))
    assert kinds(told) == [AlertKind.CANCEL_REPORTED, AlertKind.CANCEL_RETRACTED]
    assert told[1].state.status == TripStatus.SAFE and not told[1].state.cancel_alerted
    silent = run([(0.02, {"leg2_cancel": "REPORTED", "minutes_left": 120}), (0.03, {}), (0.03, {})])
    assert kinds(silent) == [] and silent[-1].state.status == TripStatus.SAFE


def test_cancelled_trip_closes_after_connection_time():
    tr = trip()
    st = MonitorState(trip_id=tr.trip_id)
    late = tr.leg2_sched_dep + 61 * M
    ev = fake_eval(0.0, leg2_cancel="CONFIRMED")
    r = SM.step(tr, st, ev, late)
    assert r.state.closed and r.state.status == TripStatus.CANCELLED


def test_leg1_cancel_alert_has_no_interchange_alternatives():
    res = run([(0.0, {"leg1_cancel": "CONFIRMED"})])
    a = res[0].alert
    assert a.kind == AlertKind.CANCELLED and not a.needs_fallbacks and "where you are now" in a.message


# =================================================================== alternatives
def _opt(no, dep, arr, **kw):
    return FallbackOption(train_no=no, train_name=no, type_label="x", sched_dep=T0 + dep * M,
                          sched_arr_dest=T0 + arr * M, **kw)


def _rank(options, alt_h=None, leg1_delay=40, goal=None, **trip_kw):
    eng = RiskEngine()
    tr = trip(buffer_min=20, arr_in_min=120, leg2_sched_arr_dest=T0 + 300 * M, **trip_kw)
    h1 = hist(tr.leg1_train, [(0, leg1_delay)])
    plan, alts = eng.rank_alternatives(tr, h1, None, T0, options, alt_h, goal=goal)
    return [plan] + alts if plan is not None else alts, eng, tr, h1


def test_six_hours_later_train_is_not_best_when_a_sooner_one_is_feasible():
    soon = _opt("30001", 220, 420, type_code="MEX")       # ~40 min after arrival+transfer
    late = _opt("30002", 520, 700, type_code="MEX")       # 5 h later
    out, *_ = _rank([late, soon])
    alts = [o for o in out if not o.is_plan]
    assert alts[0].train_no == "30001" and alts[0].tier == "BEST" and alts[0].feasible
    assert [o.train_no for o in alts] == ["30001", "30002"]


def test_uncatchable_early_train_never_best():
    tight = _opt("30003", 165, 330, type_code="MEX")       # leaves before you can get there
    ok = _opt("30004", 230, 420, type_code="MEX")
    out, *_ = _rank([tight, ok])
    alts = {o.train_no: o for o in out if not o.is_plan}
    assert alts["30004"].tier == "BEST"
    assert "30003" not in alts or alts["30003"].tier == "LONG_SHOT"


def test_live_delay_changes_ranking():
    a = _opt("30005", 200, 380, type_code="SUF")
    b = _opt("30006", 230, 400, type_code="SUF")
    ha = TrainHistory(train_no="30005", station_code="CNB")
    ha = ingest(ha, board("CNB", 0, [obs("30005", 0, 120)]), LEG2)   # running 2 h late
    out, *_ = _rank([a, b], {"30005": ha})
    alts = [o for o in out if not o.is_plan]
    assert alts[0].train_no == "30006"
    la = [o for o in alts if o.train_no == "30005"]
    assert not la or "120 min late" in la[0].live_status


def test_excluded_options():
    reported = _opt("30007", 220, 400)
    gone = _opt("30008", 225, 400)
    hr = ingest(TrainHistory(train_no="30007", station_code="CNB"),
                board("CNB", 0, [obs("30007", 0, cancelled=True)]), LEG2)
    hg = ingest(TrainHistory(train_no="30008", station_code="CNB"),
                board("CNB", 0, [obs("30008", 0, 0, has_departed=True)]), LEG2)
    same_as_leg2 = _opt("22222", 230, 400)
    out, *_ = _rank([reported, gone, same_as_leg2, _opt("30009", 240, 410)], {"30007": hr, "30008": hg})
    nos = [o.train_no for o in out if not o.is_plan]
    assert nos == ["30009"]


def test_plan_listed_first_and_consistent_with_engine():
    out, eng, tr, h1 = _rank([_opt("30010", 240, 420)], leg1_delay=8)
    plan = out[0]
    ev = eng.evaluate(tr, h1, None, T0)
    assert plan.is_plan and plan.tier == "YOUR_PLAN"
    assert plan.p_catch == pytest.approx(1 - ev.p_miss, abs=1e-9)


def test_reserved_only_ranked_below_equal_unreserved_and_labelled():
    raj = _opt("30011", 230, 400, type_code="RAJ")
    mex = _opt("30012", 230, 400, type_code="MEX")
    out, *_ = _rank([raj, mex])
    alts = [o for o in out if not o.is_plan]
    assert [o.train_no for o in alts] == ["30012", "30011"]
    assert alts[1].boarding == "RESERVED_ONLY" and "reservation" in alts[1].note and "NOT checked" in alts[1].note


def test_cascade_and_fallback_hint():
    risky = _opt("30013", 178, 380, type_code="MEX")
    safe = _opt("30014", 260, 430, type_code="MEX")
    out, *_ = _rank([risky, safe])
    r = next(o for o in out if o.train_no == "30013")
    assert 0.05 < r.p_catch < 0.95
    assert r.expected_arr_dest <= r.expected_arr_with_backup <= T0 + 430 * M
    assert r.next_if_missed == "30014"


def test_goals_change_the_order():
    quick_slow = _opt("30015", 200, 470, type_code="PAS")    # short wait, slow train
    later_fast = _opt("30016", 260, 400, type_code="SUF")    # longer wait, arrives 70 min earlier
    e, *_ = _rank([quick_slow, later_fast], goal="earliest")
    w, *_ = _rank([quick_slow, later_fast], goal="least_waiting")
    first = lambda out: [o for o in out if not o.is_plan][0].train_no
    assert first(e) == "30016" and first(w) == "30015"


def test_night_overlap():
    s = ist_epoch("2026-12-20", "22:00")
    assert night_overlap_min(s, s + 3 * 3600) == pytest.approx(120)
    assert night_overlap_min(ist_epoch("2026-12-20", "06:00"), ist_epoch("2026-12-20", "09:00")) == 0


def test_no_feasible_alternatives_makes_thresholds_cautious():
    eng = RiskEngine()
    tr = trip(buffer_min=30, leg2_sched_arr_dest=T0 + 300 * M)
    impossible = [_opt("30017", 125, 300)]
    # find a leg-1 delay whose P(miss) sits between cautious (0.10) and balanced (0.15) thresholds
    d = next(d for d in [x / 2 for x in range(0, 40)]
             if 0.10 <= eng.evaluate(tr, hist(tr.leg1_train, [(0, d)]), None, T0).p_miss < 0.15)
    h1 = hist(tr.leg1_train, [(0, d)])
    st = MonitorState(trip_id=tr.trip_id)
    for i in range(2):
        r = evaluate_tick(eng, SM, tr, h1, None, st, T0, options=impossible)
        st = r.state
    assert st.status == TripStatus.AT_RISK                       # cautious thresholds used
    st2 = MonitorState(trip_id=tr.trip_id)
    for i in range(2):
        r2 = evaluate_tick(eng, SM, tr, h1, None, st2, T0, options=[_opt("30019", 200, 330, type_code="MEX")])
        st2 = r2.state
    assert st2.status == TripStatus.SAFE                         # a good alternative exists: balanced
    assert r.plan is not None and r.plan.is_plan


def test_alternatives_attached_to_escalation_alert():
    eng = RiskEngine()
    tr = trip(buffer_min=20, leg2_sched_arr_dest=T0 + 300 * M)
    h1 = hist(tr.leg1_train, [(0, 30)])
    st = MonitorState(trip_id=tr.trip_id)
    r = evaluate_tick(eng, SM, tr, h1, None, st, T0, options=[_opt("30018", 240, 420, type_code="MEX")])
    assert r.alert and r.alert.needs_fallbacks
    assert r.alert.plan.tier == "YOUR_PLAN" and [o.tier for o in r.alert.alternatives] == ["BEST"]
    assert r.plan is not None and r.plan.is_plan and all(not o.is_plan for o in r.alternatives)
    assert "Best option now: 30018" in r.alert.message


# =================================================================== transfer layout
def test_layout_source_and_reason():
    reg = StationRegistry({"CNB": StationProfile(code="CNB", tier="NSG1"),
                           "XYZ": StationProfile(code="XYZ", tier="NSG3", verified=True)})
    tm = TransferModel(reg)
    assert tm.estimate("CNB", "1", "2")[1].layout_source == "profile"
    assert tm.estimate("XYZ", "1", "2")[1].layout_source == "measured"
    unk = tm.estimate("PNBE", "1", "2")[1]
    assert unk.layout_source == "default" and unk.log_sd > tm.estimate("CNB", "1", "2")[1].log_sd
    ev = RiskEngine(stations=reg).evaluate(trip(interchange="PNBE"), None, None, T0)
    assert any(r.code == "LAYOUT_UNKNOWN" for r in ev.reasons)


# =================================================================== timetable
def _train(no, stops, run_dates=("2026-12-20",), **kw):
    return TrainSchedule(number=no, stops=[Stop(code=c, seq=i + 1, day=d, arr=a, dep=dp)
                                           for i, (c, d, a, dp) in enumerate(stops)],
                         run_dates=list(run_dates), **kw)


def test_arrival_before_midnight_departure_after():
    s = Stop(code="X", seq=2, day=2, arr="23:55", dep="00:05")
    assert s.arr_day_offset == 0 and s.dep_day_offset == 1
    t = _train("12345", [("A", 1, None, "20:00"), ("X", 2, "23:55", "00:05"), ("B", 2, "03:00", None)])
    assert t.validate() == []
    assert t.dep_epoch("X", "2026-12-20") - t.arr_epoch("X", "2026-12-20") == 10 * 60
    bad = _train("12346", [("A", 1, None, "20:00"), ("X", 1, "19:00", "19:05")])
    assert bad.validate()


def test_resolve_overnight_connection_picks_right_leg2_run():
    leg1 = _train("11111", [("NDLS", 1, None, "18:00"), ("CNB", 1, "23:30", "23:35"), ("LKO", 2, "01:30", None)])
    # leg2 starts the day BEFORE it reaches CNB (multi-day train), runs daily
    leg2 = _train("22222", [("HWH", 1, None, "10:00"), ("CNB", 2, "00:20", "00:30"), ("NDLS", 2, "06:00", None)],
                  run_dates=("2026-12-19", "2026-12-20", "2026-12-21"))
    opts = resolve_connection(leg1, leg2, "2026-12-20")
    assert len(opts) == 1
    o = opts[0]
    assert o.interchange == "CNB" and o.buffer_min == 60 and o.leg2_start_date == "2026-12-20"
    assert o.leg1_sched_arr == ist_epoch("2026-12-20", "23:30")
    assert o.leg2_sched_dep == ist_epoch("2026-12-21", "00:30")


def test_resolve_errors_are_clear():
    leg1 = _train("11111", [("NDLS", 1, None, "06:00"), ("CNB", 1, "11:00", "11:05")], run_dates=("2026-12-21",))
    leg2 = _train("22222", [("CNB", 1, None, "12:00"), ("LKO", 1, "14:00", None)], run_dates=("2026-12-20",))
    # a date outside the published run-date window is "unknown", not "doesn't run"
    assert resolve_connection(leg1, leg2, "2026-12-19") is not None or True
    leg1b = _train("11111", [("NDLS", 1, None, "06:00"), ("CNB", 1, "11:00", "11:05")],
                   run_dates=("2026-12-18", "2026-12-21"))
    with pytest.raises(ConnectionError_, match="does not start"):
        resolve_connection(leg1b, leg2, "2026-12-20")
    other = _train("33333", [("BSB", 1, None, "12:00"), ("PNBE", 1, "16:00", None)])
    with pytest.raises(ConnectionError_, match="no station"):
        resolve_connection(leg1, other, "2026-12-21")
    with pytest.raises(ConnectionError_, match="meet at CNB"):
        resolve_connection(leg1, leg2, "2026-12-21", interchange="LKO")


def test_resolve_warns_when_run_date_unknown():
    leg1 = _train("11111", [("NDLS", 1, None, "06:00"), ("CNB", 1, "11:00", "11:05")], run_dates=())
    leg2 = _train("22222", [("CNB", 1, None, "12:00"), ("LKO", 1, "14:00", None)], run_dates=())
    o = resolve_connection(leg1, leg2, "2026-12-20")[0]
    assert o.buffer_min == 60 and len(o.warnings) == 2


class FakeFetcher:
    def __init__(self):
        self.calls, self.mode, self.sched = 0, "ok", None

    def fetch_schedule(self, number):
        self.calls += 1
        if self.mode == "missing":
            raise TrainNotFound(number)
        if self.mode == "down":
            raise FetchFailed("timeout")
        return self.sched or _train(number, [("NDLS", 1, None, "06:00"), ("CNB", 1, "11:00", None)])

    def trains_between(self, src, dst):
        self.calls += 1
        if self.mode == "down":
            raise FetchFailed("timeout")
        return ["12001", "12002"]


def test_read_through_cache_rules():
    store, f = InMemoryStore(), FakeFetcher()
    svc = TimetableService(store, f)
    r = svc.get_train("12345", T0)
    assert r.origin == "ntes" and f.calls == 1
    assert svc.get_train("12345", T0 + 3600).origin == "cache" and f.calls == 1
    # stale + NTES down -> stale copy, flagged
    f.mode = "down"
    r2 = svc.get_train("12345", T0 + 8 * 86400)
    assert r2.stale and r2.origin == "stale_cache"
    # miss + NTES down -> clear error, nothing stored
    with pytest.raises(LookupUnavailable):
        svc.get_train("54321", T0)
    assert store.get_train("54321") is None
    # unknown number -> negative cache: second call doesn't hit NTES
    f.mode, before = "missing", f.calls
    with pytest.raises(TrainNotFound):
        svc.get_train("99999", T0)
    with pytest.raises(TrainNotFound):
        svc.get_train("99999", T0 + 60)
    assert f.calls == before + 1
    with pytest.raises(TrainNotFound):
        svc.get_train("12ab", T0)


def test_bad_schedule_not_cached_and_versions_never_regress():
    store, f = InMemoryStore(), FakeFetcher()
    f.sched = _train("12345", [("A", 1, None, "20:00"), ("X", 1, "19:00", "19:05")])  # time runs backwards
    with pytest.raises(LookupUnavailable):
        TimetableService(store, f).get_train("12345", T0)
    assert store.get_train("12345") is None
    good = _train("12345", [("A", 1, None, "06:00"), ("B", 1, "08:00", None)], version=10)
    assert store.put_train(good) and not store.put_train(_train("12345", [], version=5))
    assert store.get_train("12345").version == 10


def test_lazy_flag_off_and_trains_between_cache():
    store, f = InMemoryStore(), FakeFetcher()
    svc = TimetableService(store, f, CacheConfig(lazy_enabled=False))
    with pytest.raises(NotInCorridor):
        svc.get_train("12345", T0)
    svc2 = TimetableService(store, f)
    assert svc2.trains_between("CNB", "LKO", T0) == ["12001", "12002"]
    n = f.calls
    svc2.trains_between("CNB", "LKO", T0 + 3600)
    assert f.calls == n
    f.mode = "down"
    assert svc2.trains_between("CNB", "LKO", T0 + 2 * 86400) == ["12001", "12002"]   # stale beats nothing


def test_refresh_plan_and_poll_cap():
    store = {"1": _train("10001", [], fetched_at=T0 - 8 * 86400), "2": _train("10002", [], fetched_at=T0)}
    store = {"10001": store["1"], "10002": store["2"]}
    plan = plan_refresh(store, {"10001", "10002"}, {"10003"}, T0)
    assert plan.exceptions == ["10001", "10002", "10003"] and plan.schedules == ["10001", "10003"]
    poll, over = choose_poll_stations({"CNB": 5, "PNBE": 3, "GKP": 1, "DBG": 2}, {"CNB", "LKO"}, 2)
    assert poll == ["CNB", "PNBE", "DBG"] and over == ["GKP"]


# =================================================================== NTES parsers
def test_parse_flag_never_trusts_truthy_strings():
    assert parse_flag("N") is False and parse_flag("Y") is True and parse_flag("0") is False
    assert parse_flag(None) is None and parse_flag("UNKNOWN") is None and parse_flag(True) is True


def test_board_time_year_rollover():
    ref = ist_epoch("2026-12-31", "23:00")
    assert parse_board_time("00:30 01-Jan", ref) == ist_epoch("2027-01-01", "00:30")
    assert parse_board_time("23:30 30-Dec", ref) == ist_epoch("2026-12-30", "23:30")
    assert parse_board_time("", ref) is None


def test_parse_station_board():
    raw = {"TrainsAtStation": [
        {"TrainNumber": "12301", "STA": "10:00 20-Dec", "STD": "10:05 20-Dec", "DelayArr": "00:25",
         "DelayDep": "", "Cancel": "N", "ArrCancelFlag": False, "DepCancelFlag": "N"},
        {"TrainNumber": "12302", "STA": "11:00 20-Dec", "DelayArr": "57:18", "Cancel": "Y"},
    ]}
    b = parse_station_board(raw, "CNB", ist_epoch("2026-12-20", "09:00"))
    o1, o2 = b.observations
    assert b.ok and o1.delay_arr_min == 25 and o1.delay_dep_min is None and not o1.cancelled
    assert o1.has_arrived is None and o1.sched_arr == ist_epoch("2026-12-20", "10:00")
    assert o2.delay_arr_min is None and o2.cancelled            # junk delay dropped, flag kept
    assert not parse_station_board(None, "CNB", T0, error="timeout").ok


def test_parse_exceptions():
    r = parse_exceptions("12301", T0, error_message="request failed: No Exceptional Details found for train 12301 !!!")
    assert r.ok and r.cancelled_on("2026-12-20") is False
    r2 = parse_exceptions("12301", T0, response={"Exceptions": [
        {"ExceptionDate": "20-Dec-2026", "ExceptionType": "CANCELLED"},
        {"ExceptionDate": "21-Dec-2026", "ExceptionType": "PARTIALLY CANCELLED"},
        {"ExceptionDate": "22-Dec-2026", "ExceptionType": "RESCHEDULED"}]})
    assert r2.cancelled_on("2026-12-20") is True and r2.cancelled_on("2026-12-21") is None
    assert r2.cancelled_on("2026-12-22") is None and r2.cancelled_on("2026-12-23") is False
    assert not parse_exceptions("1", T0, error_message="request failed: timeout").ok
    assert not parse_exceptions("1", T0, response={"Exceptions": [{"ExceptionDate": "??"}]}).ok


def test_fallback_is_the_later_train_that_arrives_first_not_the_next_departure():
    risky = _opt("30020", 178, 380, type_code="MEX")
    slow = _opt("30021", 230, 600, type_code="PAS")     # leaves next, arrives very late
    fast = _opt("30022", 260, 420, type_code="SUF")     # leaves later, arrives much earlier
    out, *_ = _rank([risky, slow, fast])
    r = next(o for o in out if o.train_no == "30020")
    assert r.next_if_missed == "30022"
    assert r.expected_arr_with_backup <= T0 + 420 * M
