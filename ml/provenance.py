"""Where training data came from, carried from download to model artifact.

Every data file the ML pipeline writes has a sidecar `<file>.provenance.json`;
ml/train.py copies it into metadata.json["data_provenance"], and the live
QuantilePredictor REFUSES a model whose data is not "real" unless explicitly
allowed (tests, evaluation). So a model trained on synthetic data cannot drive
production decisions by accident, and its metrics can't be mistaken for
real-world evidence.

kind:
  "real"        downloaded by ml/fetch_dataset.py from a PINNED Hugging Face
                revision (commit sha), with per-file sha256 and the licence.
  "unverified"  local files of unknown origin (no manifest). Not evidence.
  "synthetic"   ml/make_synthetic.py output. Logic tests only. Not evidence.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable, Optional

KINDS = ("real", "unverified", "synthetic")
SUFFIX = ".provenance.json"
NOT_EVIDENCE = ("NOT REAL-WORLD EVIDENCE: these numbers come from {kind} data and say nothing about how "
                "the model performs on real trains.")


def sidecar(path) -> Path:
    return Path(str(path) + SUFFIX)


def sha256_file(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def file_manifest(paths: Iterable) -> list:
    return [{"path": str(p), "bytes": Path(p).stat().st_size, "sha256": sha256_file(p)} for p in paths]


def synthetic(generator: str = "ml.make_synthetic", **params) -> dict:
    return {"kind": "synthetic", "generator": generator, "params": params,
            "warning": NOT_EVIDENCE.format(kind="synthetic")}


def write(path, prov: dict) -> Path:
    if prov.get("kind") not in KINDS:
        raise ValueError(f"provenance kind must be one of {KINDS}")
    p = sidecar(path)
    p.write_text(json.dumps(dict(prov, sha256=sha256_file(path)), indent=1, default=str), encoding="utf-8")
    return p


def read(path) -> Optional[dict]:
    p = sidecar(path)
    if not p.exists():
        return None
    prov = json.loads(p.read_text(encoding="utf-8"))
    if prov.get("kind") not in KINDS:
        raise ValueError(f"{p}: unknown provenance kind {prov.get('kind')!r}")
    return prov


def combine(provs: list, inputs: list) -> dict:
    """Provenance of a file derived from several inputs: the WEAKEST kind wins."""
    kinds = [p.get("kind") if p else "unverified" for p in provs]
    for k in ("synthetic", "unverified", "real"):
        if k in kinds:
            kind = k
            break
    else:
        kind = "unverified"
    out = {"kind": kind, "inputs": [{"file": str(i), "provenance": p} for i, p in zip(inputs, provs)]}
    if kind != "real":
        out["warning"] = NOT_EVIDENCE.format(kind=kind)
    return out


def is_real(prov: Optional[dict]) -> bool:
    return bool(prov) and prov.get("kind") == "real"
