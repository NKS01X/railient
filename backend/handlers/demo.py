"""Replay a bounded action log using scenario time, isolated from passenger trips and SNS."""

import hashlib
from pathlib import Path
from backend.providers.replay import load_scenario, run_scenario
from backend.db.serializer import encode

ROOT = Path(__file__).resolve().parents[2] / "data/scenarios"


def demo_tick(body, deps, owner):
    name = body.get("scenario", "demo_story")
    if name not in {p.stem for p in ROOT.glob("*.json")}:
        raise ValueError("unknown scenario")
    scenario = load_scenario(ROOT / (name + ".json"))
    key = "DEMO#" + hashlib.sha256(owner.encode()).hexdigest()
    state = deps["state"]
    saved = state.get(key, name)
    action = body.get("action")
    tick = scenario.get("tick_min", 5)
    start = scenario.get("start_min", 0)
    end = scenario.get("duration_min", 240)
    actions = saved.get("actions", [])
    minute = saved.get("minute", start - tick) + tick
    if action == "reset":
        minute, actions = start, []
    elif action == "advance":
        steps = body.get("steps", 1)
        if type(steps) != int or not 1 <= steps <= 100:
            raise ValueError("steps must be between 1 and 100")
        minute += (steps - 1) * tick
    else:
        role = body.get("role", "leg1")
        if role not in ("leg1", "leg2"):
            raise ValueError("invalid role")
        event = {"role": role, "t": minute}
        if action == "cancel_leg2":
            event.update(train="leg2", cancelled=True)
        elif action == "change_platform" and 0 < len(str(body.get("platform", ""))) <= 8:
            event.update(action="set_platform", platform=str(body["platform"]))
        elif action == "delay_leg2" and 0 < int(body.get("minutes", 15)) <= 720:
            event.update(action="add_delay", role="leg2", minutes=int(body.get("minutes", 15)))
        elif action == "drop_pings" and 0 < int(body.get("n", 3)) <= 100:
            event.update(action=action, n=int(body.get("n", 3)))
        else:
            raise ValueError("invalid replay action or parameters")
        if minute > end:
            raise ValueError("scenario complete, reset first")
        actions.append(event)
    scenario["duration_min"] = min(minute, end)
    for event in actions:
        scenario.setdefault("actions" if "action" in event else "exception_checks", []).append(event)
    last = run_scenario(scenario)[-1]
    version = saved.get("version", 0)
    state.table.put_item(
        Item=encode(dict(PK=key, SK=name, minute=last.minute, actions=actions, version=version + 1)),
        ConditionExpression="attribute_not_exists(PK) OR #v=:v",
        ExpressionAttributeNames={"#v": "version"},
        ExpressionAttributeValues={":v": version},
    )
    return dict(scenario=name, minute=last.minute, now=last.now, **last.result.to_dict())
