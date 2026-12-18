"""Build training examples from the Indian Railways delays dataset (Hugging Face
pjay-in/indian-railways-delays), using the SAME feature function as live inference.

    python -m ml.prepare data/hf/<files>.parquet --provenance data/hf/provenance.json --out ml/work/examples.parquet

Writes <out> plus <out>.stats.json (every drop counted) and <out>.provenance.json
("real" only with the manifest from ml/fetch_dataset.py; local files without it
are "unverified"; ml/make_synthetic.py output is "synthetic").

Rules (each one is a deliberate decision - see README "ML upgrade"):
  * NEWER config only (NTES-collected, has arrival_reported). Files whose
    arrival_reported is entirely null (the older Kaggle conversion) are REFUSED
    unless --allow-unreported (not recommended).
  * Normalised identities: train_number -> 5-digit string, station_code ->
    upper-case, start_date -> ISO date (the RUN identity, with train_number).
    Rows that can't be normalised are dropped and counted.
  * Duplicates: identical (train, start_date, seq) rows are collapsed; a run with
    CONFLICTING duplicates is dropped whole (we can't tell which is right).
  * Only completed runs, no parcel trains (PEXP), only GENUINELY reported arrivals,
    and delay == actual - scheduled (within 2 min).
  * TRAINING delay filter (a data-quality POLICY, separate from the live parser):
    arrival delays above 720 min are excluded, as in the PDF's starter
    prepare.py (the dataset publisher also dropped runs with a delay over 12 h
    from its older config). Below -120 min is excluded as implausible early
    running (our addition). Change with --max-delay-min / --min-delay-min.
    The predictor refuses inputs outside its training range and the
    mathematical engine handles them.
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


TRAIN_MAX_DELAY_MIN = 720.0     # PDF p.4 project policy (historical training only)
TRAIN_MIN_DELAY_MIN = -120.0    # implausible early running (our addition)


def make_examples(df, k_targets: int = 3, always_target=(), seed: int = 42,
                  completed_status: str = "completed", allow_unreported: bool = False,
                  max_delay_min: float = TRAIN_MAX_DELAY_MIN, min_delay_min: float = TRAIN_MIN_DELAY_MIN):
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
    df, norm = normalise(df)
    stats.update(norm)
    df = df[df["status"].astype(str).str.lower().eq(completed_status)]
    df = df[df["category"].astype(str).str.upper().ne("PEXP")]
    df = df[df["arrival_reported"].eq(True)]
    df = df.dropna(subset=["scheduled_arrival", "actual_arrival", "arrival_delay_min"]).copy()
    df["sched_s"] = _to_epoch(df["scheduled_arrival"])
    df["act_s"] = _to_epoch(df["actual_arrival"])
    df = df.dropna(subset=["sched_s", "act_s"])
    d = df["arrival_delay_min"].astype(float)
    if len(d):
        stats["delay_percentiles_min"] = {q: float(d.quantile(float(q))) for q in ("0.5", "0.9", "0.99", "0.999")}
        stats["delay_max_min"], stats["delay_min_min"] = float(d.max()), float(d.min())
    in_bounds = d.between(min_delay_min, max_delay_min)
    stats["dropped_out_of_bounds"] = int((~in_bounds).sum())
    stats["dropped_above_max"] = int((d > max_delay_min).sum())
    stats["training_delay_filter_min"] = [min_delay_min, max_delay_min]
    df = df[in_bounds]
    consistent = ((df["act_s"] - df["sched_s"]) / 60.0 - df["arrival_delay_min"].astype(float)).abs() <= 2
    stats["dropped_inconsistent_delay"] = int((~consistent).sum())
    df = df[consistent]
    stats["rows_used"] = int(len(df))
    always = {s.upper() for s in always_target}
    rows = []
    for (train, start), run in df.groupby(["train_number", "start_date"], sort=True):
        run = run.sort_values("seq")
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


def normalise(df):
    """Identity columns -> canonical form; exact duplicates collapsed; runs with
    conflicting duplicates dropped. Returns (df, counts)."""
    import pandas as pd
    n0 = len(df)
    df = df.copy()
    tn = df["train_number"].astype("string").str.strip()
    tn = tn.where(~tn.str.fullmatch(r"\d{1,5}").fillna(False), tn.str.zfill(5))
    df["train_number"] = tn
    df["station_code"] = df["station_code"].astype("string").str.strip().str.upper()
    sd = pd.to_datetime(df["start_date"], errors="coerce")
    df["start_date"] = sd.dt.date.astype("string")
    ok = tn.str.fullmatch(r"\d{5}").fillna(False) & df["station_code"].str.fullmatch(r"[A-Z]{1,6}").fillna(False) \
        & sd.notna() & pd.to_numeric(df["seq"], errors="coerce").notna()
    bad_identity = int((~ok).sum())
    df = df[ok].copy()
    df["seq"] = pd.to_numeric(df["seq"])
    key = ["train_number", "start_date", "seq"]
    vals = [c for c in ("category", "station_code", "scheduled_arrival", "actual_arrival", "arrival_delay_min",
                        "arrival_reported", "status") if c in df.columns]
    exact = df.duplicated(key + vals, keep="first")
    df = df[~exact]
    conflict_keys = df[df.duplicated(key, keep=False)][["train_number", "start_date"]].drop_duplicates()
    n_conflict_runs = len(conflict_keys)
    if n_conflict_runs:
        m = df.merge(conflict_keys.assign(_c=1), on=["train_number", "start_date"], how="left")
        df = df[m["_c"].isna().to_numpy()]
    return df, {"rows_before_normalise": int(n0), "dropped_bad_identity": bad_identity,
                "dropped_exact_duplicates": int(exact.sum()), "dropped_runs_conflicting_duplicates": int(n_conflict_runs)}


def _merge_stats(agg: dict, st: dict) -> dict:
    if not agg:
        out = dict(st)
        out.pop("delay_percentiles_min", None)  # Per-file percentiles cannot be summed.
        out["status_values"] = set(st.get("status_values", []))
        return out
    for k in ("rows_in", "rows_before_normalise", "dropped_bad_identity", "dropped_exact_duplicates",
              "dropped_runs_conflicting_duplicates", "dropped_out_of_bounds", "dropped_above_max",
              "dropped_inconsistent_delay", "rows_used", "examples"):
        agg[k] = agg.get(k, 0) + st.get(k, 0)
    agg["status_values"] |= set(st.get("status_values", []))
    if "delay_max_min" in st:
        agg["delay_max_min"] = max(agg.get("delay_max_min", float("-inf")), st["delay_max_min"])
    if "delay_min_min" in st:
        agg["delay_min_min"] = min(agg.get("delay_min_min", float("inf")), st["delay_min_min"])
    return agg


def main(argv=None):
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq
    from ml import provenance as pv
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet", nargs="+", help="parquet files and/or directories (searched recursively)")
    ap.add_argument("--provenance", help="provenance.json written by ml/fetch_dataset.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--always-target", default="NDLS,ALJN,CNB,ON,LKO,BSB")
    ap.add_argument("--completed-status", default="completed")
    ap.add_argument("--allow-unreported", action="store_true")
    ap.add_argument("--max-delay-min", type=float, default=TRAIN_MAX_DELAY_MIN,
                    help="historical training filter (PDF policy: 720)")
    ap.add_argument("--min-delay-min", type=float, default=TRAIN_MIN_DELAY_MIN)
    ap.add_argument("--show", type=int, default=12, help="print this many examples (incl. overnight ones)")
    a = ap.parse_args(argv)
    cols = NEEDED
    files = []
    for p in map(Path, a.parquet):
        files += sorted(p.rglob("*.parquet")) if p.is_dir() else [p]
    if not files:
        raise SystemExit("no parquet files found")
    a.parquet = [str(f) for f in files]
    print(f"reading {len(files)} parquet files")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    always = a.always_target.split(",")
    # Process partitions sequentially so multi-million-row datasets never OOM.
    # Each input partition must contain complete runs.
    writer = None
    agg_stats: dict = {}
    sample_chunks = []
    if len(a.parquet) == 1:
        ex, stats = make_examples(pd.read_parquet(a.parquet[0], columns=cols), a.k, always,
                                  completed_status=a.completed_status, allow_unreported=a.allow_unreported,
                                  max_delay_min=a.max_delay_min, min_delay_min=a.min_delay_min)
        ex.to_parquet(a.out, index=False)
        sample_chunks.append(ex)
    else:
        schema = pa.schema([
            ("train_number", pa.string()),
            ("category", pa.string()),
            ("current_station", pa.string()),
            ("target_station", pa.string()),
            ("current_delay_min", pa.float64()),
            ("previous_delay_min", pa.float64()),
            ("delay_slope", pa.float64()),
            ("remaining_sched_min", pa.float64()),
            ("month", pa.int64()),
            ("hour", pa.int64()),
            ("weekday", pa.int64()),
            ("run_date", pa.string()),
            ("run_end", pa.int64()),
            ("target", pa.float64()),
        ])
        for idx, p in enumerate(a.parquet, start=1):
            raw_part = pd.read_parquet(p, columns=cols)
            ex_part, st_part = make_examples(
                raw_part, a.k, always, seed=42 + idx,
                completed_status=a.completed_status, allow_unreported=a.allow_unreported,
                max_delay_min=a.max_delay_min, min_delay_min=a.min_delay_min,
            )
            agg_stats = _merge_stats(agg_stats, st_part)
            if len(ex_part):
                tbl = pa.Table.from_pandas(ex_part, schema=schema, preserve_index=False)
                if writer is None:
                    writer = pq.ParquetWriter(a.out, schema)
                writer.write_table(tbl)
                if len(sample_chunks) < 10 or idx % 10 == 0:
                    sample_chunks.append(ex_part.sample(min(200, len(ex_part)), random_state=idx))
            if idx % 10 == 0 or idx == len(a.parquet):
                print(f"  [{idx}/{len(a.parquet)}] examples={agg_stats.get('examples', 0)}")
        if writer is not None:
            writer.close()
        else:
            pd.DataFrame(columns=FEATURES + ["run_date", "run_end", "target"]).to_parquet(a.out, index=False)
        agg_stats["status_values"] = sorted(agg_stats.get("status_values", []))
        stats = agg_stats
    Path(a.out + ".stats.json").write_text(json.dumps(stats, indent=1))
    pv.write(a.out, input_provenance(a.parquet, a.provenance, params={
        "k": a.k, "always_target": a.always_target, "completed_status": a.completed_status,
        "allow_unreported": a.allow_unreported, "max_delay_min": a.max_delay_min,
        "min_delay_min": a.min_delay_min}, stats=stats))
    print(json.dumps(stats, indent=1))
    ex_sample = pd.concat(sample_chunks, ignore_index=True) if sample_chunks else pd.DataFrame()
    show_examples(ex_sample, a.show)


def show_examples(ex, n: int = 12, seed: int = 0) -> None:
    """Print examples for MANUAL inspection (PDF step 2): a random spread plus the
    longest-horizon ones (overnight runs). Check: features use only the current
    and previous stop; target = target delay - current delay, negatives kept."""
    import pandas as pd
    if not len(ex):
        print("no examples")
        return
    cols = ["run_date", "train_number", "current_station", "target_station", "current_delay_min",
            "previous_delay_min", "delay_slope", "remaining_sched_min", "month", "hour", "weekday", "target"]
    cols = [c for c in cols if c in ex.columns]
    pick = pd.concat([ex.sample(min(n, len(ex)), random_state=seed),
                      ex.nlargest(min(3, len(ex)), "remaining_sched_min")]).drop_duplicates()
    with pd.option_context("display.width", 200, "display.max_columns", 30):
        print(pick[cols].to_string())
    print(f"examples={len(ex)}  negative targets (recovery) kept: {int((ex.target < 0).sum())}  "
          f"overnight (horizon > 12 h): {int((ex.remaining_sched_min > 720).sum())}")


def input_provenance(paths, manifest_path=None, params=None, stats=None) -> dict:
    """"real" only if EVERY input file is listed, with the same sha256, in the
    fetch_dataset manifest. Otherwise the weakest kind among the inputs."""
    from ml import provenance as pv
    out = None
    if manifest_path:
        man = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        listed = {Path(f["path"]).resolve(): f["sha256"] for f in man.get("files", [])}
        mismatched = [str(p) for p in paths if listed.get(Path(p).resolve()) != pv.sha256_file(p)]
        if man.get("kind") == "real" and not mismatched:
            out = {"kind": "real", "source": man.get("source"), "license": man.get("license"),
                   "attribution": man.get("attribution"), "partial_download": man.get("partial_download"),
                   "files": [f for f in man["files"] if Path(f["path"]).resolve() in {Path(p).resolve() for p in paths}]}
        else:
            out = {"kind": "unverified", "reason": f"inputs not in the manifest or changed: {mismatched[:5]}",
                   "files": pv.file_manifest(paths), "warning": pv.NOT_EVIDENCE.format(kind="unverified")}
    if out is None:
        out = pv.combine([pv.read(p) for p in paths], list(paths))
        if out["kind"] == "real":
            out.update(kind="unverified", warning=pv.NOT_EVIDENCE.format(kind="unverified"))
        out["files"] = pv.file_manifest(paths)
    out["prepare"] = {"params": params or {}, "stats": stats or {}}
    return out


if __name__ == "__main__":
    main()
