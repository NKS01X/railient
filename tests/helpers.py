"""Builders for compact, readable tests."""
from __future__ import annotations

from backend.core.config import EngineConfig
from backend.core.models import (CancelState, DataTrust, DelayPoint, LegEstimate, RiskEvaluation, StationBoard,
                                 TrainHistory, TrainObservation, TransferEstimate, Trip)

T0 = 1_797_000_000          # an arbitrary epoch (Dec 2026)
M = 60


def trip(buffer_min=30, arr_in_min=120, **kw) -> Trip:
    d = dict(trip_id="t1", user_id="u1", interchange="CNB",
             leg1_train="11111", leg1_sched_arr=T0 + arr_in_min * M,
             leg2_train="22222", leg2_sched_dep=T0 + (arr_in_min + buffer_min) * M,
             leg1_platform="1", leg2_platform="4")
    d.update(kw)
    return Trip.from_dict(d)


def hist(train, points, station="CNB", **latest_kw) -> TrainHistory:
    """points: [(minute_from_T0, delay_min), ...]. latest = last point's observation."""
    h = TrainHistory(train_no=train, station_code=station,
                     points=[DelayPoint(T0 + int(m * M), float(d)) for m, d in points])
    if points or latest_kw:
        last_m = points[-1][0] if points else latest_kw.pop("at_min", 0)
        obs = TrainObservation(train_no=train, station_code=station,
                               observed_at=T0 + int(last_m * M), received_at=T0 + int(last_m * M),
                               delay_arr_min=points[-1][1] if points else None,
                               delay_dep_min=points[-1][1] if points else None)
        for k, v in latest_kw.items():
            setattr(obs, k, v)
        h.latest = obs
        h.last_poll_ok_at = obs.received_at
    return h


def board(station, now_min, obs_list, ok=True) -> StationBoard:
    return StationBoard(station_code=station, fetched_at=T0 + int(now_min * M), ok=ok,
                        observations=obs_list)


def obs(train, at_min, delay=None, station="CNB", **kw) -> TrainObservation:
    o = TrainObservation(train_no=train, station_code=station, observed_at=T0 + int(at_min * M),
                         received_at=T0 + int(at_min * M), delay_arr_min=delay, delay_dep_min=delay)
    for k, v in kw.items():
        setattr(o, k, v)
    return o


def fake_eval(p, now_min=0, trust=DataTrust.FRESH, minutes_left=120.0, terminal=None,
              slack_p10=5.0, leg2_confirmed=False, leg1_cancel="NONE", leg2_cancel="NONE") -> RiskEvaluation:
    """A RiskEvaluation with chosen P(miss), for state-machine tests."""
    now = T0 + int(now_min * M)
    leg = lambda role: LegEstimate(train_no="x", role=role, trust=trust, age_min=1.0, n_points=3,
                                   reported_delay_min=5.0, projected_delay_min=5.0, sigma_min=3.0,
                                   p10_delay_min=2.0, p90_delay_min=9.0, trend_min_per_min=0.0,
                                   expected_time=now + int(minutes_left * M),
                                   confirmed=leg2_confirmed and role == "leg2")
    tr = TransferEstimate(median_min=8.0, p90_min=12.0, walk_min=5.0, coach_min=1.5, boarding_min=1.5,
                          mobility_factor=1.0, crowd_factor=1.0, platform_known=True,
                          from_platform="1", to_platform="4", log_sd=0.25)
    return RiskEvaluation(trip_id="t1", evaluated_at=now, p_miss=p, p_miss_se=0.01,
                          slack_expected_min=5.0, slack_median_min=5.0, slack_p10_min=slack_p10,
                          slack_p90_min=12.0, scheduled_buffer_min=30.0, leg1=leg("leg1"),
                          leg2=leg("leg2"), transfer=tr, data_trust=trust, terminal=terminal,
                          terminal_reason="test" if terminal else None, n_samples=2000,
                          leg1_cancel=CancelState(leg1_cancel), leg2_cancel=CancelState(leg2_cancel),
                          cancel_reason=None if leg1_cancel == leg2_cancel == "NONE" else "test cancel")
