"""Warm-start dependency assembly. No credentials are embedded in the source."""
import os
from functools import lru_cache
import boto3
from backend.core.timetable_repo import DynamoTimetableRepo, JsonTimetableRepo
from backend.core.timetable_service import TimetableService, NTESRouteSource
from backend.db.trips_repo import TripsRepo
from backend.db.cache_repo import CacheRepo
from backend.db.state_repo import StateRepo


class SeedFallbackRepo(DynamoTimetableRepo):
    def __init__(self, table):
        super().__init__(table=table)
        self.seed = JsonTimetableRepo()

    def get_train(self, number):
        return super().get_train(number) or self.seed.get_train(number)

    def get_station_tier(self, station):
        return super().get_station_tier(station) or self.seed.get_station_tier(station)


@lru_cache(maxsize=1)
def dependencies():
    endpoint = os.getenv('AWS_ENDPOINT_URL') or None
    resource = boto3.resource('dynamodb', endpoint_url=endpoint)
    table = resource.Table(os.environ['TIMETABLE_TABLE'])
    mode = os.getenv('DATA_MODE', 'ntes')
    repo = SeedFallbackRepo(table)
    service = TimetableService(repo, [NTESRouteSource()] if mode == 'ntes' else [])
    return dict(trips=TripsRepo(resource.Table(os.environ['TRIPS_TABLE'])),
        state=StateRepo(resource.Table(os.environ['STATION_STATE_TABLE'])),
        cache=CacheRepo(table), timetable=service, seed=repo.seed,
        sns=boto3.client('sns', endpoint_url=endpoint))


@lru_cache(maxsize=1)
def provider():
    from backend.providers.factory import get_provider
    mode = os.getenv('DATA_MODE', 'ntes')
    if mode == 'ntes':
        from backend.providers.ntes_live import NTESConfig
        return get_provider('live', config=NTESConfig(
            timeout_sec=float(os.getenv('NTES_TIMEOUT', '10')),
            max_retries=int(os.getenv('NTES_RETRIES', '2')), min_interval_sec=1.2))
    if mode == 'replay':
        return get_provider('replay')
    raise RuntimeError(f'unsupported DATA_MODE: {mode}')
