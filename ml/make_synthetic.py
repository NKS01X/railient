"""Synthetic parquet in the EXACT documented schema of the newer config of
pjay-in/indian-railways-delays - ONLY to prove the pipeline runs end to end
where the real dataset can't be downloaded. It contains learnable structure
(per-train drift, winter fog, recovery) but is NOT evidence about real trains.

    python -m ml.make_synthetic ml/work/synthetic.parquet --trains 30 --days 60
"""
from __future__ import annotations

import argparse
import random
from datetime import date, datetime, timedelta

from backend.core.timeutil import IST

STATIONS = ["NDLS", "GZB", "ALJN", "TDL", "ETW", "CNB", "ON", "LKO", "SLN", "BSB"]


def generate(n_trains=30, n_days=60, seed=1, start=date(2025, 11, 1)):
    import pandas as pd
    rng = random.Random(seed)
    rows = []
    for t in range(n_trains):
        no, cat = str(12000 + t), rng.choice(["SUF", "MEX", "RAJ", "SHT", "EXP"])
        drift = rng.choice([-0.10, 0.0, 0.08, 0.20])          # train-specific: recovers / steady / loses time
        dep_min = rng.randrange(0, 24 * 60, 5)
        hops = [rng.randrange(40, 120, 5) for _ in STATIONS[1:]]
        for k in range(n_days):
            d0 = start + timedelta(days=k)
            fog = 1.0 + (1.5 if d0.month in (12, 1) else 0.0)  # winter: more drift and noise
            base = datetime(d0.year, d0.month, d0.day, tzinfo=IST) + timedelta(minutes=dep_min)
            sched = [base]
            for hmin in hops:
                sched.append(sched[-1] + timedelta(minutes=hmin + 2))
            delay = max(0.0, rng.gauss(5, 5))
            for i, (stn, s) in enumerate(zip(STATIONS, sched)):
                if i:
                    delay = max(-10.0, delay + drift * fog * hops[i - 1] + rng.gauss(0, 3 * fog))
                act = s + timedelta(minutes=round(delay))
                reported = rng.random() > 0.15
                rows.append(dict(train_number=no, train_name=f"Synthetic {no}", category=cat,
                                 start_date=d0.isoformat(), status="completed", seq=i + 1, station_code=stn,
                                 scheduled_arrival=None if i == 0 else s, scheduled_departure=s + timedelta(minutes=2),
                                 actual_arrival=None if i == 0 else act,
                                 actual_departure=act + timedelta(minutes=2),
                                 arrival_reported=None if i == 0 else reported, departure_reported=reported,
                                 arrival_delay_min=None if i == 0 else float(round(delay)),
                                 departure_delay_min=float(round(delay)), run_quality=0.85))
    return pd.DataFrame(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--trains", type=int, default=30)
    ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args(argv)
    from pathlib import Path
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    generate(a.trains, a.days).to_parquet(a.out, index=False)
    from ml import provenance as pv
    pv.write(a.out, pv.synthetic(trains=a.trains, days=a.days))


if __name__ == "__main__":
    main()
