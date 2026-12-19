import json
from unittest.mock import Mock
import boto3
import pytest
from backend.core.timeutil import ist_epoch
from backend.core.timetable_repo import JsonTimetableRepo
from backend.db.state_repo import StateRepo
from backend.db.trips_repo import TripsRepo
from backend.handlers import trip_api
from backend.handlers.delivery import enqueue, deliver, retry_pending
from backend.handlers.poller_worker import run_cycle
from backend.handlers.risk_adapter import evaluate
from backend.providers.ntes_live import _parse_delay_int
from backend.providers.railway import Railway, run_board
from backend.providers.factory import get_provider

DAY = "2026-12-18"
NOW = ist_epoch(DAY, "08:30")
TRIP = dict(
    id="xyz",
    leg1_no="12004",
    leg2_no="13238",
    interchange_code="CNB",
    leg2_dest_code="BSB",
    leg1_start_date=DAY,
    leg2_start_date=DAY,
    sched_arr_1_epoch=ist_epoch(DAY, "11:23"),
    sched_dep_2_epoch=ist_epoch(DAY, "11:53"),
)
RAW = {
    "TN": "12004",
    "STD": "18-Dec-2026",
    "STNS": [
        dict(SC="ALJN", STA="07:45 18-Dec", ETA="08:15 18-Dec", ISA=True, DARR="00:30"),
        dict(SC="CNB", STA="11:23 18-Dec", ETA="11:58 18-Dec", ISA=False, DARR="00:35"),
    ],
}


def test_report_and_origin_guards():
    assert [_parse_delay_int(x) for x in ["01:25", "00:05"]] == [85, 5]
    with pytest.raises(ValueError):
        run_board(RAW, "12004", "2026-12-17", "CNB", NOW)
    _, reports = run_board(RAW, "12004", DAY, "CNB", NOW)
    assert len(reports) == 1 and reports[0].arrival_delay_min == 30
    assert not run_board(RAW, "12004", DAY, "CNB", NOW - 3600)[1]
    assert get_provider("replay").trip.interchange == "LKO"


def test_seasonal_hybrid(monkeypatch):
    pytest.importorskip("xgboost")
    from backend.timetable.schedule import Stop, TrainSchedule

    schedule = TrainSchedule(
        number="12004",
        type_code="SHT",
        stops=[Stop("ALJN", 1, 1, "07:45", "07:47"), Stop("CNB", 2, 1, "11:23", None)],
    )
    monkeypatch.setenv("FOG_SEASONAL_ML", "true")
    monkeypatch.setenv("FOG_PREDICTION_MODE", "hybrid")
    for month in range(1, 13):
        day = f"2026-{month:02d}-18"
        shift = ist_epoch(day, "08:30") - NOW
        trip = dict(
            TRIP,
            leg1_start_date=day,
            leg2_start_date=day,
            sched_arr_1_epoch=TRIP["sched_arr_1_epoch"] + shift,
            sched_dep_2_epoch=TRIP["sched_dep_2_epoch"] + shift,
        )
        from backend.core.models import StopReport

        report = StopReport("ALJN", ist_epoch(day, "07:45"), ist_epoch(day, "08:15"), 30, NOW + shift, day)
        meta = dict(schedule=schedule, reports=[report])
        result = evaluate(trip, [{}, {}], meta, NOW + shift)
        assert result["prediction"]["used"] == ("ml" if month >= 10 else "mathematical"), result["prediction"]
        assert evaluate(trip, [{}, {}], {}, NOW + shift)["prediction"]["used"] == "mathematical"


@pytest.fixture
def deps(monkeypatch):
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        db = boto3.resource("dynamodb", region_name="ap-south-1")

        def table(name, sort):
            keys = [dict(AttributeName="PK", KeyType="HASH")]
            attrs = [dict(AttributeName="PK", AttributeType="S")]
            args = {}
            if sort:
                keys.append(dict(AttributeName="SK", KeyType="RANGE"))
                attrs.append(dict(AttributeName="SK", AttributeType="S"))
            else:
                attrs.extend(
                    [
                        dict(AttributeName="GSI1PK", AttributeType="S"),
                        dict(AttributeName="GSI1SK", AttributeType="N"),
                    ]
                )
                args["GlobalSecondaryIndexes"] = [
                    dict(
                        IndexName="GSI1",
                        Projection=dict(ProjectionType="ALL"),
                        KeySchema=[
                            dict(AttributeName="GSI1PK", KeyType="HASH"),
                            dict(AttributeName="GSI1SK", KeyType="RANGE"),
                        ],
                    )
                ]
            return db.create_table(
                TableName=name,
                KeySchema=keys,
                AttributeDefinitions=attrs,
                BillingMode="PAY_PER_REQUEST",
                **args,
            )

        d = dict(
            trips=TripsRepo(table("trips", False)),
            state=StateRepo(table("state", True)),
            sns=Mock(),
            timetable=JsonTimetableRepo(),
        )
        monkeypatch.setattr(trip_api, "dependencies", lambda: d)
        yield d


def request(method, path, owner="a", body=None):
    auth = {"jwt": {"claims": {"iss": "test", "sub": owner}}}
    r = trip_api.handler(dict(httpMethod=method, path=path, requestContext={"authorizer": auth}, body=body))
    return r["statusCode"], json.loads(r["body"] or "null")


def test_request_to_tick_and_user_isolation(deps, monkeypatch):
    assert request("GET", "/trips", None)[0] == 401
    code, trip = request(
        "POST",
        "/trips",
        body=dict(
            date=DAY,
            leg1=dict(train_no="12560", src_code="NDLS", dst_code="CNB"),
            leg2=dict(train_no="13238", src_code="CNB", dst_code="BSB", date="2026-12-19"),
        ),
    )
    assert code == 201, trip
    path = "/trips/" + trip["id"]
    assert request("GET", path, "b")[0] == request("DELETE", path, "b")[0] == 404
    assert request("GET", "/trips", "b")[1]["trips"] == []
    source = Mock(spec=Railway)
    source.exceptions.return_value = None
    from backend.core.models import StationBoard

    now = trip["sched_arr_1_epoch"] - 3600
    source.station_board.return_value = StationBoard("CNB", now, False)
    source.run.side_effect = TimeoutError
    for i in range(2):
        stats = run_cycle(deps, source, now + i * 300, notifier=Mock())
        assert stats["evaluated"] == 1 and not stats["errors"]
    result = request("GET", path)[1]
    assert 0 <= result["last_risk_payload"]["p_miss"] <= 1
    assert result["alert_seq"] == 2 and "histories" not in result


def test_replay_isolated(deps, monkeypatch):
    monkeypatch.setenv("DATA_MODE", "replay")
    monkeypatch.setenv("ENABLE_DEMO_TICK", "true")
    for action in ["reset", "drop_pings", "change_platform", "delay_leg2", "advance", "cancel_leg2"]:
        status, data = request("POST", "/demo/tick", body=dict(action=action, platform="4"))
        assert status == 200, data
    assert data["state"]["status"] == "CANCELLED"
    assert request("POST", "/demo/tick", "b", dict(action="advance"))[1]["minute"] == 0
    assert not list(deps["trips"].active())
    deps["sns"].publish.assert_not_called()


def test_transaction_retry_and_duplicate(deps):
    repo = deps["trips"]
    trip = repo.create(TRIP)
    item = enqueue(trip, dict(state="AT_RISK"), NOW)
    assert repo.save_evaluation(trip, {}, terminal=True, notice=item)
    assert not repo.save_evaluation(trip, {}, terminal=True, notice=item)
    send = Mock(side_effect=[TimeoutError(), None])
    assert deliver(deps, item, NOW, send) == 0
    retry_pending(deps, NOW + 300, send)
    retry_pending(deps, NOW + 600, send)
    assert send.call_count == 2 and send.call_args_list[0] == send.call_args_list[1]


def test_outcome_uses_predeparture_forecast(deps, monkeypatch):
    from backend.calibration.connection_eval import score

    trip = deps["trips"].create(dict(TRIP, owner="jwt:test#a"))
    path = "/trips/" + trip["id"] + "/outcome"
    src = Mock(spec=Railway)
    src.exceptions.return_value = None
    src.station_board.return_value = run_board(RAW, "12004", DAY, "CNB", NOW)[0]
    src.run.side_effect = TimeoutError
    assert run_cycle(deps, src, NOW, notifier=Mock())["evaluated"] == 1
    assert run_cycle(deps, src, NOW, notifier=Mock())["evaluated"] == 0
    monkeypatch.setattr(trip_api, "time", Mock(time=lambda: NOW))
    assert request("POST", path, body={"missed": True})[0] == 409
    monkeypatch.setattr(trip_api, "time", Mock(time=lambda: trip["sched_dep_2_epoch"] + 1))
    assert request("POST", path, "b", {"missed": True})[0] == 404
    assert request("POST", path, body={"missed": "false"})[0] == 400
    status, answer = request("POST", path, body={"missed": False})
    assert status == 200 and score([answer])["n"] == 1
    assert answer["evaluated_at"] == NOW
    assert request("POST", path, body={"missed": False}) == (200, answer)
    assert request("POST", path, body={"missed": True})[0] == 409


def test_stop_monitoring_invalidates_pending_notice(deps):
    repo = deps["trips"]
    trip = repo.create(TRIP)
    notice = enqueue(trip, dict(state="WATCH"), NOW)
    assert repo.save_evaluation(trip, {}, notice=notice)
    assert repo.deactivate(trip["id"])
    send = Mock()
    retry_pending(deps, NOW + 300, send)
    send.assert_not_called()


def test_bearer_identity(monkeypatch):
    from backend.handlers.identity import owner_of
    import jwt
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    monkeypatch.setenv("FOG_OIDC_PUBLIC_KEY", public.decode())
    monkeypatch.setenv("FOG_OIDC_ISSUER", "https://issuer.test")
    monkeypatch.setenv("FOG_OIDC_AUDIENCE", "fog")

    def signed(**overrides):
        claims = dict(iss="https://issuer.test", sub="bob", aud="fog", exp=int(time.time()) + 60)
        token = jwt.encode({**claims, **overrides}, key, algorithm="RS256")
        return {"headers": {"Authorization": "Bearer " + token}}

    assert owner_of(signed()) == "jwt:https://issuer.test#bob"
    for bad in [dict(aud="other"), dict(iss="other"), dict(exp=0), dict(sub="")]:
        assert not owner_of(signed(**bad))
    assert not owner_of({"body": {"owner": "bob"}})


@pytest.mark.parametrize("delivered", [True, False])
def test_cancellation_and_restoration(deps, delivered, monkeypatch, tmp_path):
    from backend.calibration.delay_eval import load_boards
    from backend.core.models import StationBoard
    from backend.core.timetable_service import TimetableService
    from backend.core.types import ExceptionsResult, ExceptionRecord

    log = tmp_path / "observations.jsonl"
    monkeypatch.setenv("FOG_BOARD_LOG", str(log))
    deps["timetable"] = TimetableService(deps["timetable"], [])
    repo = deps["trips"]
    trip = repo.create(TRIP)
    src = Mock(spec=Railway)
    src.station_board.side_effect = lambda station, now, hours: StationBoard(station, now, True)
    src.run.side_effect = TimeoutError

    def check(no):
        records = (ExceptionRecord(no, DAY, "CANCELLED", "", None, None, None, DAY),) if no == "13238" else ()
        return ExceptionsResult(no, "OK", "FOUND" if records else "NONE", records, DAY)

    src.exceptions.side_effect = check
    notify = Mock(side_effect=None if delivered else TimeoutError)
    stats = run_cycle(deps, src, NOW, notifier=notify)
    assert stats["evaluated"] == 1 and stats["alerts"] == int(delivered)
    assert repo.get(trip["id"])["alert_state"] == "CANCELLED"
    src.exceptions.side_effect = lambda no: ExceptionsResult(no, "OK", "NONE", (), DAY)
    stats = run_cycle(deps, src, NOW + 300, notifier=notify)
    assert stats["evaluated"] == 1 and stats["alerts"] == int(delivered)
    assert notify.call_count == 1 + int(delivered)
    if delivered:
        assert notify.call_args.args[2]["alert"]["kind"] == "CANCEL_RETRACTED"
    assert len(load_boards(log.read_text().splitlines())) == 2
    assert trip["id"] not in log.read_text()


def test_exact_horizon_and_nearby_station_filter():
    from datetime import datetime
    from backend.core.timeutil import IST
    from backend.core.fallback_finder import FallbackFinder
    from backend.core.timetable_service import NTESRouteSource

    client = Mock()
    row = dict(
        TrainNumber="10001",
        FromStation="CNB",
        toStation="LKO",
        DayOfRun="Daily",
        DepTimeFrom="08:30",
        ArrTimeTo="10:30",
        TravelTime="02:00",
    )
    client.trains_between.return_value = {
        "Trains": [row, dict(row, toStation="BNZ"), dict(row, TrainNumber="10002", DepTimeFrom="08:31")]
    }
    now = datetime.fromtimestamp(NOW, IST)
    deps = NTESRouteSource(client).fetch_route("CNB", "LKO", now.date())
    assert len(deps) == 2
    tt = Mock()
    tt.get_exceptions.return_value = []
    tt.resolve_route.side_effect = lambda a, b, day: Mock(
        status="OK", departures=deps if day > now.date() else [], origin="lazy", exceptions_checked_at=None
    )
    assert [x.train_no for x in FallbackFinder(tt).find("CNB", "LKO", now, now.date())] == ["10001"]


def test_cached_schedule_calendar_and_outage(deps, monkeypatch):
    from backend.handlers import runtime
    from datetime import date

    client = Mock()
    client.schedule.return_value = dict(
        TrainNumber="12004",
        TrainName="Test",
        DaysOfRun="Daily",
        vStartDateList=["18-Dec-2026", "20-Dec-2026"],
        stations=[
            dict(StationCode="NDLS", STD="23:10", Day=1),
            dict(StationCode="CNB", STA="23:55", STD="00:05", Day=2),
            dict(StationCode="LKO", STA="02:10", Day=2),
        ],
    )
    monkeypatch.setattr(runtime, "provider", lambda: Mock(client=client))
    monkeypatch.setenv("DATA_MODE", "ntes")
    table = deps["state"].table
    repo = runtime.SeedFallbackRepo(table)
    assert repo.runs_on("12004", "CNB", date(2026, 12, 19)).runs
    assert not repo.runs_on("12004", "CNB", date(2026, 12, 20)).runs
    assert client.schedule.call_count == 1
    table.update_item(
        Key=dict(PK="TRAIN#12004", SK="SCHEDULE"),
        UpdateExpression="SET expires_at=:expired",
        ExpressionAttributeValues={":expired": 0},
    )
    client.schedule.side_effect = TimeoutError
    stop = repo.get_train("12004").stops[1]
    assert (stop.arr_min, stop.dep_min) == (1435, 1445)
    assert client.schedule.call_count == 2


def test_private_sns_suppresses_other_owners_and_existing_queue(deps):
    repo = deps["trips"]
    trip = repo.create(dict(TRIP, owner="jwt:test#other"))
    item = enqueue(trip, dict(state="AT_RISK"), NOW)
    assert repo.save_evaluation(trip, {}, notice=item)
    send = Mock()
    assert deliver(deps, item, NOW, send, test_owner="jwt:test#operator") == 0
    send.assert_not_called()
    assert not repo.table.get_item(Key={"PK": item["PK"]}).get("Item")

    trip = repo.create(dict(TRIP, owner="jwt:test#operator"))
    item = enqueue(trip, dict(state="AT_RISK"), NOW)
    assert repo.save_evaluation(trip, {}, notice=item)
    assert deliver(deps, item, NOW, send, test_owner="jwt:test#operator") == 1
    send.assert_called_once()


@pytest.mark.parametrize("number", ["12582", "12226"])
def test_live_stop_fallback(deps, number):
    from datetime import date
    from backend.core.types import TrainMeta, TrainStop
    from backend.handlers import runtime
    from backend.handlers.trip_service import InvalidTrip, resolve_leg

    table = deps["state"].table
    stored = TrainMeta(number, "Test", "EXP", (True,) * 7, (
        TrainStop("AAA", 1, None, 60, 0),
        TrainStop("BBB", 2, 120, None, 0),
    ))
    table.put_item(Item=dict(PK=f"TRAIN#{number}", SK="META", **stored.to_dict()))
    live = Mock()
    service = runtime.TimetableService(live)
    service.stored_timetable = runtime.DynamoTimetableRepo(table=table)
    leg = dict(train_no=number, src_code="AAA", dst_code="BBB")
    day = date(2026, 12, 19)
    live.get_train.return_value = TrainMeta(number, "Test", "EXP", (True,) * 7, ())
    assert resolve_leg(service, leg, day)["origin"] == day.isoformat()
    live.runs_on.assert_not_called()
    with pytest.raises(InvalidTrip, match="invalid stop order"):
        resolve_leg(service, dict(leg, dst_code="CCC"), day)
    live.get_train.return_value = stored
    live.runs_on.return_value.runs = False
    live.runs_on.return_value.reason = "no live service"
    with pytest.raises(InvalidTrip, match="no live service"):
        resolve_leg(service, leg, day)
