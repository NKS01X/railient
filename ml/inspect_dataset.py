"""Look at downloaded raw Parquet files BEFORE preparing them (PDF step 1:
verify fields, units, provenance and coverage).

    python -m ml.inspect_dataset data/hf

Reads every *.parquet under the directory (or the files given) and prints:
schema, row counts, status values, reporting-flag shares, start_date coverage
by calendar month, complete runs, delay percentiles, and the provenance
manifest if present. Read-only: it changes nothing.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def summarise(df, manifest=None) -> dict:
    import pandas as pd
    out = {"rows": int(len(df)), "columns": {c: str(t) for c, t in df.dtypes.items()}}
    if manifest:
        out["provenance"] = {k: manifest.get(k) for k in ("kind", "source", "license", "partial_download",
                                                          "files_in_config")}
        out["provenance"]["files_downloaded"] = len(manifest.get("files", []))
    if not len(df):
        return out
    out["status_counts"] = {str(k): int(v) for k, v in df["status"].value_counts(dropna=False).items()}
    for f in ("arrival_reported", "departure_reported"):
        if f in df:
            vc = df[f].value_counts(dropna=False)
            out[f"{f}_share"] = {str(k): round(float(v) / len(df), 4) for k, v in vc.items()}
    sd = pd.to_datetime(df["start_date"], errors="coerce")
    out["start_date_range"] = [str(sd.min().date()), str(sd.max().date())]
    runs = df.assign(_sd=sd.dt.date).groupby(["train_number", "_sd"])
    run_status = runs["status"].first()
    out["runs_total"] = int(len(run_status))
    out["runs_completed"] = int((run_status.astype(str).str.lower() == "completed").sum())
    rep = df[df.get("arrival_reported").eq(True)] if "arrival_reported" in df else df.iloc[0:0]
    per_run_rep = rep.assign(_sd=pd.to_datetime(rep["start_date"]).dt.date).groupby(["train_number", "_sd"]).size()
    out["completed_runs_with_2plus_reported_arrivals"] = int(
        per_run_rep.reindex(run_status[run_status.astype(str).str.lower() == "completed"].index).fillna(0).ge(2).sum())
    months = sd.dt.to_period("M").value_counts().sort_index()
    out["runs_by_start_month"] = {str(k): int(v) for k, v in
                                  df.assign(_m=sd.dt.to_period("M"), _sd=sd.dt.date)
                                  .drop_duplicates(["train_number", "_sd"])["_m"].value_counts().sort_index().items()}
    out["rows_by_start_month"] = {str(k): int(v) for k, v in months.items()}
    out["calendar_months_present"] = sorted({int(m) for m in sd.dt.month.dropna().unique()})
    d = pd.to_numeric(rep["arrival_delay_min"], errors="coerce").dropna()
    if len(d):
        out["reported_arrival_delay_min"] = {"p50": float(d.quantile(.5)), "p90": float(d.quantile(.9)),
                                             "p99": float(d.quantile(.99)), "p999": float(d.quantile(.999)),
                                             "max": float(d.max()), "min": float(d.min()),
                                             "rows_above_720": int((d > 720).sum())}
    out["distinct_trains"] = int(df["train_number"].nunique())
    out["distinct_stations"] = int(df["station_code"].nunique())
    out["empty_category_rows"] = int(df["category"].isna().sum() + (df["category"].astype(str) == "").sum())
    return out


def main(argv=None):
    import pandas as pd
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", help="a directory from ml.fetch_dataset, or parquet files")
    a = ap.parse_args(argv)
    files, manifest = [], None
    for p in map(Path, a.paths):
        if p.is_dir():
            files += sorted(p.rglob("*.parquet"))
            if (p / "provenance.json").exists():
                manifest = json.loads((p / "provenance.json").read_text())
        else:
            files.append(p)
    if not files:
        raise SystemExit("no parquet files found")
    df = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    s = summarise(df, manifest)
    s["files_read"] = len(files)
    print(json.dumps(s, indent=1, default=str))
    print("\nfirst rows:")
    with pd.option_context("display.width", 220, "display.max_columns", 30):
        print(df.head(8).to_string())


if __name__ == "__main__":
    main()
