"""Optional XGBoost predictor for additional delay in minutes.

Use runtime.engine_from_env for live decisions. Training writes metadata.json
and delay_quantiles.json. The bundled offline model uses lossless XZ compression.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from pathlib import Path

from .features import (ALPHAS, CAT, FEATURE_SCHEMA_VERSION, FEATURES, NUM, TARGET, encode_row,
                       feature_types, is_finite, unseen_categories)
from .interface import PredictorUnavailable, QuantileOutput


REQUIRED_META = ("model_version", "feature_schema_version", "features", "alphas", "vocab", "ranges",
                 "months_seen", "conformal_widen_min", "xgboost_version", "split", "rows", "data_provenance")
PROVENANCE_KINDS = ("real", "unverified", "synthetic")


def validate_metadata(meta) -> None:
    """Raise PredictorUnavailable unless metadata.json is complete and sane.
    NO_MODEL = missing/corrupt artifact; SCHEMA_MISMATCH = incompatible with this code."""
    if not isinstance(meta, dict):
        raise PredictorUnavailable("NO_MODEL", "metadata is not an object")
    missing = [k for k in REQUIRED_META if k not in meta]
    if missing:
        raise PredictorUnavailable("NO_MODEL", f"metadata missing {missing}")
    if meta["feature_schema_version"] != FEATURE_SCHEMA_VERSION or meta["features"] != FEATURES or \
            meta["alphas"] != list(ALPHAS) or meta.get("target") != TARGET:
        raise PredictorUnavailable("SCHEMA_MISMATCH",
                                   f"model {meta['feature_schema_version']} vs code {FEATURE_SCHEMA_VERSION}")
    if not isinstance(meta["model_version"], str) or not meta["model_version"]:
        raise PredictorUnavailable("NO_MODEL", "empty model_version")
    w = meta["conformal_widen_min"]
    if not isinstance(w, (int, float)) or isinstance(w, bool) or not math.isfinite(w) or w < 0:
        raise PredictorUnavailable("NO_MODEL", f"conformal_widen_min must be finite and >= 0, got {w!r}")
    vocab = meta["vocab"]
    if not isinstance(vocab, dict) or set(vocab) != set(CAT):
        raise PredictorUnavailable("NO_MODEL", "vocab must have exactly the categorical features")
    for k, v in vocab.items():
        if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v) or len(v) != len(set(v)):
            raise PredictorUnavailable("NO_MODEL", f"vocab[{k}] must be a list of unique strings")
    ranges = meta["ranges"]
    if not isinstance(ranges, dict) or not {"remaining_sched_min", "current_delay_min"} <= ranges.keys():
        raise PredictorUnavailable("NO_MODEL", "missing required training ranges")
    for k, r in ranges.items():
        if k not in NUM or not isinstance(r, list) or len(r) != 2 or \
                not all(isinstance(x, (int, float)) and math.isfinite(x) for x in r) or r[0] > r[1]:
            raise PredictorUnavailable("NO_MODEL", f"bad range for {k}: {r!r}")
    months = meta["months_seen"]
    if (not isinstance(months, list) or not months or not all(type(m) is int and 1 <= m <= 12 for m in months)
            or len(set(months)) != len(months)):
        raise PredictorUnavailable("NO_MODEL", f"bad months_seen: {months!r}")
    if not isinstance(meta.get("evaluation_only"), bool):
        raise PredictorUnavailable("NO_MODEL", "missing or invalid evaluation_only flag")
    split, rows = meta["split"], meta["rows"]
    try:
        a, b = date.fromisoformat(split["train_end"]), date.fromisoformat(split["test_start"])
        if not a < b:
            raise ValueError("train_end must be before test_start")
    except (TypeError, KeyError, ValueError) as e:
        raise PredictorUnavailable("NO_MODEL", f"bad split metadata: {e}")
    if not isinstance(rows, dict) or not all(type(rows.get(k)) is int and rows[k] > 0
                                             for k in ("train", "val", "test")):
        raise PredictorUnavailable("NO_MODEL", f"bad rows metadata: {rows!r}")
    prov = meta["data_provenance"]
    if not isinstance(prov, dict) or prov.get("kind") not in PROVENANCE_KINDS:
        raise PredictorUnavailable("NO_MODEL", f"data_provenance must say real|unverified|synthetic, got {prov!r}")


def _major(v: str) -> str:
    return str(v).split(".")[0]


# XGBoost 3.4.1 save_raw(raw_format="ubj") of the reviewed, bundled booster.
SEASONAL_UBJ_SHA = "c6c4959ddcb4fcf3657050b89d722e1737f0231e96b2bf79b2fc170560ee8ec7"


class QuantilePredictor:
    """allow_synthetic / allow_evaluation_only are for TESTS and ml/evaluate.py.
    Production loading (load_predictor defaults) accepts only models trained on
    data with provenance "real" and not marked evaluation_only:
      SYNTHETIC_MODEL   - trained on synthetic or unverified data
      EVALUATION_ONLY   - trained without all 12 months (--evaluation-only)"""
    name = "xgboost-quantile"

    def __init__(self, artifact_dir: str, allow_synthetic: bool = False,
                 allow_evaluation_only: bool = False, *, seasonal: bool = False):
        p = Path(artifact_dir)
        model_file = p / "delay_quantiles.json"
        try:
            raw_meta = (p / "metadata.json").read_bytes()
            self.meta = json.loads(raw_meta)
        except (OSError, ValueError) as e:
            raise PredictorUnavailable("NO_MODEL", f"metadata.json: {e}")
        validate_metadata(self.meta)
        kind = self.meta["data_provenance"]["kind"]
        if kind != "real" and not allow_synthetic:
            raise PredictorUnavailable("SYNTHETIC_MODEL", f"model was trained on {kind} data; "
                                       f"not loadable for live decisions")
        if seasonal:
            # Permit exactly the reviewed model and encoding. Its existing month check uses target IST.
            expected = "af4419ceca585989bb728f8f904aada72f2bac6b8ab8e1fae8bfe848296a27cf"
            if hashlib.sha256(raw_meta.replace(b"\r\n", b"\n")).hexdigest() != expected:
                raise PredictorUnavailable("SCHEMA_MISMATCH", "unrecognized seasonal artifact")
            allow_evaluation_only = True
        if not allow_evaluation_only and (self.meta["evaluation_only"] or len(self.meta["months_seen"]) != 12):
            raise PredictorUnavailable("EVALUATION_ONLY", "offline artifact or incomplete month coverage")
        expected_sha = self.meta.get("model_sha256")
        if seasonal and (p / "seasonal.ubj.xz").is_file():
            model_file = p / "seasonal.ubj.xz"
            expected_sha = SEASONAL_UBJ_SHA
        elif not model_file.is_file():
            model_file = p / "delay_quantiles.json.xz"
        if not model_file.is_file():
            raise PredictorUnavailable("NO_MODEL", f"{model_file.name} missing or empty")
        try:
            import xgboost as xgb   # lazy: only predictor users need it
        except (ImportError, OSError) as e:
            raise PredictorUnavailable("NO_MODEL", f"xgboost not installed: {e}")
        if _major(xgb.__version__) != _major(self.meta["xgboost_version"]):
            raise PredictorUnavailable("SCHEMA_MISMATCH", f"model trained with xgboost "
                                       f"{self.meta['xgboost_version']}, runtime has {xgb.__version__}")
        self._xgb = xgb
        try:
            self.model = xgb.Booster()
            if model_file.suffix == ".xz":
                # The bundled JSON exceeds GitHub's file limit. Load it without writing to the checkout.
                import lzma
                with lzma.open(model_file) as stream:
                    payload = bytearray()
                    while chunk := stream.read(1024 * 1024):
                        payload.extend(chunk)
            else:
                payload = bytearray(model_file.read_bytes())
            if not payload or hashlib.sha256(payload).hexdigest() != expected_sha:
                raise ValueError("empty model or SHA-256 mismatch")
            self.model.load_model(payload)
            objective = json.loads(self.model.save_config())["learner"]["objective"]
            alphas = objective.get("quantile_loss_param", {}).get("quantile_alpha", "[]")
            if isinstance(alphas, str):
                alphas = json.loads(alphas)
        except Exception as e:      # noqa: BLE001 - corrupt/incompatible file
            raise PredictorUnavailable("NO_MODEL", f"cannot load model: {type(e).__name__}: {e}")
        if (self.model.feature_names != FEATURES or self.model.feature_types != feature_types()
                or objective["name"] != "reg:quantileerror"
                or alphas != list(ALPHAS)):
            raise PredictorUnavailable("SCHEMA_MISMATCH", "incompatible booster features or objective")
        self.vocab = self.meta["vocab"]
        self.ranges = self.meta["ranges"]
        self.widen = float(self.meta["conformal_widen_min"])   # CQR calibration from training (>= 0)
        self.model_version = self.meta["model_version"]
        self.feature_schema_version = FEATURE_SCHEMA_VERSION

    def predict(self, features: dict) -> QuantileOutput:
        # The previous stop and slope can legitimately be absent at the first report.
        for key in CAT:
            if not isinstance(features.get(key), str) or not features[key].strip():
                raise PredictorUnavailable("MISSING_INPUT", key)
        for key in ("current_delay_min", "remaining_sched_min", "month", "hour", "weekday"):
            value = features.get(key)
            if isinstance(value, bool) or not is_finite(value):
                raise PredictorUnavailable("MISSING_INPUT", key)
        for key, valid in (("month", range(1, 13)), ("hour", range(24)), ("weekday", range(7))):
            if features[key] not in valid:
                raise PredictorUnavailable("OUT_OF_RANGE", key)
        unseen = unseen_categories(features, self.vocab)
        if unseen:
            raise PredictorUnavailable("UNSEEN_CATEGORY", ",".join(unseen))
        if features["month"] not in self.meta["months_seen"]:
            raise PredictorUnavailable("OUT_OF_RANGE", f"month {features.get('month')} not in training data")
        for k, (lo, hi) in self.ranges.items():
            v = features.get(k)
            if isinstance(v, (int, float)) and math.isfinite(v) and not (lo <= v <= hi):
                raise PredictorUnavailable("OUT_OF_RANGE", f"{k}={v} outside [{lo}, {hi}]")
        try:
            dm = self._xgb.DMatrix([encode_row(features, self.vocab)], feature_names=FEATURES,
                                   feature_types=feature_types(), enable_categorical=True,
                                   missing=float("nan"))
            raw = [float(x) for x in self.model.predict(dm)[0]]
        except Exception as e:      # noqa: BLE001
            raise PredictorUnavailable("MODEL_ERROR", f"{type(e).__name__}: {e}")
        if len(raw) != 3 or not all(math.isfinite(x) for x in raw):
            raise PredictorUnavailable("INVALID_OUTPUT", str(raw))
        q = sorted(raw)
        crossing = q != raw
        q = [q[0] - self.widen, q[1], q[2] + self.widen]
        return QuantileOutput(*q, crossing_repaired=crossing, model_version=self.model_version,
                              feature_schema_version=FEATURE_SCHEMA_VERSION,
                              extra={"conformal_widen_min": self.widen})


def load_predictor(artifact_dir: str, **kw):
    """(predictor, None) or (None, reason). Use this at Lambda init (once - see
    backend/predictors/runtime.py): a missing, corrupt, incompatible, synthetic or
    evaluation-only artifact never crashes the poller; the engine then records
    fallback_reason "NO_MODEL" and uses the mathematical projection."""
    try:
        return QuantilePredictor(artifact_dir, **kw), None
    except PredictorUnavailable as e:
        return None, f"{e.reason}: {e.detail}"
    except Exception as e:
        # The optional dependency or a malformed artifact must never break engine startup.
        return None, f"NO_MODEL: {type(e).__name__}: {e}"
