"""XGBoost quantile predictor (inference only). Imports xgboost LAZILY so the
engine and its tests never need it. Load ONCE per Lambda environment:

    PREDICTOR = QuantilePredictor("ml/artifacts")      # module level
    ENGINE = RiskEngine(cfg, stations, predictor=PREDICTOR)

Artifacts (written by ml/train.py): delay_quantiles.json (booster), metadata.json
(vocab, features, schema version, alphas, training ranges, metrics).
Refuses to predict (PredictorUnavailable) when the schema differs, a station or
category was never seen in training, or the horizon/delay is outside the training
range: the engine then uses the mathematical projection and records why.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .features import (ALPHAS, CAT, FEATURE_SCHEMA_VERSION, FEATURES, NUM, encode_row, feature_types,
                       unseen_categories)
from .interface import PredictorUnavailable, QuantileOutput


REQUIRED_META = ("model_version", "feature_schema_version", "features", "alphas", "vocab", "ranges",
                 "months_seen", "conformal_widen_min", "xgboost_version")


def validate_metadata(meta) -> None:
    """Raise PredictorUnavailable unless metadata.json is complete and sane.
    NO_MODEL = missing/corrupt artifact; SCHEMA_MISMATCH = incompatible with this code."""
    if not isinstance(meta, dict):
        raise PredictorUnavailable("NO_MODEL", "metadata is not an object")
    missing = [k for k in REQUIRED_META if k not in meta]
    if missing:
        raise PredictorUnavailable("NO_MODEL", f"metadata missing {missing}")
    if meta["feature_schema_version"] != FEATURE_SCHEMA_VERSION or meta["features"] != FEATURES or \
            list(meta["alphas"]) != list(ALPHAS):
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
        if not isinstance(v, list) or len(v) != len(set(v)) or not all(isinstance(x, str) for x in v):
            raise PredictorUnavailable("NO_MODEL", f"vocab[{k}] must be a list of unique strings")
    ranges = meta["ranges"]
    if not isinstance(ranges, dict):
        raise PredictorUnavailable("NO_MODEL", "ranges must be an object")
    for k, r in ranges.items():
        if k not in NUM or not isinstance(r, list) or len(r) != 2 or \
                not all(isinstance(x, (int, float)) and math.isfinite(x) for x in r) or r[0] > r[1]:
            raise PredictorUnavailable("NO_MODEL", f"bad range for {k}: {r!r}")
    months = meta["months_seen"]
    if not isinstance(months, list) or not months or len(set(months)) != len(months) or \
            not all(isinstance(m, int) and 1 <= m <= 12 for m in months):
        raise PredictorUnavailable("NO_MODEL", f"bad months_seen: {months!r}")


def _major(v: str) -> str:
    return str(v).split(".")[0]


class QuantilePredictor:
    name = "xgboost-quantile"

    def __init__(self, artifact_dir: str):
        p = Path(artifact_dir)
        model_file = p / "delay_quantiles.json"
        try:
            self.meta = json.loads((p / "metadata.json").read_text())
        except (OSError, ValueError) as e:
            raise PredictorUnavailable("NO_MODEL", f"metadata.json: {e}")
        validate_metadata(self.meta)
        if not model_file.is_file() or model_file.stat().st_size == 0:
            raise PredictorUnavailable("NO_MODEL", f"{model_file.name} missing or empty")
        try:
            import xgboost as xgb   # lazy: only predictor users need it
        except ImportError as e:
            raise PredictorUnavailable("NO_MODEL", f"xgboost not installed: {e}")
        if _major(xgb.__version__) != _major(self.meta["xgboost_version"]):
            raise PredictorUnavailable("SCHEMA_MISMATCH", f"model trained with xgboost "
                                       f"{self.meta['xgboost_version']}, runtime has {xgb.__version__}")
        self._xgb = xgb
        try:
            self.model = xgb.Booster()
            self.model.load_model(str(model_file))
            n_out = int(self.model.num_features())
        except Exception as e:      # noqa: BLE001 - corrupt/incompatible file
            raise PredictorUnavailable("NO_MODEL", f"cannot load model: {type(e).__name__}: {e}")
        if n_out != len(FEATURES):
            raise PredictorUnavailable("SCHEMA_MISMATCH", f"model has {n_out} features, code has {len(FEATURES)}")
        self.vocab = self.meta["vocab"]
        self.ranges = self.meta["ranges"]
        self.widen = float(self.meta["conformal_widen_min"])   # CQR calibration from training (>= 0)
        self.model_version = self.meta["model_version"]
        self.feature_schema_version = FEATURE_SCHEMA_VERSION

    def predict(self, features: dict) -> QuantileOutput:
        unseen = unseen_categories(features, self.vocab)
        if unseen:
            raise PredictorUnavailable("UNSEEN_CATEGORY", ",".join(unseen))
        months = self.meta.get("months_seen")
        if months and int(features.get("month", 0)) not in months:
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


def load_predictor(artifact_dir: str):
    """(predictor, None) or (None, reason). Use this at Lambda init: a missing,
    corrupt or incompatible artifact must never crash the poller - the engine then
    records fallback_reason "NO_MODEL" and uses the mathematical projection."""
    try:
        return QuantilePredictor(artifact_dir), None
    except PredictorUnavailable as e:
        return None, f"{e.reason}: {e.detail}"
