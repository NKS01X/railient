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

LOG = logging.getLogger(__name__)
TERMINAL = {'MISSED', 'CANCELLED'}


def board_window(seconds):
    return next((h for h in (2, 4, 8) if seconds <= h * 3600), 8)


def normalize(reading):
    # Person 1 exposes one delay value, not independent arrival/departure delays.
    if reading.status != 'OK' or not reading.observed_at:
        return {'source_error': reading.detail or reading.status}
    try:
        timestamp = datetime.fromisoformat(reading.observed_at.replace('Z', '+00:00'))
        if timestamp.tzinfo is None:
            raise ValueError('timestamp has no timezone')
        stamp = int(timestamp.timestamp())
    except (ValueError, TypeError):
        return {'source_error': 'invalid observed_at'}
    delay = reading.delay_min
    if delay is not None and delay > 720:
        return {'source_error': 'ghost delay'}
    return {'last_seen_at': stamp, 'delay_min': delay, 'platform': reading.platform,
            'source': reading.source, 'source_error': None,
            'cancelled': False, 'raw': reading.to_dict()}


def targeted(source, station, train, run_date):
    try:
        return normalize(source.get_delay(train, station, date.fromisoformat(run_date)))
    except Exception as exc:
        LOG.warning('targeted observation failed for %s: %s', train, type(exc).__name__)
        return {'source_error': 'targeted poll failed'}


def leg_keys(trip):
    return [(trip['leg1_no'], trip['leg1_start_date']), (trip['leg2_no'], trip['leg2_start_date'])]


def run_cycle(deps, source, now, risk=evaluate, notifier=publish):
    trips, state = deps['trips'], deps['state']
    active = list(trips.active())
    near, far = defaultdict(list), []
    for trip in active:
        if now > trip['sched_dep_2_epoch'] + 7200:
            trips.deactivate(trip['id'])
        elif trip['sched_arr_1_epoch'] - now > 8*3600:
            far.append(trip)
        else:
            near[trip['interchange_code']].append(trip)
    metrics = {'active': len(active), 'evaluated': 0, 'alerts': 0, 'errors': 0, 'risk_not_ready': 0}
    targeted_cache = {}
    exceptions_cache = {}

    def get_target(station, train, day):
        key = station, train, day
        if key not in targeted_cache:
            targeted_cache[key] = targeted(source, *key)
        return targeted_cache[key]

    def get_exceptions(train):
        if train not in exceptions_cache:
            try:
                method = getattr(source, 'exceptions', None)
                result = method(train) if method else None
                exceptions_cache[train] = result.to_dict() if result is not None else None
            except Exception:
                LOG.exception('exception poll failed for %s', train)
                exceptions_cache[train] = None
        return exceptions_cache[train]

    def finish(trip, observations, metadata):
        try:
            result = risk(trip, observations, metadata, now)
            if result['state'] in {'WATCH', 'AT_RISK', 'MISSED', 'CANCELLED'} and 'fallbacks' not in result:
                # Person 2 supplies projected arrival and required transfer time in minutes.
                if result.get('eta_1_epoch') is not None and result.get('tau_min') is not None and deps.get('timetable'):
                    try:
                        ready = datetime.fromtimestamp(max(now, result['eta_1_epoch']), ZoneInfo('Asia/Kolkata')) + timedelta(minutes=result['tau_min'])
                        finder = FallbackFinder(deps['timetable'])
                        result['fallbacks'] = [x.to_dict() for x in finder.find(
                            trip['interchange_code'], trip['leg2_dest_code'], ready, ready.date(),
                            max_results=3, exclude_train_nos={trip['leg2_no']})]
                    except Exception:
                        LOG.exception('fallback lookup failed')
                        result['fallbacks_status'] = 'unavailable'
            changed = result['state'] != trip['alert_state']
            should_notify = changed and result['state'] != 'SAFE'
            fields = {'last_eval_at': now, 'last_risk_payload': result, 'alert_state': result['state'],
                'consecutive_risk_ticks': result.get('consecutive_risk_ticks', 0),
                'consecutive_safe_ticks': result.get('consecutive_safe_ticks', 0)}
            if should_notify:
                fields['last_alert_at'] = now
                fields['alert_history'] = (trip.get('alert_history', []) + [
                    {'state': result['state'], 'epoch': now, 'seq': trip['alert_seq'] + 1}])[-50:]
            if trips.save_evaluation(trip, fields, terminal=result['state'] in TERMINAL):
                metrics['evaluated'] += 1
                if should_notify:
                    # A failed publish is visible in logs; transactional outbox is a future improvement.
                    notifier(deps['sns'], trip, result, trip['alert_seq'] + 1)
                    metrics['alerts'] += 1
        except RiskNotReady:
            metrics['risk_not_ready'] += 1
        except Exception:
            metrics['errors'] += 1
            LOG.exception('evaluation failed for %s', trip['id'])

    for trip in far:
        if trip.get('last_far_poll_at') is not None and now - trip['last_far_poll_at'] < 1800:
            continue
        try:
            station = trip['interchange_code']
            obs = []
            metadata = {'tier': 1, 'exceptions': {}}
            for train, day in leg_keys(trip):
                reading = get_target(station, train, day)
                old = state.record(station, train, day, reading, far=True)
                obs.append({**old, 'source_error': reading.get('source_error')})
                metadata['exceptions'][train] = get_exceptions(train)
            # Persist poll cadence separately; stale risk code must not stop caching.
            if trips.save_evaluation(trip, {'last_far_poll_at': now}):
                trip = {**trip, 'alert_seq': trip['alert_seq'] + 1}
                finish(trip, obs, metadata)
        except Exception:
            metrics['errors'] += 1
            LOG.exception('far poll failed')

    for station, group in near.items():
        # Choose the smallest supported window covering all tracked arrival/departure times.
        window = board_window(max(max(t['sched_arr_1_epoch'], t['sched_dep_2_epoch']) - now for t in group))
        try:
            board = source.get_station_board(station, window)
            indexed = {(str(r.train_no), str(r.service_date)): r for r in board}
            metadata = state.poll(station, now, None if board else 'empty or failed board')
        except Exception:
            indexed = {}
            metadata = state.poll(station, now, 'board request failed')
        for trip in group:
            try:
                observations = []
                for train, day in leg_keys(trip):
                    reading = normalize(indexed[(train, day)]) if (train, day) in indexed else {'source_error': 'board missing train'}
                    if reading.get('source_error'):
                        reading = get_target(station, train, day)
                    old = state.record(station, train, day, reading)
                    observations.append({**old, 'source_error': reading.get('source_error')})
                finish(trip, observations, {**metadata, 'tier': 2, 'board_hours': window,
                    'exceptions': {train: get_exceptions(train) for train, _ in leg_keys(trip)}})
            except Exception:
                metrics['errors'] += 1
                LOG.exception('near poll failed')
    return metrics


def handler(event, context=None):
    return run_cycle(dependencies(), provider(), int(time.time()))


def demo_tick(body, deps):
    source = provider()
    action = body.get('action')
    if action not in {'advance', 'drop_pings', 'change_platform', 'delay_leg2', 'cancel_leg2', 'reset'}:
        raise ValueError('invalid demo action')
    control = getattr(source, 'apply_action', None)
    if not callable(control):
        raise NotImplementedError('Person 2 replay controls are not installed')
    now = control(body, deps['state'])
    return run_cycle(deps, source, int(now))
