"""Download the real historical dataset REPRODUCIBLY, with provenance.

    pip install -r requirements-ml.txt
    python -m ml.fetch_dataset --list                       # show configs, licence, revision
    python -m ml.fetch_dataset --config <NTES config name> --out data/hf
    python -m ml.prepare data/hf/<files>.parquet --provenance data/hf/provenance.json --out ml/work/examples.parquet

Source: Hugging Face dataset pjay-in/indian-railways-delays.
Facts below are from its dataset card as read on 2026-10-13 (re-check with --list):
  * licence field: cc-by-4.0  -> attribution required (see README "Data licence").
  * config "2026-10-10_": NTES-collected runs (arrival_reported flags present).
    Named "2026-10-10_" (open-ended from 2026-10-10; the card's sample rows start
    2026-10-07), so it holds FEWER THAN 12 MONTHS until about October 2027 -> ml/train.py refuses a deployable model from it
    (use --evaluation-only for a real-data evaluation of the months it covers).
  * config "2025-02-08_2026-02-07": converted from a Kaggle dataset (MIT,
    (c) rxydenxd, upstream source not stated), arrival_reported null ->
    ml/prepare.py refuses it.

What this script guarantees
  * The revision is PINNED: "main" is resolved to a commit sha once, and every
    file is downloaded at that sha. The sha, the file list with sizes and sha256,
    the card's licence and configs, and the fetch time go into provenance.json.
  * File paths come from the card's own `configs` mapping - nothing is guessed.
  * Nothing is substituted if the download fails: it raises.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import time
from pathlib import Path

from ml.provenance import file_manifest

REPO = "pjay-in/indian-railways-delays"


def _card(info) -> dict:
    cd = getattr(info, "card_data", None) or getattr(info, "cardData", None) or {}
    if hasattr(cd, "to_dict"):
        cd = cd.to_dict()
    return dict(cd)


def config_patterns(card: dict, config: str) -> list:
    for c in card.get("configs") or []:
        if c.get("config_name") == config:
            df = c.get("data_files")
            out = []
            for item in (df if isinstance(df, list) else [df]):
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict):
                    p = item.get("path")
                    out.extend(p if isinstance(p, list) else [p])
            return [p for p in out if p]
    names = [c.get("config_name") for c in card.get("configs") or []]
    raise ValueError(f"config {config!r} not on the dataset card; available: {names}")


def matches(path: str, pattern: str) -> bool:
    """Hugging Face data_files globs: "**/" means ZERO or more folders. Plain
    fnmatch needs at least one, so "data/**/*.parquet" missed "data/x.parquet"."""
    variants = {pattern}
    while any("**/" in v for v in variants):
        variants = {w for v in variants for w in (v.replace("**/", "", 1), v.replace("**/", "*/", 1))
                    } | {v for v in variants if "**/" not in v}
        if len(variants) > 64:
            break
    return any(fnmatch.fnmatchcase(path, v) for v in variants) or fnmatch.fnmatchcase(path, pattern)


def is_parquet(path) -> bool:
    """Genuine Parquet: 'PAR1' magic at both ends (not an HTML error page or LFS pointer)."""
    with open(path, "rb") as fh:
        head = fh.read(4)
        fh.seek(0, 2)
        if fh.tell() < 12:
            return False
        fh.seek(-4, 2)
        return head == b"PAR1" and fh.read(4) == b"PAR1"


def describe(api, repo: str = REPO, revision: str = "main", list_files: bool = False) -> dict:
    info = api.dataset_info(repo, revision=revision)
    card = _card(info)
    out = {"repo": repo, "requested_revision": revision, "sha": info.sha, "license": card.get("license"),
           "configs": {c.get("config_name"): config_patterns(card, c.get("config_name"))
                       for c in card.get("configs") or []}}
    if list_files:
        sizes = {}
        try:
            for e in api.list_repo_tree(repo, recursive=True, revision=info.sha, repo_type="dataset"):
                if getattr(e, "size", None) is not None:
                    sizes[e.path] = e.size
        except Exception:                                  # sizes are a nicety
            sizes = {f: None for f in api.list_repo_files(repo, repo_type="dataset", revision=info.sha)}
        out["files"] = {}
        for name, pats in out["configs"].items():
            fs = sorted(f for f in sizes if any(matches(f, p) for p in pats))
            mb = sum(sizes[f] or 0 for f in fs) / 1e6
            out["files"][name] = {"count": len(fs), "total_mb": round(mb, 1), "first": fs[:3], "last": fs[-3:]}
    return out


def fetch(api, download, config: str, out: str, repo: str = REPO, revision: str = "main",
          max_files: int = 0) -> dict:
    """api: huggingface_hub.HfApi(); download: huggingface_hub.hf_hub_download."""
    d = describe(api, repo, revision)
    sha = d["sha"]
    patterns = d["configs"].get(config)
    if patterns is None:
        raise ValueError(f"config {config!r} not on the dataset card; available: {list(d['configs'])}")
    files = [f for f in api.list_repo_files(repo, repo_type="dataset", revision=sha)
             if any(matches(f, p) for p in patterns)]
    if not files:
        raise RuntimeError(f"no files match {patterns} at {sha}")
    n_total = len(files)
    files = sorted(files)[: max_files or None]
    outp = Path(out)
    outp.mkdir(parents=True, exist_ok=True)
    local = [download(repo_id=repo, filename=f, repo_type="dataset", revision=sha, local_dir=str(outp))
             for f in files]
    bad = [p for p in local if str(p).endswith(".parquet") and not is_parquet(p)]
    if bad:
        raise RuntimeError(f"not genuine Parquet (no PAR1 magic): {bad[:5]}")
    prov = {"kind": "real", "source": {"hub": "huggingface", "repo": repo, "revision": sha,
                                       "requested_revision": revision, "config": config, "patterns": patterns},
            "license": d["license"],
            "attribution": f"Data: {repo} (Hugging Face), licence {d['license']} per its dataset card; "
                           f"collected from NTES (National Train Enquiry System, CRIS).",
            "partial_download": bool(max_files), "fetched_at": int(time.time()),
            "files_in_config": n_total, "parquet_magic_verified": True,
            "files": file_manifest(local)}
    (outp / "provenance.json").write_text(json.dumps(prov, indent=1), encoding="utf-8")
    return prov


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--config")
    ap.add_argument("--out", default="data/hf")
    ap.add_argument("--revision", default="main")
    ap.add_argument("--max-files", type=int, default=0, help="for a quick look only (marked partial)")
    a = ap.parse_args(argv)
    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi()
    if a.list or not a.config:
        print(json.dumps(describe(api, REPO, a.revision, list_files=True), indent=1))
        return
    prov = fetch(api, hf_hub_download, a.config, a.out, REPO, a.revision, a.max_files)
    print(json.dumps({k: prov[k] for k in ("source", "license", "partial_download")}, indent=1))
    print(f"{len(prov['files'])} files -> {a.out}/provenance.json")


if __name__ == "__main__":
    main()
