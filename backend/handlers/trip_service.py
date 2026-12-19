"""Validate a two-leg request against Person 1's origin-relative timetable."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')


class InvalidTrip(ValueError):
    pass


def _leg_stops(train, src, dst):
    if train.train_type.upper() == 'PEXP':
        raise InvalidTrip('parcel trains are not passenger services')
    starts = [s for s in train.stops if s.station_code == src and s.dep_min is not None]
    ends = [s for s in train.stops if s.station_code == dst and s.arr_min is not None]
    if len(starts) != 1 or len(ends) != 1 or starts[0].seq >= ends[0].seq:
        return None
    return starts[0], ends[0]


def resolve_leg(timetables, leg, boarding_date):
    try:
        number = str(leg['train_no']).strip()
        src, dst = (str(leg[k]).strip().upper() for k in ('src_code', 'dst_code'))
    except (KeyError, TypeError):
        raise InvalidTrip('each leg needs train_no, src_code and dst_code') from None
    if not number.isdigit() or not src or not dst or src == dst:
        raise InvalidTrip('invalid train number or stations')
    train = timetables.get_train(number)
    if train is None:
        raise InvalidTrip(f'timetable not available for {number}')
    stops = _leg_stops(train, src, dst)
    if stops is None:
        stored = getattr(timetables, 'stored_timetable', None)
        if stored is not None:
            train = stored.get_train(number)
            if train is not None:
                stops = _leg_stops(train, src, dst)
                timetables = stored
    if stops is None:
        raise InvalidTrip(f'invalid stop order for {number}')
    a, b = stops
    origin = boarding_date - timedelta(days=a.day_offset)
    base = datetime.combine(origin, time(), tzinfo=IST)
    dep, arr = (int((base + timedelta(minutes=m)).timestamp()) for m in (a.dep_min, b.arr_min))
    if arr <= dep:
        raise InvalidTrip('timetable has inconsistent overnight times')
    run = timetables.runs_on(number, src, boarding_date)
    if not run.runs:
        raise InvalidTrip(run.reason)
    return {'number': number, 'src': src, 'dst': dst, 'origin': origin.isoformat(),
            'dep': dep, 'arr': arr}


def build_trip(timetables, body):
    try:
        first_day = date.fromisoformat(body['date'])
        leg1, leg2 = body['leg1'], body['leg2']
    except (KeyError, ValueError, TypeError):
        raise InvalidTrip('date (YYYY-MM-DD), leg1 and leg2 are required') from None
    preference = body.get('transfer_pref', 'solo')
    if preference not in ('solo', 'luggage', 'family'):
        raise InvalidTrip('transfer_pref must be solo, luggage or family')
    first = resolve_leg(timetables, leg1, first_day)
    arrival_day = datetime.fromtimestamp(first['arr'], IST).date()
    # Explicit boarding date supported; otherwise choose first feasible day.
    if not isinstance(leg2, dict):
        raise InvalidTrip('invalid second leg')
    if 'date' in leg2:
        try:
            second_day = date.fromisoformat(leg2['date'])
        except (ValueError, TypeError):
            raise InvalidTrip('invalid leg2.date') from None
        second = resolve_leg(timetables, leg2, second_day)
    else:
        try:
            second = resolve_leg(timetables, leg2, arrival_day)
            if second['dep'] <= first['arr']:
                second = resolve_leg(timetables, leg2, arrival_day + timedelta(days=1))
        except InvalidTrip as exc:
            # Next-day run is only an inference when no date was supplied.
            try:
                second = resolve_leg(timetables, leg2, arrival_day + timedelta(days=1))
            except InvalidTrip:
                raise exc
    if first['dst'] != second['src'] or first['number'] == second['number']:
        raise InvalidTrip('legs must connect at one interchange on different trains')
    if not 0 < second['dep'] - first['arr'] <= 86400:
        raise InvalidTrip('connection must depart within 24 hours of scheduled arrival')
    return dict(leg1_no=first['number'], leg2_no=second['number'],
        leg1_src_code=first['src'], interchange_code=first['dst'], leg2_dest_code=second['dst'],
        leg1_start_date=first['origin'], leg2_start_date=second['origin'],
        sched_arr_1_epoch=first['arr'], sched_dep_2_epoch=second['dep'],
        leg2_sched_arr_epoch=second['arr'], transfer_pref=preference)
