"""NTES transport shared by the scheduled worker and timetable cache."""

from datetime import date, datetime
from backend.core.models import StopReport, StationBoard, TrainObservation
from backend.core.types import TrainMeta, TrainStop
from backend.core.timeutil import IST
from backend.providers.ntes_client_board import NTESClientBoardProvider
from backend.providers.ntes_parse import parse_board_time, parse_delay_text
from backend.providers.ntes_schedule import schedule_from_ntes
from backend.providers.ntes_live import NTESLiveProvider


def schedule_record(client, number):
    s = schedule_from_ntes(client.schedule(number))
    if s.number != number or s.validate() or len(s.weekdays) != 7:
        raise ValueError("invalid schedule")
    return s.to_dict()


def train_meta(s):
    def minutes(code, method):
        epoch = method(code, "2000-01-01")
        if epoch is not None:
            return (epoch - int(datetime(2000, 1, 1, tzinfo=IST).timestamp())) // 60

    stops = tuple(
        TrainStop(
            x.code,
            x.seq,
            minutes(x.code, s.arr_epoch),
            minutes(x.code, s.dep_epoch),
            x.dep_day_offset if x.dep is not None else x.arr_day_offset,
        )
        for x in s.stops
    )
    return TrainMeta(s.number, s.name, s.type_code, tuple(s.weekdays), stops)


def run_board(raw, number, day, station, now):
    """Only completed stops supply ML anchors. Keep scheduled and observed times distinct."""
    if str(raw.get("TN")) != number or raw.get("STD") != date.fromisoformat(day).strftime("%d-%b-%Y"):
        raise ValueError("unexpected train run")
    board = StationBoard(station, now, True)
    reports = []
    for row in raw["STNS"]:
        code = row.get("SC")
        arr = parse_board_time(row.get("STA"), now)
        dep = parse_board_time(row.get("STD"), now)
        eta = parse_board_time(row.get("ETA"), arr or now)
        etd = parse_board_time(row.get("ETD"), dep or now)
        da = parse_delay_text(row.get("DARR"))[0]
        dd = parse_delay_text(row.get("DDEP"))[0]
        arrived = row.get("ISA") is True and eta is not None and eta <= now
        departed = row.get("ISD") is True and etd is not None and etd <= now
        if code == station:
            board.observations.append(
                TrainObservation(
                    number,
                    station,
                    now,
                    now,
                    source="ntes_run",
                    sched_arr=arr,
                    sched_dep=dep,
                    eta=eta,
                    etd=etd,
                    delay_arr_min=da,
                    delay_dep_min=dd,
                    has_arrived=True if arrived else None,
                    has_departed=True if departed else None,
                    actual_arr=eta if arrived else None,
                    actual_dep=etd if departed else None,
                    platform=row.get("PF") or None,
                )
            )
            break
        if code and arrived and arr and da is not None and abs(eta - arr - da * 60) <= 120:
            reports.append(StopReport(code, arr, eta, da, now, day))
    return board, reports[-4:] if board.observations else []


class Railway(NTESClientBoardProvider):
    def __init__(self, client=None):
        super().__init__(client)
        self.exception_source = NTESLiveProvider(ntes_client=self.client)

    def exceptions(self, number):
        self._pace()
        return self.exception_source.exceptions(number)

    def run(self, number, day, station, now):
        self._pace()
        raw = self.client.live_status(number, date.fromisoformat(day).strftime("%d-%b-%Y"))
        return run_board(raw, number, day, station, now)
