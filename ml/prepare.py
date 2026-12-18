"""Build training examples from the Indian Railways delays dataset (Hugging Face
pjay-in/indian-railways-delays), using the SAME feature function as live inference.

    python -m ml.prepare data/2026-*.parquet --out ml/work/examples.parquet

Rules (each one is a deliberate decision - see README "ML upgrade"):
  * NEWER config only (NTES-collected, has arrival_reported). Files whose
    arrival_reported is entirely null (the older Kaggle conversion) are REFUSED
    unless --allow-unreported (not recommended).
  * Only completed runs, no parcel trains (PEXP), only GENUINELY reported arrivals,
    |delay| plausible (-120..720), and delay == actual - scheduled (within 2 min).
  * Current stop i -> up to K later target stops of the SAME run, plus every later
    stop at a demo interchange (--always-target). Target = target delay - current delay,
    negative kept (trains recover). Features use only stops i and i-1.
  * Selection bias: completed runs only. Cancelled/diverted runs are handled by
    the live cancellation logic, not by this model.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from backend.predictors.features import FEATURES, make_features

NEEDED = ["train_number", "category", "start_date", "status", "seq", "station_code",
          "scheduled_arrival", "actual_arrival", "arrival_reported", "arrival_delay_min"]


def _to_epoch(series):
    import pandas as pd
    s = pd.to_datetime(series, errors="coerce")
    if getattr(s.dt, "tz", None) is None:          # card says IST; naive -> localise, never guess UTC
        s = s.dt.tz_localize("Asia/Kolkata")
    # Unit-independent (pandas may store ns, us or s): subtract the epoch, divide by 1 s.
    secs = (s - pd.Timestamp("1970-01-01", tz="UTC")) // pd.Timedelta(seconds=1)
    return secs.where(s.notna())


def make_examples(df, k_targets: int = 3, always_target=(), seed: int = 42,
                  completed_status: str = "completed", allow_unreported: bool = False):
    import pandas as pd
    rng = random.Random(seed)
    stats = {"rows_in": int(len(df))}
    missing = [c for c in NEEDED if c not in df.columns]
    if missing:
        raise ValueError(f"not the documented schema, missing columns: {missing}")
    if df["arrival_reported"].isna().all() and not allow_unreported:
        raise ValueError("arrival_reported is all null: this looks like the OLDER Kaggle-converted config. "
                         "Use the newer NTES config (default 'data/**'), or pass --allow-unreported knowingly.")
    stats["status_values"] = sorted(map(str, df["status"].dropna().unique()))[:20]
    df = df[df["status"].astype(str).str.lower().eq(completed_status)]
    df = df[df["category"].astype(str).str.upper().ne("PEXP")]
    df = df[df["arrival_reported"].eq(True)]
    df = df.dropna(subset=["scheduled_arrival", "actual_arrival", "arrival_delay_min"]).copy()
    df["sched_s"] = _to_epoch(df["scheduled_arrival"])
    df["act_s"] = _to_epoch(df["actual_arrival"])
    df = df.dropna(subset=["sched_s", "act_s"])
    d = df["arrival_delay_min"].astype(float)
    df = df[d.between(-120, 720)]
    consistent = ((df["act_s"] - df["sched_s"]) / 60.0 - df["arrival_delay_min"].astype(float)).abs() <= 2
    stats["dropped_inconsistent_delay"] = int((~consistent).sum())
    df = df[consistent]
    stats["rows_used"] = int(len(df))
    always = {s.upper() for s in always_target}
    rows = []
    for (train, start), run in df.groupby(["train_number", "start_date"], sort=True):
        run = run.sort_values("seq").drop_duplicates("seq")
        st = list(run.itertuples(index=False))
        run_end = int(max(r.act_s for r in st))
        for i, cur in enumerate(st[:-1]):
            prev = st[i - 1] if i else None
            later = list(range(i + 1, len(st)))
            pick = set(rng.sample(later, min(k_targets, len(later))))
            pick |= {j for j in later if str(st[j].station_code).upper() in always}
            for j in sorted(pick):
                dst = st[j]
                if dst.sched_s <= cur.sched_s:
                    continue
                f = make_features(str(train), str(cur.category or ""), str(cur.station_code), int(cur.sched_s),
                                  int(cur.act_s), float(cur.arrival_delay_min), str(dst.station_code),
                                  int(dst.sched_s), int(prev.act_s) if prev is not None else None,
                                  float(prev.arrival_delay_min) if prev is not None else None)
                f.update(run_date=str(start), run_end=run_end,
                         target=float(dst.arrival_delay_min) - float(cur.arrival_delay_min))
                rows.append(f)
    out = pd.DataFrame(rows, columns=FEATURES + ["run_date", "run_end", "target"])
    stats["examples"] = int(len(out))
    return out, stats


def main(argv=None):
    import pandas as pd
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--always-target", default="NDLS,ALJN,CNB,ON,LKO,BSB")
    ap.add_argument("--completed-status", default="completed")
    ap.add_argument("--allow-unreported", action="store_true")
    a = ap.parse_args(argv)
    cols = NEEDED
    frames = [pd.read_parquet(p, columns=cols) for p in a.parquet]   # process partitions; runs never split
    ex, stats = make_examples(pd.concat(frames, ignore_index=True), a.k, a.always_target.split(","),
                              completed_status=a.completed_status, allow_unreported=a.allow_unreported)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    ex.to_parquet(a.out, index=False)
    Path(a.out + ".stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))
    print(ex.head(10).to_string())        # inspect these by hand for leakage / overnight runs


if __name__ == "__main__":
    main()
