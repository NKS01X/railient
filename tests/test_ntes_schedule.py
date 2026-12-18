"""Tests for live NTES schedule + trains_between -> TrainSchedule / FallbackOption."""

from backend.core.models import TrainHistory
from backend.core.observations import LEG1, LEG2, ingest
from backend.core.risk_engine import RiskEngine
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import ist_epoch
from backend.providers.ntes_parse import parse_station_board
from backend.providers.ntes_schedule import (
    NTESClientScheduleFetcher,
    fallback_options_from_ntes,
    parse_days_of_run,
    schedule_from_ntes,
)
from backend.timetable.service import InMemoryStore, TimetableService
from tests.helpers import trip


def test_parse_days_of_run():
    assert parse_days_of_run("Daily") == [True] * 7
    assert parse_days_of_run("Mon,Tue,Wed,Fri,Sat") == [True, True, True, False, True, True, False]
    assert parse_days_of_run("") == []


def test_schedule_from_ntes_matches_real_shape():
    raw = {
        "TrainNumber": "20504",
        "TrainName": "DBRG RAJDHANI",
        "TrainType": "RAJ",
        "TrainTypeDesc": "RAJDHANI",
        "DaysOfRun": "Mon,Tue,Wed,Fri,Sat",
        "vStartDateList": ["18-Dec-2026", "19-Dec-2026", "21-Dec-2026"],
        "stations": [
            {
                "StationCode": "NDLS",
                "StationName": "NEW DELHI",
                "Sr": 1,
                "Day": 1,
                "STA": "",
                "STD": "11:25",
                "Halt": 0,
                "Distance": "0",
            },
            {
                "StationCode": "CNB",
                "StationName": "KANPUR CENTRAL",
                "Sr": 2,
                "Day": 1,
                "STA": "16:10",
                "STD": "16:15",
                "Halt": 5,
                "Distance": "440",
            },
            {
                "StationCode": "LKO",
                "StationName": "LUCKNOW JN",
                "Sr": 3,
                "Day": 1,
                "STA": "18:40",
                "STD": "18:50",
                "Halt": 10,
                "Distance": "512",
            },
        ],
    }
    sched = schedule_from_ntes(raw, fetched_at=1797600000)
    assert sched.number == "20504" and sched.type_code == "RAJ"
    assert sched.runs_on("2026-12-18") is True and sched.runs_on("2026-12-20") is False
    assert sched.validate() == []
    assert sched.arr_epoch("LKO", "2026-12-18") == ist_epoch("2026-12-18", "18:40")


def test_fallback_options_from_ntes_handles_overnight_and_day_filter():
    raw = {
        "Trains": [
            {
                "TrainNumber": "14006",
                "TrainName": "LICHCHIVI EXP",
                "TrainType": "MEX",
                "TrainTypeDesc": "Mail Express",
                "DayOfRun": "Daily",
                "DepTimeFrom": "22:30",
                "ArrTimeTo": "04:10",
                "TravelTime": "05:40",
                "toStation": "BSB",
            },
            {
                "TrainNumber": "12560",
                "TrainName": "SHIV GANGA",
                "TrainType": "SUF",
                "TrainTypeDesc": "Superfast",
                "DayOfRun": "Mon",
                "DepTimeFrom": "23:00",
                "ArrTimeTo": "03:00",
                "TravelTime": "04:00",
                "toStation": "BSB",
            },
        ]
    }
    # 2026-12-18 is a Friday -> 12560 (Mon only) is filtered out
    opts = fallback_options_from_ntes(raw, "2026-12-18", "BSB")
    assert [o.train_no for o in opts] == ["14006"]
    o = opts[0]
    assert o.sched_dep == ist_epoch("2026-12-18", "22:30")
    assert o.sched_arr_dest == ist_epoch("2026-12-19", "04:10")
    assert o.type_code == "MEX" and o.dest_code == "BSB"


def test_ntes_schedule_fetcher_with_timetable_service_and_alternatives():
    class FakeClient:
        def schedule(self, no):
            return {
                "TrainNumber": no,
                "TrainName": "TEST EXP",
                "TrainType": "SUF",
                "DaysOfRun": "Daily",
                "stations": [
                    {"StationCode": "NDLS", "Sr": 1, "Day": 1, "STA": "", "STD": "08:00"},
                    {"StationCode": "CNB", "Sr": 2, "Day": 1, "STA": "13:00", "STD": "13:05"},
                    {"StationCode": "BSB", "Sr": 3, "Day": 1, "STA": "19:00", "STD": ""},
                ],
            }

        def trains_between(self, src, dst):
            return {
                "Trains": [
                    {
                        "TrainNumber": "14006",
                        "TrainName": "ALT 1",
                        "TrainType": "MEX",
                        "DayOfRun": "Daily",
                        "DepTimeFrom": "15:00",
                        "TravelTime": "05:00",
                        "toStation": dst,
                    },
                    {
                        "TrainNumber": "22436",
                        "TrainName": "VANDE BHARAT",
                        "TrainType": "VNDB",
                        "DayOfRun": "Daily",
                        "DepTimeFrom": "16:00",
                        "TravelTime": "03:30",
                        "toStation": dst,
                    },
                ]
            }

    fetcher = NTESClientScheduleFetcher(client=FakeClient())
    svc = TimetableService(InMemoryStore(), fetcher)
    now = ist_epoch("2026-12-18", "12:00")
    res = svc.get_train("12560", now)
    assert res.origin == "ntes" and res.schedule.number == "12560"
    assert svc.get_train("12560", now + 60).origin == "cache"
    cands = fetcher.fallback_candidates("CNB", "BSB", "2026-12-18")
    assert [c.train_no for c in cands] == ["14006", "22436"]

    tr = trip(
        interchange="CNB",
        leg1_train="12560",
        leg2_train="12562",
        leg1_sched_arr=ist_epoch("2026-12-18", "13:00"),
        leg2_sched_dep=ist_epoch("2026-12-18", "13:30"),
        leg2_sched_arr_dest=ist_epoch("2026-12-18", "18:30"),
        travel_date="2026-12-18",
        leg2_start_date="2026-12-18",
    )
    tr.leg2_destination = "BSB"
    board = parse_station_board(
        {
            "TrainsAtStation": [
                {"TrainNumber": "12560", "STA": "13:00 18-Dec", "DelayArr": "01:10"},
                {"TrainNumber": "14006", "STD": "15:00 18-Dec", "DelayDep": "00:10"},
                {"TrainNumber": "22436", "STD": "16:00 18-Dec", "DelayDep": "On Time"},
            ]
        },
        "CNB",
        now,
    )
    h1 = ingest(
        TrainHistory("12560", "CNB"), board, LEG1, expected_sched=tr.leg1_sched_arr
    )
    alt_h = {
        c.train_no: ingest(TrainHistory(c.train_no, "CNB"), board, LEG2, expected_sched=c.sched_dep)
        for c in cands
    }
    tick = evaluate_tick(
        RiskEngine(),
        AlertStateMachine(),
        tr,
        h1,
        None,
        __import__("backend.core.models", fromlist=["MonitorState"]).MonitorState(tr.trip_id),
        now,
        options=cands,
        alt_histories=alt_h,
    )
    assert tick.alert is not None
    assert [a.train_no for a in tick.alternatives] == ["14006", "22436"]
    assert tick.alternatives[0].tier == "BEST" and "10 min late" in tick.alternatives[0].live_status
