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

    def schedule(self, number):
        from backend.providers.railway import schedule_record
        from backend.timetable.schedule import TrainSchedule
        from backend.db.cache_repo import CacheUnavailable

        if os.getenv("DATA_MODE", "ntes") != "ntes":
            return None
        try:
            data, _ = CacheRepo(self._table).read_through(
                "TRAIN#" + number, "SCHEDULE", 21600, lambda: schedule_record(provider().client, number)
            )
            return TrainSchedule.from_dict(data)
        except CacheUnavailable:
            return None

    def get_train(self, number):
        from backend.providers.railway import train_meta

        s = self.schedule(number)
        if s:
            return train_meta(s)
        return super().get_train(number) or self.seed.get_train(number)

    def runs_on(self, number, station, day):
        from datetime import timedelta
        from dataclasses import replace

        result = super().runs_on(number, station, day)
        s = self.schedule(number)
        if s and s.run_dates and s.stop_at(station):
            origin = day - timedelta(days=s.stop_at(station).dep_day_offset or 0)
            if s.runs_on(origin.isoformat()) is not True:
                return replace(result, runs=False, reason="origin date absent from live calendar")
        return result

    def get_station_tier(self, station):
        return super().get_station_tier(station) or self.seed.get_station_tier(station)


@lru_cache(maxsize=1)
def dependencies():
    endpoint = os.getenv("AWS_ENDPOINT_URL") or None
    resource = boto3.resource("dynamodb", endpoint_url=endpoint)
    table = resource.Table(os.environ["TIMETABLE_TABLE"])
    mode = os.getenv("DATA_MODE", "ntes")
    repo = SeedFallbackRepo(table)
    service = TimetableService(repo, [NTESRouteSource()] if mode == "ntes" else [])
    if mode == "ntes":
        # Keep stop and operating-day checks on the same DynamoDB source.
        service.stored_timetable = DynamoTimetableRepo(table=table)
    return dict(
        schedule=repo.schedule,
        trips=TripsRepo(resource.Table(os.environ["TRIPS_TABLE"])),
        state=StateRepo(resource.Table(os.environ["STATION_STATE_TABLE"])),
        cache=CacheRepo(table),
        timetable=service,
        seed=repo.seed,
        sns=boto3.client("sns", endpoint_url=endpoint),
    )


@lru_cache(maxsize=1)
def provider():
    from backend.providers.railway import Railway

    if os.getenv("DATA_MODE", "ntes") != "ntes":
        raise RuntimeError("scheduled polling requires live mode")
    return Railway()
