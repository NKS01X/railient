"""Load the optional ML predictor ONCE per process (Lambda container), not per request.

    # module level of the poller / risk Lambda (runs at cold start only):
    from backend.predictors.runtime import engine_from_env
    ENGINE, MODEL_STATUS = engine_from_env(stations)

    def handler(event, context):
        ev = ENGINE.evaluate(...)          # no model loading here

Environment:
  FOG_MODEL_DIR        artifact directory (metadata.json + delay_quantiles.json)
  FOG_PREDICTION_MODE  mathematical | shadow | hybrid   (via EngineConfig.from_env)
  FOG_ENGINE_CONFIG    JSON overrides                     (via EngineConfig.from_env)
With no FOG_MODEL_DIR, or any problem with the artifact, the engine runs on
the mathematical predictor and MODEL_STATUS says why (log it once).
"""

from __future__ import annotations

import logging
from pathlib import Path
import os
import threading
from typing import Optional

LOG = logging.getLogger(__name__)
_LOCK = threading.Lock()
_CACHE: dict = {}


def get_predictor(artifact_dir: Optional[str] = None, *, seasonal=False) -> tuple:
    """(predictor or None, status). Cached per artifact_dir for the process lifetime."""
    d = artifact_dir if artifact_dir is not None else os.environ.get("FOG_MODEL_DIR", "")
    key = (d, seasonal)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]
        if not d:
            res = (None, "NO_MODEL: FOG_MODEL_DIR not set")
        else:
            from backend.predictors.quantile_predictor import load_predictor

            pred, reason = load_predictor(d, seasonal=seasonal)
            res = (pred, "loaded " + pred.model_version) if pred else (None, reason)
        LOG.info("delay predictor: %s", res[1])
        _CACHE[key] = res
        return res


def engine_from_env(stations=None, environ=None):
    """(RiskEngine, model_status) built from the environment, model loaded once."""
    from backend.core.config import EngineConfig
    from backend.core.risk_engine import RiskEngine

    env = os.environ if environ is None else environ
    cfg = EngineConfig.from_env(env)
    seasonal = env.get("FOG_SEASONAL_ML", "").lower() == "true"
    default_dir = str(Path(__file__).resolve().parents[2] / "ml/artifacts_eval") if seasonal else ""
    if cfg.prediction.mode == "mathematical":
        pred, status = None, "mathematical mode: no model loaded"
    else:
        pred, status = get_predictor(env.get("FOG_MODEL_DIR", default_dir), seasonal=seasonal)
    return RiskEngine(cfg, stations, predictor=pred), status
