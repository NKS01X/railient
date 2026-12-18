"""Person 1 <-> engine boundary, tested on Person 1's REAL data files
(tests/fixtures/person1/, copied unchanged from his zip) and his documented formats."""
import json
import os
from datetime import date, datetime, timedelta

import pytest

from backend.adapters.person1_bridge import (board_from_delay_readings, exception_check_from_result,
                                             fallbacks_from_candidates, iso_to_epoch, registry_with_tiers,
                                             schedule_from_train_meta)
from backend.core.alternatives import classify_boarding
from backend.core.config import EngineConfig
from backend.core.models import MonitorState, TrainHistory, Trip
from backend.core.observations import LEG1, LEG2, ingest
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import IST, ist_epoch
from backend.core.transfer import StationRegistry, TransferModel, default_registry
from backend.providers.ntes_client_board import NTESClientBoardProvider, snap_hours
from backend.timetable.schedule import resolve_connection

FX = os.path.join(os.path.dirname(__file__), "fixtures", "person1")
TRAINS = json.load(open(os.path.join(FX, "corridor_trains.json")))["trains"]
TIERS = json.load(open(os.path.join(FX, "station_tiers.json")))["stations"]
START = "2026-12-21"     # a Monday


def iso(d: str, hhmm: str, days=0):
    dt = datetime.fromisoformat(f"{d}T{hhmm}:00").replace(tzinfo=IST) + timedelta(days=days)
    return dt.isoformat()


# ------------------------------------------------------------------ timetable
def test_every_person1_train_converts_with_exact_times():
    midnight = ist_epoch(START, "00:00")
    for t in TRAINS:
        s = schedule_from_train_meta(t)
        assert s.validate() == [], t["train_no"]
        for raw in t["stops"]:
            if raw["arr_min"] is not None:
                assert s.arr_epoch(raw["station_code"], START) == midnight + raw["arr_min"] * 60, (t["train_no"], raw)
            if raw["dep_min"] is not None:
                assert s.dep_epoch(raw["station_code"], START) == midnight + raw["dep_min"] * 60, (t["train_no"], raw)


def test_weekday_pattern_respected():
    t = next(x for x in TRAINS if not all(x["runs_on"]))
    s = schedule_from_train_meta(t)
    for k in range(7):
        d = (date.fromisoformat(START) + timedelta(days=k))
        assert s.runs_on(d.isoformat()) == t["runs_on"][d.weekday()]


def test_resolve_connections_on_person1_corridor():
    scheds = [schedule_from_train_meta(t) for t in TRAINS]
    found = 0
    for a in scheds:
        for b in scheds:
            if a.number == b.number or a.runs_on(START) is False:
                continue
            try:
                opts = resolve_connection(a, b, START, max_gap_h=4)
            except Exception:
                continue
            for o in opts:
                found += 1
                assert 0 <= o.buffer_min <= 240
                assert o.leg2_sched_dep - o.leg1_sched_arr == o.buffer_min * 60
    assert found > 0


def test_train_type_labels_classified():
    cfg = EngineConfig()
    assert classify_boarding("SHATABDI", cfg) == "RESERVED_ONLY"
    assert classify_boarding("VB", cfg) == "RESERVED_ONLY"
    assert classify_boarding("RAJ", cfg) == "RESERVED_ONLY"
    assert classify_boarding("SF", cfg) == "UNRESERVED_LIKELY"
    assert classify_boarding("EXP", cfg) == "UNRESERVED_LIKELY"


# ------------------------------------------------------------------ station tiers
def test_station_tiers_feed_transfer_model():
    reg = registry_with_tiers(default_registry(), TIERS)
    tm = TransferModel(reg)
    cnb = next(t for t in TIERS if t["station_code"] == "CNB")
    _, unk = tm.estimate("CNB", None, None, "solo")
    assert unk.route == "station_estimate" and unk.median_min == pytest.approx(cnb["typical_transfer_min"])
    assert unk.p90_min < cnb["worst_case_transfer_min"] * 1.05          # worst ~ 95th percentile
    _, known = tm.estimate("CNB", "1", "2", "solo")
    assert known.median_min >= cnb["min_transfer_min"]                    # floor from his minimum
    _, lug = tm.estimate("CNB", None, None, "luggage")
    assert lug.median_min > unk.median_min
    assert reg.get("CNB").n_platforms == 10 and not reg.get("CNB").verified   # our platform data kept


# ------------------------------------------------------------------ delay readings
def reading(no, sched_arr=None, exp_arr=None, delay=None, status="OK", st="CNB", fetched=None, **kw):
    d = {"train_no": no, "station_code": st, "service_date": START, "sched_arr": sched_arr,
         "sched_dep": None, "exp_arr": exp_arr, "exp_dep": None, "delay_min": delay, "platform": "3",
         "status": status, "observed_at": None, "fetched_at": fetched or iso(START, "10:00"), "source": "ntes_live"}
    d.update(kw)
    return d


def test_empty_list_is_a_failed_poll_unless_success_is_known():
    assert not board_from_delay_readings([], "CNB", fetched_at=ist_epoch(START, "10:00")).ok
    assert board_from_delay_readings([], "CNB", fetched_at=ist_epoch(START, "10:00"), call_succeeded=True).ok


def test_reading_conversion_and_his_delay_bug_mitigated():
    # His parser turns "01:25" into delay_min=1; when sched/exp times exist we use them instead.
    b = board_from_delay_readings([reading("12004", iso(START, "11:00"), iso(START, "12:25"), delay=1)], "CNB")
    o = b.observations[0]
    assert b.ok and o.delay_arr_min == 85 and o.cancelled is None and o.has_arrived is None
    assert o.sched_arr == ist_epoch(START, "11:00") and o.received_at == ist_epoch(START, "10:00")
    assert any(w["code"] == "NO_CANCELLATION_INFO" for w in b.warnings)


def test_midnight_dating_repaired():
    # Board fetched 23:50; his provider dates a 00:30 train with the FETCH date (24 h early).
    r = reading("12560", iso(START, "00:30"), None, delay=10, fetched=iso(START, "23:50"))
    b = board_from_delay_readings([r], "CNB")
    o = b.observations[0]
    assert o.sched_arr == ist_epoch(START, "00:30") + 86400
    assert any(w["code"] == "DATE_REPAIRED" for w in b.warnings)


def test_bad_readings_are_warned_not_trusted():
    naive = reading("12004", "2026-12-21T11:00:00", None, delay=5)
    junk = reading("12005", iso(START, "11:00"), None, delay=3438)
    err = reading("12006", status="ERROR", detail="timeout")
    missing = reading("12007", iso(START, "11:00"), None, delay=None, status="MISSING")
    b = board_from_delay_readings([naive, junk, err, missing], "CNB")
    codes = [w["code"] for w in b.warnings]
    assert "BAD_TIMESTAMP" in codes and "JUNK_DELAY" in codes and "PROVIDER_ERROR" in codes
    byno = {o.train_no: o for o in b.observations}
    assert "12004" not in byno and byno["12005"].delay_arr_min is None and byno["12007"].delay_arr_min is None
    assert not board_from_delay_readings([err], "CNB").ok
    with pytest.raises(ValueError):
        iso_to_epoch("2026-12-21T11:00:00")


# ------------------------------------------------------------------ candidates & exceptions
def test_fallback_candidates_convert_and_rank():
    cands = [
        {"train_no": "12554", "name": "Vaishali SF", "train_type": "SF", "dep_at_src": iso(START, "13:10"),
         "arr_at_dst": iso(START, "15:00"), "wait_min": 40, "travel_min": 110, "runs_on_date": True,
         "rank": 1, "reason": "earliest"},
        {"train_no": "22436", "name": "Vande Bharat", "train_type": "VB", "dep_at_src": iso(START, "13:30"),
         "arr_at_dst": iso(START, "14:50"), "wait_min": 60, "travel_min": 80, "runs_on_date": True,
         "rank": 2, "reason": "fast"},
        {"train_no": "12876", "name": "Not today", "train_type": "SF", "dep_at_src": iso(START, "13:00"),
         "arr_at_dst": iso(START, "15:00"), "wait_min": 30, "travel_min": 120, "runs_on_date": False,
         "rank": 3, "reason": "x"},
    ]
    opts = fallbacks_from_candidates(cands)
    assert [o.train_no for o in opts] == ["12554", "22436"]
    assert opts[0].type_code == "SUF" and opts[1].type_code == "VNDB"


@pytest.mark.parametrize("res,expect", [
    ({"train_no": "1", "status": "ERROR", "outcome": "ERROR", "records": []}, (None, None)),
    ({"train_no": "1", "status": "OK", "outcome": "NONE", "records": []}, (False, None)),
    ({"train_no": "1", "status": "OK", "outcome": "FOUND",
      "records": [{"date": START, "type": "CANCELLED"}]}, (True, None)),
    ({"train_no": "1", "status": "OK", "outcome": "FOUND",
      "records": [{"date": "2026-12-25", "type": "CANCELLED"}]}, (False, None)),
])
def test_exception_results(res, expect):
    assert exception_check_from_result(res, START) == expect


def test_partial_or_diverted_is_unknown_with_note():
    c, note = exception_check_from_result({"train_no": "1", "status": "OK", "outcome": "FOUND",
                                           "records": [{"date": START, "type": "PARTIAL_CANCELLED"}]}, START)
    assert c is None and "PARTIAL_CANCELLED" in note


# ------------------------------------------------------------------ live provider on ntes-client
class FakeClient:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def station_live(self, code, hours):
        self.calls.append((code, hours))
        if self.exc:
            raise self.exc
        return self.resp


def test_ntes_client_provider_contract():
    sleeps = []
    clock = lambda: 1797000000          # frozen clock: back-to-back calls must be paced
    p = NTESClientBoardProvider(FakeClient({"TrainsAtStation": [
        {"TrainNumber": "12004", "STA": "11:00 21-Dec", "DelayArr": "01:25"}]}), clock=clock, sleeper=sleeps.append)
    b = p.station_board("CNB", 0, window_hours=3)
    assert b.ok and b.observations[0].delay_arr_min == 85 and p.client.calls == [("CNB", 4)]
    p.station_board("CNB", 0)
    assert sleeps                                        # paced between calls
    bad = NTESClientBoardProvider(FakeClient(exc=RuntimeError("timeout")), clock=clock, sleeper=sleeps.append)
    assert not bad.station_board("CNB", 0).ok           # never an empty "success"
    assert [snap_hours(h) for h in (1, 2, 3, 5, 12)] == [2, 2, 4, 8, 8]


# ------------------------------------------------------------------ end to end
def test_end_to_end_person1_data_through_engine():
    scheds = {t["train_no"]: schedule_from_train_meta(t) for t in TRAINS}
    pair = None
    for a in scheds.values():
        for b in scheds.values():
            if a.number != b.number and a.runs_on(START) is not False:
                try:
                    opts = resolve_connection(a, b, START, max_gap_h=3)
                except Exception:
                    continue
                pair = (a, b, opts[0])
                break
        if pair:
            break
    a, b, c = pair
    tr = Trip(trip_id="e2e", user_id="u", interchange=c.interchange, leg1_train=a.number,
              leg1_sched_arr=c.leg1_sched_arr, leg2_train=b.number, leg2_sched_dep=c.leg2_sched_dep,
              travel_date=START, leg2_start_date=c.leg2_start_date)
    tr.validate()
    eng = RiskEngine(stations=registry_with_tiers(default_registry(), TIERS))
    fetched = c.leg1_sched_arr - 60 * 60
    r = reading(a.number, datetime.fromtimestamp(c.leg1_sched_arr, IST).isoformat(),
                datetime.fromtimestamp(c.leg1_sched_arr + 20 * 60, IST).isoformat(), delay=20,
                st=c.interchange, fetched=datetime.fromtimestamp(fetched, IST).isoformat())
    board = board_from_delay_readings([r], c.interchange)
    h1 = ingest(TrainHistory(train_no=a.number, station_code=c.interchange), board, LEG1,
                expected_sched=tr.leg1_sched_arr)
    assert h1.last_outcome == "FOUND" and h1.points[-1].d == 20
    res = evaluate_tick(eng, AlertStateMachine(eng.cfg), tr, h1, None, MonitorState(trip_id="e2e"), fetched,
                        options=[])
    assert 0 <= res.evaluation.p_miss <= 1 and res.headline
    assert res.evaluation.transfer.route in ("station_estimate", "standard")
