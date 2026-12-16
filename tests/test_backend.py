from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from botocore.exceptions import ClientError
import pytest
from backend.db.serializer import encode, decode
from backend.db.cache_repo import CacheRepo, CacheUnavailable
from backend.db.state_repo import StateRepo
from backend.db.trips_repo import TripsRepo
from backend.core.timetable_repo import JsonTimetableRepo
from backend.handlers.trip_service import build_trip, InvalidTrip, IST
from backend.handlers.poller_worker import board_window, normalize, run_cycle
from backend.handlers.risk_adapter import RiskNotReady


class MemoryTable:
    def __init__(self):
        self.items = {}

    def get_item(self, Key, **kwargs):
        return {'Item': self.items.get(tuple(Key.values()))}

    def put_item(self, Item, **kwargs):
        self.items[(Item['PK'], Item['SK'])] = Item


def test_decimal_roundtrip():
    assert encode({'x': [1.5]}) == {'x': [Decimal('1.5')]}
    assert decode(encode({'x': [1.5, 2]})) == {'x': [1.5, 2]}
    with pytest.raises(ValueError):
        encode(float('nan'))


def test_cache_hit_and_stale_fallback():
    table = MemoryTable()
    cache = CacheRepo(table, clock=lambda: 100)
    fetch = Mock(return_value=['a'])
    assert cache.read_through('A', 'B', 10, fetch) == (['a'], 'miss_live')
    assert cache.read_through('A', 'B', 10, fetch) == (['a'], 'hit')
    assert fetch.call_count == 1
    expired = CacheRepo(table, clock=lambda: 111)
    fetch.side_effect = RuntimeError('offline')
    assert expired.read_through('A', 'B', 10, fetch) == (['a'], 'stale_fallback')
    with pytest.raises(CacheUnavailable):
        expired.read_through('C', 'D', 10, fetch)


def test_failed_or_old_observation_preserves_history():
    state = StateRepo(MemoryTable())
    for i in range(8):
        state.record('CNB', '12345', '2026-12-18', {'last_seen_at': i, 'delay_min': i})
    old = state.observation('CNB', '12345', '2026-12-18')
    assert len(old['history']) == 6
    assert state.record('CNB', '12345', '2026-12-18', {'source_error': 'offline'}) == old
    assert state.record('CNB', '12345', '2026-12-18', {'last_seen_at': 2, 'delay_min': 50}) == old
    assert not state.observation('CNB', '12345', '2026-12-19')


def test_trip_validation_overnight():
    body = {'date': '2026-12-18', 'leg1': {'train_no': '12560', 'src_code': 'NDLS', 'dst_code': 'CNB'},
            'leg2': {'train_no': '13238', 'src_code': 'CNB', 'dst_code': 'BSB', 'date': '2026-12-19'}}
    # Find a date where both seed services run; this test isolates day arithmetic from weekday flags.
    seed = JsonTimetableRepo()
    repo = SimpleNamespace(get_train=seed.get_train, runs_on=lambda *args: SimpleNamespace(runs=True))
    trip = build_trip(repo, body)
    assert trip['leg1_start_date'] == '2026-12-18'
    assert trip['leg2_start_date'] == '2026-12-18'
    assert datetime.fromtimestamp(trip['sched_arr_1_epoch'], IST).isoformat().startswith('2026-12-19T01:05')
    assert trip['sched_dep_2_epoch'] > trip['sched_arr_1_epoch']
    body['leg2']['src_code'] = 'LKO'
    with pytest.raises(InvalidTrip):
        build_trip(repo, body)


def test_active_pagination_and_conditional_conflict():
    table = Mock()
    table.query.side_effect = [{'Items': [{'id': 'a'}], 'LastEvaluatedKey': {'PK': 'A'}}, {'Items': [{'id': 'b'}]}]
    repo = TripsRepo(table)
    assert [t['id'] for t in repo.active()] == ['a', 'b']
    assert table.query.call_args.kwargs['ExclusiveStartKey'] == {'PK': 'A'}
    table.update_item.side_effect = ClientError({'Error': {'Code': 'ConditionalCheckFailedException', 'Message': 'conflict'}}, 'UpdateItem')
    assert not repo.save_evaluation({'PK': 'A', 'alert_seq': 1}, {'alert_state': 'WATCH'})


@pytest.mark.parametrize('seconds,expected', [(0, 2), (7200, 2), (7201, 4), (14401, 8), (99999, 8)])
def test_board_windows(seconds, expected):
    assert board_window(seconds) == expected


def test_missing_timestamp_does_not_manufacture_freshness():
    assert normalize(SimpleNamespace(status='OK', observed_at=None, detail=None))['source_error']


def fake_trip(ident='a', station='CNB'):
    return {'id': ident, 'PK': f'TRIP#{ident}', 'alert_seq': 0, 'alert_state': 'SAFE',
        'interchange_code': station, 'sched_arr_1_epoch': 1000, 'sched_dep_2_epoch': 2000,
        'leg1_no': '1', 'leg2_no': '2', 'leg1_start_date': '2026-12-18', 'leg2_start_date': '2026-12-18'}


def test_near_poll_grouping_and_conditional_notification():
    trips = Mock()
    trips.active.return_value = [fake_trip(), fake_trip('b')]
    trips.save_evaluation.side_effect = [True, False]
    source = Mock()
    source.get_station_board.return_value = []
    source.get_delay.return_value = SimpleNamespace(status='MISSING', observed_at=None, detail='no ping')
    source.exceptions.return_value = None
    notify = Mock()
    deps = {'trips': trips, 'state': StateRepo(MemoryTable()), 'sns': Mock()}
    result = run_cycle(deps, source, 500, risk=lambda *args: {'state': 'WATCH', 'p_miss': .4}, notifier=notify)
    assert source.get_station_board.call_count == 1
    assert source.get_delay.call_count == 2
    assert notify.call_count == 1
    assert result['alerts'] == result['evaluated'] == 1


def test_missing_risk_engine_never_sends_alert():
    trips, source, notify = Mock(), Mock(), Mock()
    trips.active.return_value = [fake_trip()]
    source.get_station_board.return_value = []
    source.get_delay.return_value = SimpleNamespace(status='MISSING', observed_at=None, detail='offline')
    source.exceptions.return_value = None
    def absent(*args):
        raise RiskNotReady('not installed')
    stats = run_cycle({'trips': trips, 'state': StateRepo(MemoryTable()), 'sns': Mock()}, source, 500, risk=absent, notifier=notify)
    assert stats['risk_not_ready'] == 1
    notify.assert_not_called()
    trips.save_evaluation.assert_not_called()
