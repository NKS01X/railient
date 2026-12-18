"""CLI: run replay scenarios through the full brain and print what happens.

  python -m backend.cli all                       # every scenario + expectation check
  python -m backend.cli run data/scenarios/fog_creep.json
  python -m backend.cli run data/scenarios/demo_story.json --reasons
  python -m backend.cli run X.json --json out.json   # dump every tick (for Person 4's mock API)
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

from backend.core.models import AlertKind
from backend.core.risk_engine import RiskEngine
from backend.predictors.runtime import engine_from_env
from backend.core.state_machine import AlertStateMachine
from backend.core.timeutil import fmt_ist
from backend.core.transfer import default_registry
from backend.providers.replay import build_trip, load_scenario, run_scenario

HERE = os.path.dirname(os.path.abspath(__file__))
SCN_DIR = os.path.join(HERE, "..", "data", "scenarios")


def _fmt_leg(l, role):
    if l.confirmed:
        return f"{'ARR' if role == 'leg1' else 'DEP'} {l.projected_delay_min:+5.0f}      "
    rep = "  —" if l.reported_delay_min is None else f"{l.reported_delay_min:3.0f}"
    return f"{rep}->{l.projected_delay_min:4.0f}±{l.sigma_min:4.1f}"


def print_run(scn: dict, records, show_reasons: bool = False, engine: RiskEngine | None = None) -> None:
    trip = build_trip(scn)
    print(f"\n=== {scn['name']}: {scn.get('title', '')}")
    print(f"    {trip.leg1_train} arr {trip.interchange} {fmt_ist(trip.leg1_sched_arr)}  ->  "
          f"{trip.leg2_train} dep {fmt_ist(trip.leg2_sched_dep)}   buffer {trip.scheduled_buffer_min:.0f} min, "
          f"{trip.mobility.value}, {trip.risk_tolerance.value}")
    print(f"{'time':>5} {'poll':4} {'leg1 rep->proj±σ':17} {'trust':6} {'leg2':17} {'xfer':>5} "
          f"{'slack p10/med':>13} {'P(miss)':>7}  status        alert")
    for r in records:
        ev, st = r.result.evaluation, r.result.state
        a = r.result.alert
        al = f"#{a.alert_seq} {a.kind.value} ({a.urgency.value})" if a else ""
        if not a and r.result.held_alert_reason:
            al = f"(held: {r.result.held_alert_reason})"
        mark = "*" if r.result.transitioned else " "
        print(f"{fmt_ist(r.now):>5} {'ok' if r.board_ok else 'FAIL':4} {_fmt_leg(ev.leg1, 'leg1'):17} "
              f"{ev.data_trust.value:6} {_fmt_leg(ev.leg2, 'leg2'):17} {ev.transfer.median_min:5.1f} "
              f"{ev.slack_p10_min:6.1f}/{ev.slack_median_min:5.1f} {ev.p_miss:7.3f} {mark}{st.status.value:12} {al}")
        if a:
            print(f"        >> {a.title}: {a.message}")
            if a.plan is not None:
                print(f"           {'YOUR_PLAN':10} {a.plan.train_no} {'':13} -> {a.plan.note}")
            for o in a.alternatives:
                print(f"           {o.tier:10} {o.train_no} {o.type_label or '':13} -> {o.note}")
        if show_reasons and (a or r.result.transitioned):
            for rs in ev.reasons:
                print(f"           - [{rs.code}] {rs.text}")


def check(scn: dict, records) -> list[str]:
    exp = scn.get("expect", {})
    alerts = [r.result.alert for r in records if r.result.alert]
    kinds = [a.kind.value for a in alerts]
    final = records[-1].result.state.status.value
    errs = []
    if "final_status" in exp and final != exp["final_status"]:
        errs.append(f"final status {final} != {exp['final_status']}")
    if "max_alerts" in exp and len(alerts) > exp["max_alerts"]:
        errs.append(f"{len(alerts)} alerts > max {exp['max_alerts']}: {kinds}")
    for k in exp.get("must_include", []):
        if k not in kinds:
            errs.append(f"missing alert {k} (got {kinds})")
    if exp.get("must_include_any") and not set(exp["must_include_any"]) & set(kinds):
        errs.append(f"none of {exp['must_include_any']} in {kinds}")
    if "max_escalations" in exp:
        n = kinds.count(AlertKind.RISK_ESCALATION.value)
        if n > exp["max_escalations"]:
            errs.append(f"{n} escalations > {exp['max_escalations']}")
    if "cancel_alert_at" in exp:
        hit = [r.minute for r in records if r.result.alert and r.result.alert.kind == AlertKind.CANCELLED]
        if not hit or hit[0] != exp["cancel_alert_at"]:
            errs.append(f"cancel alert at {hit} not at minute {exp['cancel_alert_at']}")
    if "kinds_exact" in exp and kinds != exp["kinds_exact"]:
        errs.append(f"alert kinds {kinds} != {exp['kinds_exact']}")
    if "best_alt" in exp:
        best = None
        for a in alerts:
            b = [o.train_no for o in a.alternatives if o.tier == "BEST"]
            if b:
                best = b[0]
                break
        if best != exp["best_alt"]:
            errs.append(f"first BEST alternative {best} != {exp['best_alt']}")
    if exp.get("never_status"):
        seen = {r.result.state.status.value for r in records}
        bad = seen & set(exp["never_status"])
        if bad:
            errs.append(f"status {bad} should never occur")
    seqs = [a.alert_seq for a in alerts]
    if seqs != list(range(1, len(seqs) + 1)):
        errs.append(f"alert_seq not 1..n: {seqs}")
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fogmode")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("scenario")
    r.add_argument("--reasons", action="store_true")
    r.add_argument("--json", help="write every tick as JSON to this file")
    a = sub.add_parser("all")
    a.add_argument("--quiet", action="store_true")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("run", "all", "-h", "--help"):
        argv = ["all"] + argv            # `python -m backend.cli [--quiet]` == `... all [--quiet]`
    args = ap.parse_args(argv)

    engine, _ = engine_from_env(stations=default_registry())
    machine = AlertStateMachine(engine.cfg)

    if args.cmd == "run":
        scn = load_scenario(args.scenario)
        recs = run_scenario(scn, engine, machine)
        print_run(scn, recs, args.reasons, engine)
        errs = check(scn, recs)
        print("\nCHECK:", "PASS" if not errs else "FAIL " + "; ".join(errs))
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump([{"minute": x.minute, "board_ok": x.board_ok, **x.result.to_dict()} for x in recs],
                          fh, indent=1)
            print(f"wrote {args.json}")
        return 0 if not errs else 1

    failed = 0
    for path in sorted(glob.glob(os.path.join(SCN_DIR, "*.json"))):
        scn = load_scenario(path)
        recs = run_scenario(scn, engine, machine)
        if not args.quiet:
            print_run(scn, recs, False, engine)
        errs = check(scn, recs)
        failed += bool(errs)
        print(f"[{'PASS' if not errs else 'FAIL'}] {scn['name']}" + ("" if not errs else ": " + "; ".join(errs)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
