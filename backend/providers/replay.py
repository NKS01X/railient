"""Replay provider + simulator: deterministic "live" data for demos and tests.

A scenario JSON describes one trip and a timeline of SIGHTINGS. A sighting is
one reading of one train on the interchange board at minute `t`. Between
sightings the train is simply absent from the board - that is what "patchy
updates" look like to the engine. Each sighting is visible to polls during
[t, t + visible_min) (default: one tick), with observed_at = t.

Timeline entries (all times are minutes from base_time_ist). "train" is
"leg1", "leg2" or the train_no of one of the scenario's "fallbacks"
(alternatives get live sightings on the same board):
  {"t": 30, "train": "leg1", "delay": 12, "platform": "4"}
  {"t": 30, "train": "99211", "delay": 10}
  {"t": 150, "train": "leg1", "arrived": true, "delay": 31}
  {"t": 160, "train": "leg2", "departed": true}
  {"t": 90, "train": "leg2", "cancelled": true}
  {"t": 40, "board_down_min": 30}          # every poll in [40, 70) fails
NTES exceptions() results (what Person 3 would fetch after a first cancel flag):
  "exception_checks": [{"t": 62, "train": "leg2", "cancelled": true}]
Scripted knob actions (same as the demo drawer buttons):
  "actions": [{"t": 60, "action": "drop_pings", "role": "leg1", "n": 3}, ...]

Knobs (POST /demo/tick on Person 3's side calls these):
  drop_pings(role, n)      hide the next n sightings of that leg
  add_delay(role, minutes) add minutes to every LATER sighting (fog creep / leg 2 late)
  set_platform(role, p)    platform change from now on
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from backend.core.models import (FallbackOption, MonitorState, StationBoard, TickResult,
                                 TrainHistory, TrainObservation, Trip, DelayPrior)
from backend.core.timeutil import IST

ROLES = ("leg1", "leg2")


def base_epoch(scn: dict) -> int:
    dt = datetime.fromisoformat(scn["base_time_ist"]).replace(tzinfo=IST)
    return int(dt.timestamp())


def build_trip(scn: dict) -> Trip:
    b = base_epoch(scn)
    t = dict(scn["trip"])
    prior = t.pop("leg1_prior", None)
    trip = Trip(
        trip_id=t["trip_id"], user_id=t.get("user_id", "demo"),
        interchange=t["interchange"],
        leg1_train=t["leg1_train"], leg1_sched_arr=b + int(t["leg1_sched_arr_min"] * 60),
        leg2_train=t["leg2_train"], leg2_sched_dep=b + int(t["leg2_sched_dep_min"] * 60),
        travel_date=scn["base_time_ist"][:10],
        leg1_origin=t.get("leg1_origin", ""), leg2_destination=t.get("leg2_destination", ""),
        leg1_platform=t.get("leg1_platform"), leg2_platform=t.get("leg2_platform"),
        leg2_originates_here=t.get("leg2_originates_here", False),
        mobility=t.get("mobility", "solo"), risk_tolerance=t.get("risk_tolerance", "balanced"),
        quiet_hours=tuple(t["quiet_hours"]) if t.get("quiet_hours") else None,
        leg1_prior=DelayPrior(**prior) if prior else None,
        created_at=b,
        leg2_sched_arr_dest=(b + int(t["leg2_arr_dest_min"] * 60)) if t.get("leg2_arr_dest_min") else None,
        alt_goal=t.get("alt_goal", "balanced"),
    )
    # normalise enums
    return Trip.from_dict(trip.to_dict())


def build_fallbacks(scn: dict) -> list[FallbackOption]:
    b = base_epoch(scn)
    out = []
    for f in scn.get("fallbacks", []):
        out.append(FallbackOption(
            train_no=f["train_no"], train_name=f.get("train_name", ""),
            type_label=f.get("type_label", "Express"),
            sched_dep=b + int(f["dep_min"] * 60), sched_arr_dest=b + int(f["arr_dest_min"] * 60),
            type_code=f.get("type_code", ""),
            live_delay_min=None, platform=f.get("platform"),
            cancelled=f.get("cancelled", False)))
    return out


@dataclass
class Knobs:
    drop: dict = field(default_factory=lambda: {"leg1": 0, "leg2": 0})
    extra_delay: list = field(default_factory=list)     # [[role, from_min, minutes], ...]
    platform: dict = field(default_factory=dict)        # role -> [from_min, platform]

    def to_dict(self) -> dict:
        return {"drop": dict(self.drop), "extra_delay": [list(x) for x in self.extra_delay],
                "platform": {k: list(v) for k, v in self.platform.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "Knobs":
        return cls(drop=dict(d.get("drop", {"leg1": 0, "leg2": 0})),
                   extra_delay=[list(x) for x in d.get("extra_delay", [])],
                   platform={k: list(v) for k, v in d.get("platform", {}).items()})


class ReplayProvider:
    mode = "replay"

    def __init__(self, scenario: dict, knobs: Optional[Knobs] = None):
        self.scn = scenario
        self.base = base_epoch(scenario)
        self.trip = build_trip(scenario)
        self.train_of = {"leg1": self.trip.leg1_train, "leg2": self.trip.leg2_train}
        self.alt_dep = {f["train_no"]: self.base + int(f["dep_min"] * 60)
                        for f in scenario.get("fallbacks", [])}
        self.visible_min = float(scenario.get("visible_min", scenario.get("tick_min", 5)))
        self.knobs = knobs or Knobs()
        self._served: set = set()   # sightings already shown (each dropped/served once)

    # ---------------------------------------------------------------- state
    def to_state(self) -> dict:
        """Everything needed to resume this replay in another Lambda invocation."""
        return {"knobs": self.knobs.to_dict(), "served": sorted([list(k) for k in self._served])}

    @classmethod
    def from_state(cls, scenario: dict, state: dict) -> "ReplayProvider":
        p = cls(scenario, Knobs.from_dict(state.get("knobs", {})))
        p._served = {tuple(k) for k in state.get("served", [])}
        return p

    # ---------------------------------------------------------------- knobs
    def _minute(self, now: int) -> float:
        return (now - self.base) / 60.0

    def exception_checks_due(self, m_from: float, m_to: float) -> list:
        return [e for e in self.scn.get("exception_checks", []) if m_from < e["t"] <= m_to]

    def drop_pings(self, role: str, n: int) -> None:
        self.knobs.drop[role] = self.knobs.drop.get(role, 0) + int(n)

    def add_delay(self, role: str, minutes: float, now: int) -> None:
        self.knobs.extra_delay.append([role, self._minute(now), float(minutes)])

    def set_platform(self, role: str, platform: str, now: int) -> None:
        self.knobs.platform[role] = [self._minute(now), str(platform)]

    def apply_action(self, a: dict, now: int) -> None:
        kind = a["action"]
        if kind == "drop_pings":
            self.drop_pings(a["role"], a.get("n", 3))
        elif kind == "add_delay":
            self.add_delay(a["role"], a["minutes"], now)
        elif kind == "set_platform":
            self.set_platform(a["role"], a["platform"], now)
        else:
            raise ValueError(f"unknown action {kind}")

    # ---------------------------------------------------------------- board
    def _board_down(self, m: float) -> bool:
        for e in self.scn.get("events", []):
            if "board_down_min" in e and e["t"] <= m < e["t"] + e["board_down_min"]:
                return True
        return False

    def station_board(self, station_code: str, now: int, window_hours: int = 4) -> StationBoard:
        m = self._minute(now)
        if station_code != self.trip.interchange:
            return StationBoard(station_code=station_code, fetched_at=now, ok=True, observations=[])
        if self._board_down(m):
            return StationBoard(station_code=station_code, fetched_at=now, ok=False,
                                error="replay: board down")
        obs = []
        keys = list(ROLES) + [k for k in self.alt_dep]
        for role in keys:
            # newest sighting of this role visible right now
            visible = [(i, e) for i, e in enumerate(self.scn.get("events", []))
                       if e.get("train") == role and e["t"] <= m < e["t"] + self.visible_min]
            if not visible:
                continue
            i, e = visible[-1]
            key = (role, i)
            if key in self._served:
                continue
            self._served.add(key)
            if self.knobs.drop.get(role, 0) > 0:
                self.knobs.drop[role] -= 1
                continue
            obs.append(self._to_obs(role, e, now))
        return StationBoard(station_code=station_code, fetched_at=now, ok=True, observations=obs)

    def _to_obs(self, role: str, e: dict, now: int) -> TrainObservation:
        t_obs = self.base + int(e["t"] * 60)
        extra = sum(mins for r, frm, mins in self.knobs.extra_delay if r == role and e["t"] >= frm)
        delay = e.get("delay")
        if delay is not None:
            delay = float(delay) + extra
        platform = e.get("platform")
        if role in self.knobs.platform and e["t"] >= self.knobs.platform[role][0]:
            platform = self.knobs.platform[role][1]
        if role not in ROLES:   # an alternative train: departure-side reading
            o = TrainObservation(train_no=role, station_code=self.trip.interchange, observed_at=t_obs,
                                 received_at=now, source="replay", platform=platform,
                                 sched_dep=self.alt_dep[role], delay_dep_min=delay,
                                 cancelled=bool(e.get("cancelled", False)),
                                 has_departed=bool(e.get("departed")))
            return o
        o = TrainObservation(train_no=self.train_of[role], station_code=self.trip.interchange,
                             observed_at=t_obs, received_at=now, source="replay", platform=platform,
                             cancelled=bool(e.get("cancelled", False)))
        if role == "leg1":
            o.sched_arr = self.trip.leg1_sched_arr
            o.delay_arr_min = delay
            o.has_arrived = bool(e.get("arrived"))   # replay knows the truth: explicit False
            if e.get("arrived"):
                o.has_arrived = True
                o.actual_arr = self.trip.leg1_sched_arr + int((delay or 0) * 60)
        else:
            o.sched_dep = self.trip.leg2_sched_dep
            o.delay_dep_min = delay
            o.has_departed = bool(e.get("departed"))
            if e.get("departed"):
                o.has_departed = True
                o.actual_dep = self.trip.leg2_sched_dep + int((delay or 0) * 60)
        return o


# ======================================================================= runner
@dataclass
class TickRecord:
    minute: float
    now: int
    board_ok: bool
    result: TickResult
    leg1_hist: Optional[TrainHistory] = None
    leg2_hist: Optional[TrainHistory] = None


def load_scenario(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run_scenario(scn: dict, engine=None, machine=None, stop_when_closed: bool = True) -> list[TickRecord]:
    """Drive a scenario through ingest -> RiskEngine -> AlertStateMachine."""
    from backend.core.observations import LEG1, LEG2, apply_exception_check, ingest
    from backend.core.risk_engine import RiskEngine
    from backend.core.state_machine import AlertStateMachine, evaluate_tick

    engine = engine or RiskEngine()
    machine = machine or AlertStateMachine(engine.cfg)
    prov = ReplayProvider(scn)
    trip = prov.trip
    trip.validate()
    h1 = TrainHistory(train_no=trip.leg1_train, station_code=trip.interchange)
    h2 = TrainHistory(train_no=trip.leg2_train, station_code=trip.interchange)
    state = MonitorState(trip_id=trip.trip_id)
    options = build_fallbacks(scn) if scn.get("fallbacks") else None
    alt_h = {o.train_no: TrainHistory(train_no=o.train_no, station_code=trip.interchange)
             for o in (options or [])}
    tick = float(scn.get("tick_min", 5))
    start = float(scn.get("start_min", 0))
    end = float(scn.get("duration_min", 240))
    actions = sorted(scn.get("actions", []), key=lambda a: a["t"])
    no_alt = scn.get("no_alternatives", False)
    out: list[TickRecord] = []
    m = start
    prev_m = start - tick
    while m <= end + 1e-9:
        now = prov.base + int(m * 60)
        while actions and actions[0]["t"] <= m:
            prov.apply_action(actions.pop(0), now)
        board = prov.station_board(trip.interchange, now)
        h1 = ingest(h1, board, LEG1, engine.cfg, expected_sched=trip.leg1_sched_arr)
        h2 = ingest(h2, board, LEG2, engine.cfg, expected_sched=trip.leg2_sched_dep)
        for o in options or []:
            alt_h[o.train_no] = ingest(alt_h[o.train_no], board, LEG2, engine.cfg, expected_sched=o.sched_dep)
        for ex in prov.exception_checks_due(prev_m, m):
            t_ex = prov.base + int(ex["t"] * 60)
            if ex["train"] == "leg1":
                h1 = apply_exception_check(h1, ex.get("cancelled"), t_ex)
            elif ex["train"] == "leg2":
                h2 = apply_exception_check(h2, ex.get("cancelled"), t_ex)
        res = evaluate_tick(engine, machine, trip, h1, h2, state, now,
                            no_alternatives=True if no_alt else None,
                            options=options, alt_histories=alt_h)
        state = res.state
        out.append(TickRecord(minute=m, now=now, board_ok=board.ok, result=res, leg1_hist=h1, leg2_hist=h2))
        if stop_when_closed and state.closed:
            break
        prev_m = m
        m += tick
    return out
