"""Capture a FEW real NTES responses as test fixtures (Person 1 runs this once).

    pip install ntes-client==0.1.3
    python scripts/capture_ntes_samples.py --stations CNB LKO ALJN --trains 12301 --start-date 20-Dec-2026

It makes one request per item with a polite pause (RailPull's responsible-use
rules: keep it small), and writes each raw response, unmodified, to
tests/fixtures/ntes/<kind>_<id>_<epoch>.json. Then:

    python -m pytest tests/test_ntes_fixtures.py -v

checks the parsers against what NTES really returned. Open one file and
compare with backend/providers/ntes_parse.py: fix PLATFORM_KEYS / ARRIVED_KEYS
if the real names differ. The seven cases we need:
  1. normal running train (board)          2. a train shown "On Time"
  3. cancelled train (board + exceptions)  4. partially cancelled / short-terminated
  5. diverted train (exceptions)           6. train that has ARRIVED (live_status)
  7. train that has DEPARTED (live_status)
Add an "expected" block to each file with the values you read on the NTES
website for that train, so the test pins the parser to reality.
"""
import argparse
import json
import os
import random
import time

OUT = os.path.join(os.path.dirname(__file__), "..", "tests", "fixtures", "ntes")


def save(kind, ident, args, response=None, error=None):
    os.makedirs(OUT, exist_ok=True)
    now = int(time.time())
    path = os.path.join(OUT, f"{kind}_{ident}_{now}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"kind": kind, "args": args, "fetched_at": now, "synthetic": False,
                   "response": response, "error": error}, fh, ensure_ascii=False, indent=1)
    print("wrote", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stations", nargs="*", default=[])
    ap.add_argument("--hours", type=int, default=4, choices=[2, 4, 8])
    ap.add_argument("--trains", nargs="*", default=[])
    ap.add_argument("--start-date", help="DD-Mon-YYYY for live_status")
    args = ap.parse_args()
    from ntes import NTESClient
    from ntes.exceptions import NTESError
    client = NTESClient(timeout=10, retries=0)

    def call(kind, ident, fn, **kw):
        try:
            save(kind, ident, kw, response=fn(**kw))
        except NTESError as e:
            save(kind, ident, kw, error=str(e))
        time.sleep(1.5 + random.uniform(0, 0.5))

    for st in args.stations:
        call("station_live", st, client.station_live, station_code=st, hours=args.hours)
    for no in args.trains:
        call("exceptions", no, client.exceptions, train_no=no)
        if args.start_date:
            call("live_status", no, client.live_status, train_no=no, start_date=args.start_date)


if __name__ == "__main__":
    main()
