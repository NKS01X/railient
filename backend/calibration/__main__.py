"""python -m backend.calibration delays boards.jsonl [--fit]
   python -m backend.calibration connections outcomes.jsonl"""
import argparse
import json
import sys

from backend.calibration.connection_eval import score
from backend.calibration.delay_eval import evaluate, extract_runs, fit_propagation, load_boards
from backend.core.config import EngineConfig


def main(argv=None):
    ap = argparse.ArgumentParser(prog="calibration")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("delays")
    d.add_argument("files", nargs="+")
    d.add_argument("--fit", action="store_true")
    c = sub.add_parser("connections")
    c.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "delays":
        lines = []
        for f in a.files:
            lines += open(f, encoding="utf-8").read().splitlines()
        runs = extract_runs(load_boards(lines))
        print(json.dumps(evaluate(runs, EngineConfig()), indent=1))
        if a.fit:
            print(json.dumps(fit_propagation(runs), indent=1))
    else:
        recs = [json.loads(x) for x in open(a.file, encoding="utf-8") if x.strip()]
        print(json.dumps(score(recs), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
