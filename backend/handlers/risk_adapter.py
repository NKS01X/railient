"""Map a stored journey to one domain tick. Persist memory with the trip CAS."""

from datetime import datetime
from backend.adapters.person1_bridge import (
    board_from_delay_readings,
    exception_check_from_result,
    fallbacks_from_candidates,
)
from backend.core.models import Trip, MonitorState, TrainHistory, Mobility, StationBoard, DataTrust
from backend.core.observations import LEG1, LEG2, ingest, apply_exception_check, ingest_stop_report
from backend.core.state_machine import AlertStateMachine, evaluate_tick
from backend.core.timeutil import IST
from backend.core.transfer import default_registry
from backend.predictors.runtime import engine_from_env
from backend.providers.ntes_parse import stop_report_from_live_status


class RiskNotReady(RuntimeError):
    """An injected evaluator may explicitly defer a tick."""


def evaluate(trip, observations, metadata, now):
    t = Trip(
        trip["id"],
        trip.get("owner", "legacy"),
        trip["interchange_code"],
        trip["leg1_no"],
        trip["sched_arr_1_epoch"],
        trip["leg2_no"],
        trip["sched_dep_2_epoch"],
        travel_date=trip["leg1_start_date"],
        leg2_start_date=trip["leg2_start_date"],
        leg2_sched_arr_dest=trip.get("leg2_sched_arr_epoch"),
        leg1_origin=trip.get("leg1_src_code", ""),
        leg2_destination=trip["leg2_dest_code"],
        mobility=Mobility(trip.get("transfer_pref", "solo")),
    )
    t.validate()
    engine, status = engine_from_env(default_registry())
    histories = []
    schedule = metadata.get("schedule")
    for role, number, day, expected, reading in zip(
        (LEG1, LEG2),
        (t.leg1_train, t.leg2_train),
        (t.travel_date, t.leg2_start_date),
        (t.leg1_sched_arr, t.leg2_sched_dep),
        observations,
        strict=True,
    ):
        prior = trip.get("histories", {}).get(role)
        h = TrainHistory.from_dict(prior) if prior else TrainHistory(number, t.interchange)
        raw = reading.get("raw")
        board = metadata.get("targeted", {}).get(number) or metadata.get("board")
        if not board or not board.for_train(number, expected):
            valid = (
                raw
                and not reading.get("source_error")
                and raw.get("service_date") == day
                and raw.get("observed_at")
                and reading.get("last_seen_at", now + 1) <= now
            )
            if valid:
                board = board_from_delay_readings([raw], t.interchange, now)
            elif not board:
                board = StationBoard(t.interchange, now, False, error="no usable reading")
        h = ingest(h, board, role, engine.cfg, expected_sched=expected)
        exc = metadata.get("exceptions", {}).get(number)
        if exc and exc.get("status") == "OK":
            flag, note = exception_check_from_result(
                exc, day, station_date=datetime.fromtimestamp(expected, IST).date().isoformat()
            )
            h = apply_exception_check(h, flag, now, note)
        if role == LEG1 and schedule and engine.predictor:
            for report in metadata.get("reports", []):
                h, _ = ingest_stop_report(h, report)
            live = metadata.get("live")
            if live and str(live.get("TrainNo") or number) == number:
                report = stop_report_from_live_status(live, schedule, day, now)
                if report and report.actual_arr <= now:
                    h, _ = ingest_stop_report(h, report)
        histories.append(h)
    state = MonitorState.from_dict(trip["monitor"]) if trip.get("monitor") else MonitorState(t.trip_id)
    options = None
    alt = {}
    if "candidates" in metadata:
        options = fallbacks_from_candidates(metadata["candidates"], engine.cfg)
        if metadata.get("board"):
            for opt in options:
                alt[opt.train_no] = ingest(
                    TrainHistory(opt.train_no, t.interchange),
                    metadata["board"],
                    LEG2,
                    engine.cfg,
                    expected_sched=opt.sched_dep,
                )
    tick = evaluate_tick(
        engine,
        AlertStateMachine(engine.cfg),
        t,
        *histories,
        state,
        now,
        options=options,
        alt_histories=alt,
        leg1_schedule=schedule,
    )
    ev = tick.evaluation
    st = tick.state
    public = {"CANCEL_REPORTED": "WATCH", "LIKELY_MISS": "AT_RISK"}.get(st.status.value, st.status.value)
    if public == "SAFE" and ev.data_trust == DataTrust.STALE:
        public = "STALE"
    result = dict(
        ev.to_dict(),
        state=public,
        domain_status=st.status.value,
        headline=tick.headline,
        closed=st.closed,
        ask_outcome=tick.ask_outcome,
        eta_1_epoch=ev.leg1.expected_time,
        tau_min=ev.transfer.median_min,
        alert=tick.alert.to_dict() if tick.alert else None,
        model_load_status=status.split(":")[0],
        consecutive_risk_ticks=st.pending_count if st.pending_dir > 0 else 0,
        consecutive_safe_ticks=st.pending_count if st.pending_dir < 0 else 0,
        monitor=st.to_dict(),
        histories=dict(zip((LEG1, LEG2), [h.to_dict() for h in histories])),
    )
    if options is not None:
        result["fallbacks"] = [o.to_dict() for o in tick.alternatives]
    return result
