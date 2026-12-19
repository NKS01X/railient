"""Coalesce station polls, preserve good observations and persist evaluated trips."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import logging
import os
import time
from .runtime import dependencies, provider
from .notifications import publish
from .risk_adapter import evaluate, RiskNotReady
from backend.core.fallback_finder import FallbackFinder
from backend.calibration.capture import record_board
from backend.db.trips_repo import TripsRepo

LOG = logging.getLogger(__name__)
TERMINAL = {"MISSED", "CANCELLED"}


def board_window(seconds):
    return next((h for h in (2, 4, 8) if seconds <= h * 3600), 8)


def normalize(reading):
    # Legacy readings expose a single delay.
    if reading.status != "OK" or not reading.observed_at:
        return {"source_error": reading.detail or reading.status}
    try:
        timestamp = datetime.fromisoformat(reading.observed_at.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            raise ValueError("timestamp has no timezone")
        stamp = int(timestamp.timestamp())
    except (ValueError, TypeError):
        return {"source_error": "invalid observed_at"}
    delay = reading.delay_min
    if delay is not None and delay > 720:
        return {"source_error": "ghost delay"}
    return {
        "last_seen_at": stamp,
        "delay_min": delay,
        "platform": reading.platform,
        "source": reading.source,
        "source_error": None,
        "cancelled": False,
        "raw": reading.to_dict(),
    }


def targeted(source, station, train, run_date):
    try:
        return normalize(source.get_delay(train, station, date.fromisoformat(run_date)))
    except Exception as exc:
        LOG.warning("targeted observation failed for %s: %s", train, type(exc).__name__)
        return {"source_error": "targeted poll failed"}


def leg_keys(trip):
    return [(trip["leg1_no"], trip["leg1_start_date"]), (trip["leg2_no"], trip["leg2_start_date"])]


def run_cycle(deps, source, now, risk=evaluate, notifier=publish, *, test_notification_owner=None):
    trips, state = deps["trips"], deps["state"]
    from backend.providers.railway import Railway
    from .delivery import may_notify, retry_pending

    railway = isinstance(source, Railway)
    runs = {}
    active = list(trips.active())
    near, far = defaultdict(list), []
    for trip in active:
        if trip.get("last_eval_at", -1) >= now:
            continue
        if trip["sched_arr_1_epoch"] - now > 8 * 3600:
            far.append(trip)
        else:
            near[trip["interchange_code"]].append(trip)
    metrics = {"active": len(active), "evaluated": 0, "alerts": 0, "errors": 0, "risk_not_ready": 0}
    targeted_cache = {}
    exceptions_cache = {}

    def get_target(station, train, day):
        key = station, train, day
        if key not in targeted_cache:
            targeted_cache[key] = {} if railway else targeted(source, *key)
        return targeted_cache[key]

    def get_exceptions(train):
        if train not in exceptions_cache:
            try:
                method = getattr(source, "exceptions", None)
                result = method(train) if method else None
                exceptions_cache[train] = result.to_dict() if result is not None else None
            except Exception:
                LOG.exception("exception poll failed for %s", train)
                exceptions_cache[train] = None
        return exceptions_cache[train]

    def finish(trip, observations, metadata):
        try:
            if railway:
                station = trip["interchange_code"]
                metadata["targeted"] = {}
                for i, (number, day) in enumerate(leg_keys(trip)):
                    board = metadata.get("board")
                    expected = trip["sched_arr_1_epoch" if i == 0 else "sched_dep_2_epoch"]
                    need_model = i == 0 and os.getenv("FOG_PREDICTION_MODE", "mathematical") != "mathematical"
                    if not need_model and board and board.for_train(number, expected):
                        continue
                    key = (number, day, station)
                    try:
                        if key not in runs:
                            runs[key] = source.run(number, day, station, now)
                        run, reports = runs[key]
                        if run.for_train(number, expected) and (
                            not board or not board.for_train(number, expected)
                        ):
                            metadata["targeted"][number] = run
                        if need_model and reports:
                            metadata.update(reports=reports, schedule=deps["schedule"](number))
                    except Exception:
                        LOG.warning("Run unavailable for %s", number)
            result = risk(trip, observations, metadata, now)
            if result["state"] in {"WATCH", "AT_RISK", "MISSED", "CANCELLED"} and "fallbacks" not in result:
                if (
                    result.get("eta_1_epoch") is not None
                    and result.get("tau_min") is not None
                    and deps.get("timetable")
                ):
                    try:
                        ready = datetime.fromtimestamp(
                            max(now, result["eta_1_epoch"]), ZoneInfo("Asia/Kolkata")
                        ) + timedelta(minutes=result["tau_min"])
                        finder = FallbackFinder(deps["timetable"])
                        candidates = finder.find(
                            trip["interchange_code"],
                            trip["leg2_dest_code"],
                            ready,
                            ready.date(),
                            max_results=8,
                            exclude_train_nos={trip["leg2_no"]},
                        )
                        if risk is evaluate:
                            result = risk(trip, observations, dict(metadata, candidates=candidates), now)
                        else:
                            result["fallbacks"] = [x.to_dict() for x in candidates[:3]]
                    except Exception:
                        LOG.exception("fallback lookup failed")
                        result["fallbacks_status"] = "unavailable"
            changed = result["state"] != trip["alert_state"]
            should_notify = (
                bool(result["alert"]) if "alert" in result else changed and result["state"] != "SAFE"
            )
            if (result.get("alert") or {}).get("kind") == "CANCEL_RETRACTED":
                should_notify = bool(trip.get("delivered_cancel")) and trip["delivered_cancel"] == trip.get(
                    "last_notice"
                )
                if not should_notify:
                    result["alert"] = None
            fields = {
                "last_eval_at": now,
                "last_risk_payload": result,
                "alert_state": result["state"],
                "consecutive_risk_ticks": result.get("consecutive_risk_ticks", 0),
                "consecutive_safe_ticks": result.get("consecutive_safe_ticks", 0),
            }
            lead = (trip["sched_dep_2_epoch"] - now) / 60
            if lead >= 30 and result.get("p_miss") is not None:
                fields["forecast"] = dict(
                    p_miss=result["p_miss"], evaluated_at=now, minutes_before_departure=lead
                )
            if (changed or result.get("closed")) and not should_notify and result["state"] != "CANCELLED":
                fields["last_notice"] = None
            if metadata["tier"] == 1:
                fields["last_far_poll_at"] = now
            for key in ("monitor", "histories"):
                if key in result:
                    fields[key] = result.pop(key)
            if should_notify:
                fields["last_alert_at"] = now
                fields["alert_history"] = (
                    trip.get("alert_history", [])
                    + [{"state": result["state"], "epoch": now, "seq": trip["alert_seq"] + 1}]
                )[-50:]
            notice = None
            send_notice = should_notify and may_notify(trip, test_notification_owner)
            if send_notice and isinstance(trips, TripsRepo):
                from .delivery import enqueue

                notice = enqueue(trip, result, now)
            if trips.save_evaluation(
                trip, fields, terminal=result.get("closed", result["state"] in TERMINAL), notice=notice
            ):
                metrics["evaluated"] += 1
                if send_notice:
                    if isinstance(trips, TripsRepo):
                        from .delivery import deliver

                        metrics["alerts"] += deliver(deps, notice, now, notifier, test_owner=test_notification_owner)
                    else:
                        notifier(deps["sns"], trip, result, trip["alert_seq"] + 1)
                        metrics["alerts"] += 1
        except RiskNotReady:
            metrics["risk_not_ready"] += 1
        except Exception:
            metrics["errors"] += 1
            LOG.exception("evaluation failed for %s", trip["id"])

    for trip in far:
        if trip.get("last_far_poll_at") is not None and now - trip["last_far_poll_at"] < 1800:
            continue
        try:
            station = trip["interchange_code"]
            obs = []
            metadata = {"tier": 1, "exceptions": {}}
            for train, day in leg_keys(trip):
                reading = get_target(station, train, day)
                old = {} if railway else state.record(station, train, day, reading, far=True)
                obs.append({**old, "source_error": reading.get("source_error")})
                metadata["exceptions"][train] = get_exceptions(train)
            finish(trip, obs, metadata)
        except Exception:
            metrics["errors"] += 1
            LOG.exception("far poll failed")

    for station, group in near.items():
        # Choose the smallest supported window covering all tracked arrival/departure times.
        window = board_window(max(max(t["sched_arr_1_epoch"], t["sched_dep_2_epoch"]) - now for t in group))
        try:
            if railway:
                typed = source.station_board(station, now, window)
                record_board(typed)
                metadata = state.poll(station, now, None if typed.ok else typed.error)
                metadata["board"] = typed
                indexed = {}
            else:
                board = source.get_station_board(station, window)
                indexed = {(str(r.train_no), str(r.service_date)): r for r in board}
                metadata = state.poll(station, now, None if board else "empty or failed board")
        except Exception:
            indexed = {}
            metadata = state.poll(station, now, "board request failed")
        for trip in group:
            try:
                observations = []
                for train, day in leg_keys(trip):
                    if railway:
                        observations.append({})
                        continue
                    reading = (
                        normalize(indexed[(train, day)])
                        if (train, day) in indexed
                        else {"source_error": "board missing train"}
                    )
                    if reading.get("source_error"):
                        reading = get_target(station, train, day)
                    old = state.record(station, train, day, reading)
                    observations.append({**old, "source_error": reading.get("source_error")})
                finish(
                    trip,
                    observations,
                    {
                        **metadata,
                        "tier": 2,
                        "board_hours": window,
                        "exceptions": {train: get_exceptions(train) for train, _ in leg_keys(trip)},
                    },
                )
            except Exception:
                metrics["errors"] += 1
                LOG.exception("near poll failed")
    if isinstance(trips, TripsRepo):
        # Let fresh state supersede old notices before sending a retry.
        metrics["alerts"] += retry_pending(deps, now, notifier, test_owner=test_notification_owner)
    return metrics


def handler(event, context=None):
    if os.getenv("DATA_MODE", "ntes") != "ntes":
        return {"disabled": True}
    metrics = run_cycle(
        dependencies(),
        provider(),
        int(time.time()),
        test_notification_owner=os.getenv("SNS_PRIVATE_TEST_OWNER", ""),
    )
    LOG.setLevel(logging.INFO)
    LOG.info("Poll completed: %s", metrics)
    return metrics
