"""Ranking alternative trains: "which train should I aim for now?"

The best alternative is NOT the safest one: a train 6 hours later is always
"100 % catchable" and almost always a bad suggestion. We rank by what the
passenger actually experiences:

  score = E[arrival at destination, aiming for this train and falling back to
            the next catchable train if you miss it]
        + wait_weight  * E[wait on the platform]
        + night_weight * waiting between 23:00 and 05:00
        + reserved-only penalty (no unreserved coaches)
        + risk_weight  * P(miss this train) * 60

Then:
  * only FEASIBLE trains (P(catch) >= 70 % by default) are recommended,
    ordered by score: soonest-feasible-with-little-waiting first, then the ones
    that are feasible but mean a longer wait, and so on;
  * trains we probably can't catch are listed last as LONG_SHOT (only if there
    is room), never as the top pick;
  * the passenger's own plan is always shown first (YOUR_PLAN) for comparison.

Live status: alternatives departing within the board window are listed on the
SAME interchange station board the poller already reads every tick, so we get
their live delays and cancel flags without any extra NTES calls. Pass their
TrainHistory in alt_histories. Trains further out show "no live data yet".

If you miss the train you aimed for, we assume you then take whichever later
train you can still catch that ARRIVES first (not simply the next departure).

Probabilities share the passenger's leg-1 arrival and walking-pace samples
with the main risk check (same Monte Carlo draws), so "miss this one, then
also miss the next" is correctly correlated: if leg 1 is very late, every
early alternative becomes unlikely together.
"""
from __future__ import annotations

from typing import Optional

from .config import EngineConfig
from .models import CancelState, DataTrust, FallbackOption, TrainHistory, Trip
from .observations import cancel_state
from .propagation import LegProjection, project_leg1, project_leg2
from .timeutil import IST, fmt_ist, fmt_pct

NIGHT_START_MIN = 23 * 60
NIGHT_END_MIN = 5 * 60


def normalize_type_code(type_code: str, cfg: EngineConfig) -> str:
    code = (type_code or "").strip().upper()
    return cfg.alternatives.type_aliases.get(code, code)


def classify_boarding(type_code: str, cfg: EngineConfig) -> str:
    code = normalize_type_code(type_code, cfg)
    ac = cfg.alternatives
    if code in ac.reserved_only_types:
        return "RESERVED_ONLY"
    if code in ac.unreserved_types:
        return "UNRESERVED_LIKELY"
    return "UNKNOWN"


def night_overlap_min(start: int, end: int) -> float:
    """Minutes of [start, end] (epochs) falling between 23:00 and 05:00 IST."""
    from datetime import datetime, timedelta
    if end <= start:
        return 0.0
    total = 0.0
    t = datetime.fromtimestamp(start, tz=IST)
    stop = datetime.fromtimestamp(end, tz=IST)
    # walk night windows that could overlap
    day = t.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    while day <= stop:
        n0 = day + timedelta(minutes=NIGHT_START_MIN)
        n1 = day + timedelta(days=1, minutes=NIGHT_END_MIN)
        lo, hi = max(t, n0), min(stop, n1)
        if hi > lo:
            total += (hi - lo).total_seconds() / 60.0
        day += timedelta(days=1)
    return total


def _live_text(hist: Optional[TrainHistory], proj: LegProjection, now: int, sched_dep: int) -> str:
    if hist is None or hist.latest is None or not hist.points:
        if hist is not None and hist.latest is not None:
            return "listed on the board, no delay reported"
        hrs = (sched_dep - now) / 3600.0
        return "no live data yet" + (f", leaves in {hrs:.1f} h" if hrs > 0 else "")
    d = hist.points[-1].d
    age = proj.age_min
    when = f", updated {age:.0f} min ago" if age is not None else ""
    if d >= 1:
        return f"running {d:.0f} min late{when}"
    return f"on time{when}"


class _Cand:
    __slots__ = ("opt", "proj", "hist", "arr_delay", "dep_order", "tdist", "catch", "boarding")


def rank_alternatives(engine, trip: Trip, leg1_hist: Optional[TrainHistory],
                      leg2_hist: Optional[TrainHistory], now: int, options: list[FallbackOption],
                      alt_histories: Optional[dict] = None, goal: Optional[str] = None,
                      leg2_cancel: CancelState = CancelState.NONE, leg1_schedule=None
                      ) -> tuple[Optional[FallbackOption], list[FallbackOption]]:
    """Returns (plan, replacements). plan = the passenger's original connection
    scored the same way (None only if leg 2 has no data at all); replacements are
    ranked, best first."""
    from .risk_engine import lhs_uniforms   # local import: risk_engine imports this module
    cfg: EngineConfig = engine.cfg
    ac = cfg.alternatives
    goal = goal or trip.alt_goal or "balanced"
    if goal not in ac.feasible_p_catch:
        goal = "balanced"
    alt_histories = alt_histories or {}
    n = cfg.risk.n_samples
    t_ref = trip.leg1_sched_arr

    p1, _ = engine.leg1_projection(trip, leg1_hist, now, leg1_schedule)   # same projection as the risk check
    from_pf = p1.platform or trip.leg1_platform
    u1, u2_plan, u3 = engine._uniforms(trip.trip_id)
    d1 = [p1.sample(u) for u in u1]                    # leg-1 arrival delay samples (min)

    t_cache: dict = {}

    def transfer_samples(platform):
        key = platform or ""
        if key not in t_cache:
            tdist, _ = engine.transfer.estimate(trip.interchange, from_pf, platform, trip.mobility, now)
            t_cache[key] = [tdist.ppf(u) for u in u3]
        return t_cache[key]

    # ------------------------------------------------------------ candidates
    cands: list[_Cand] = []
    plan_entry: Optional[FallbackOption] = None

    p2 = project_leg2(leg2_hist, trip.leg2_train, trip.leg2_sched_dep, now, cfg)
    plan_opt = FallbackOption(train_no=trip.leg2_train, train_name="Your planned train",
                              sched_dep=trip.leg2_sched_dep, sched_arr_dest=trip.leg2_sched_arr_dest or 0,
                              platform=p2.platform or trip.leg2_platform, is_plan=True,
                              dest_code=trip.leg2_destination)
    if leg2_cancel == CancelState.NONE:
        c = _Cand()
        c.opt, c.proj, c.hist = plan_opt, p2, leg2_hist
        cands.append(c)
    else:
        plan_opt.tier, plan_opt.feasible, plan_opt.p_catch, plan_opt.p_miss = "YOUR_PLAN", False, 0.0, 1.0
        plan_opt.note = ("reported cancelled (unconfirmed)" if leg2_cancel == CancelState.REPORTED
                         else "cancelled")
        plan_entry = plan_opt

    for raw in options:
        if raw.train_no in (trip.leg1_train, trip.leg2_train) or raw.cancelled:
            continue
        if not raw.sched_arr_dest or raw.sched_arr_dest <= raw.sched_dep:
            continue  # can't rank without a sane arrival time
        h = alt_histories.get(raw.train_no)
        if cancel_state(h, cfg)[0] != CancelState.NONE:
            continue  # never recommend a train that is even reported cancelled
        if h is not None and h.latest is not None and h.latest.has_departed is True:
            continue
        opt = FallbackOption.from_dict(raw.to_dict())
        opt.dest_code = opt.dest_code or trip.leg2_destination
        proj = project_leg2(h, opt.train_no, opt.sched_dep, now, cfg)
        if h is not None and h.points and proj.trust != DataTrust.STALE:
            opt.live_delay_min = h.points[-1].d
        if h is not None and h.latest is not None and h.latest.platform:
            opt.platform = h.latest.platform
        c = _Cand()
        c.opt, c.proj, c.hist = opt, proj, h
        cands.append(c)

    # ------------------------------------------------------------ per-candidate maths
    for c in cands:
        o = c.opt
        # Expected (unbiased) delay for arrival time & display: latest live delay.
        c.arr_delay = max(0.0, o.live_delay_min or 0.0) if not o.is_plan else max(
            0.0, (c.proj.reported_delay_min or 0.0) if c.proj.n_points and c.proj.trust != DataTrust.STALE else 0.0)
        o.expected_dep = int(o.sched_dep + c.arr_delay * 60)
        o.expected_arr_dest = int(o.sched_arr_dest + c.arr_delay * 60) if o.sched_arr_dest else None
        # Catching uses the CONSERVATIVE departure model (never bank unreported lateness).
        dep_base = (o.sched_dep - t_ref) / 60.0
        ud = u2_plan if o.is_plan else lhs_uniforms(f"{trip.trip_id}#alt#{o.train_no}", n, 1)[0]
        tt = transfer_samples(o.platform)
        dep = [dep_base + c.proj.sample(u) for u in ud]
        ready = [a + t for a, t in zip(d1, tt)]
        c.catch = [r <= d for r, d in zip(ready, dep)]
        caught = [d - r for r, d, k in zip(ready, dep, c.catch) if k]
        o.p_catch = round(sum(c.catch) / n, 4)
        o.p_miss = round(1.0 - o.p_catch, 4)
        o.wait_min = round(sum(caught) / len(caught), 1) if caught else None
        srt = sorted(d - r for r, d in zip(ready, dep))
        o.slack_median_min = round(srt[len(srt) // 2], 1)
        c.dep_order = dep_base + c.proj.q(0.5)
        c.boarding = "UNKNOWN" if o.is_plan else classify_boarding(o.type_code, cfg)
        o.boarding = c.boarding
        o.live_status = _live_text(c.hist, c.proj, now, o.sched_dep)
        o.live_trust = c.proj.trust.value
        med_ready = sorted(ready)[n // 2]
        o.night_wait_min = round(night_overlap_min(int(t_ref + med_ready * 60), o.expected_dep), 1)

    # ------------------------------------------------------------ cascade
    chain = [c for c in cands if c.opt.expected_arr_dest]
    chain.sort(key=lambda c: c.dep_order)
    m = len(chain)
    if m:
        last_arr = max(c.opt.expected_arr_dest for c in chain)
        fail_arr = last_arr + ac.no_catch_penalty_min * 60
        sums = [0.0] * m
        fb_count = [dict() for _ in range(m)]
        arr = [c.opt.expected_arr_dest for c in chain]
        for i in range(n):
            # best_after[j]: among trains leaving at/after j that you CAN catch in this
            # sample, the one that gets you there first. Missing train k, you'd sensibly
            # take best_after[k+1] - not merely the next departure (a later fast train
            # can beat an earlier slow one).
            best_after: list = [None] * (m + 1)
            for j in range(m - 1, -1, -1):
                b = best_after[j + 1]
                if chain[j].catch[i] and (b is None or arr[j] < arr[b]):
                    best_after[j] = j
                else:
                    best_after[j] = b
            for k in range(m):
                if chain[k].catch[i]:
                    sums[k] += arr[k]
                    continue
                j = best_after[k + 1]
                sums[k] += arr[j] if j is not None else fail_arr
                if j is not None:
                    t_no = chain[j].opt.train_no
                    fb_count[k][t_no] = fb_count[k].get(t_no, 0) + 1
        for k, c in enumerate(chain):
            c.opt.expected_arr_with_backup = int(sums[k] / n)
            if fb_count[k]:
                c.opt.next_if_missed = max(fb_count[k].items(), key=lambda kv: kv[1])[0]

    # ------------------------------------------------------------ score & tiers
    ww, rw = ac.wait_weight[goal], ac.risk_weight[goal]
    feas_p = ac.feasible_p_catch[goal]
    for c in cands:
        o = c.opt
        o.feasible = o.p_catch >= feas_p
        if o.expected_arr_with_backup is None:
            o.score = None
            continue
        s = (o.expected_arr_with_backup - now) / 60.0
        s += ww * (o.wait_min or 0.0) + ac.night_weight * (o.night_wait_min or 0.0)
        s += rw * (1.0 - o.p_catch) * 60.0
        if c.boarding == "RESERVED_ONLY":
            s += ac.reserved_only_penalty_min
        o.score = round(s, 1)

    plan = next((c.opt for c in cands if c.opt.is_plan), None)
    alts = [c.opt for c in cands if not c.opt.is_plan]
    horizon = now + int(ac.max_horizon_h * 3600)
    in_h = [o for o in alts if o.sched_dep <= horizon]
    pool = in_h if any(o.feasible for o in in_h) else alts
    feasible = sorted([o for o in pool if o.feasible and o.score is not None], key=lambda o: o.score)
    shots = sorted([o for o in pool if not o.feasible and o.p_catch >= 0.2 and o.score is not None],
                   key=lambda o: o.score)

    plan_out = plan if plan is not None else plan_entry
    if plan_out is not None:
        plan_out.tier = "YOUR_PLAN"
    out: list[FallbackOption] = []
    for i, o in enumerate(feasible[:ac.max_listed]):
        # The top feasible option is BEST even if its wait is long (the note shows the wait).
        o.tier = "BEST" if i == 0 else ("LONG_WAIT" if (o.wait_min or 0) > ac.long_wait_min else "BACKUP")
        out.append(o)
    room = ac.max_listed - len(out)
    for o in shots[:max(0, room)]:
        o.tier = "LONG_SHOT"
        out.append(o)
    for r, o in enumerate(out, start=1):
        o.rank = r
        o.why = _why(o, out, feas_p)
    for o in out + ([plan_out] if plan_out is not None else []):
        o.note = _note(o, cfg) if not o.note else o.note
    return plan_out, out


def _why(o: FallbackOption, ranked: list, feas_p: float) -> str:
    if o.tier == "LONG_SHOT":
        return f"Listed last: only {fmt_pct(o.p_catch or 0)} chance to catch (we need {fmt_pct(feas_p)})"
    if o.tier == "BEST":
        bits = ["Best balance of arrival time, waiting and the chance of catching it"]
        if o.boarding == "RESERVED_ONLY":
            bits.append("despite needing a reservation")
        return " ".join(bits)
    best = ranked[0]
    if o.expected_arr_dest and best.expected_arr_dest and o.expected_arr_dest > best.expected_arr_dest:
        later = (o.expected_arr_dest - best.expected_arr_dest) / 60
        return f"Backup: arrives ~{later:.0f} min later than the best option"
    if o.boarding == "RESERVED_ONLY":
        return "Backup: arrives early but needs a reservation"
    return "Backup: longer wait at the station"


def _note(o: FallbackOption, cfg: EngineConfig) -> str:
    parts = [f"{fmt_pct(o.p_catch or 0.0)} chance to catch"]
    if o.expected_dep:
        parts.append(f"leaves ~{fmt_ist(o.expected_dep)} ({o.live_status})")
    if o.expected_arr_dest:
        parts.append(f"arrives ~{fmt_ist(o.expected_arr_dest, with_date=True)}")
    if o.wait_min is not None:
        parts.append(f"wait ~{o.wait_min:.0f} min")
    if o.night_wait_min and o.night_wait_min >= 30:
        parts.append(f"{o.night_wait_min:.0f} min of it at night")
    if o.boarding == "RESERVED_ONLY":
        parts.append("likely reservation-only (estimated from train type; seat availability NOT checked)")
    elif o.boarding == "UNRESERVED_LIKELY":
        parts.append("unreserved coaches likely (estimated from train type; seats not checked)")
    if o.dest_code:
        parts.append(f"to {o.dest_code}")
    if o.next_if_missed:
        parts.append(f"if missed: {o.next_if_missed}")
    return "; ".join(parts)
