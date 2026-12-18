"""Predictor interface: the engine depends on THIS, never on XGBoost.

A predictor maps the shared feature dict (features.make_features) to three
quantiles of the ADDITIONAL arrival delay at the target station. It must raise
PredictorUnavailable (with a short machine-readable reason) whenever it shouldn't
be trusted - the engine then falls back to the mathematical projection.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class PredictorUnavailable(Exception):
    """reason codes: NO_MODEL, SCHEMA_MISMATCH, UNSEEN_CATEGORY, OUT_OF_RANGE,
    INVALID_OUTPUT, MODEL_ERROR."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


@dataclass
class QuantileOutput:
    q10: float                    # ADDITIONAL delay quantiles (minutes), already sorted
    q50: float
    q90: float
    crossing_repaired: bool = False
    model_version: str = ""
    feature_schema_version: str = ""
    extra: dict = field(default_factory=dict)


@runtime_checkable
class DelayPredictor(Protocol):
    name: str
    model_version: str
    feature_schema_version: str

    def predict(self, features: dict) -> QuantileOutput:
        ...


class StaticPredictor:
    """Deterministic predictor for tests, demos and shadow-mode plumbing checks:
    returns fixed additional-delay quantiles. NOT a model."""
    name = "static"

    def __init__(self, q10=0.0, q50=5.0, q90=15.0, model_version="static-0", schema=None):
        from .features import FEATURE_SCHEMA_VERSION
        self.q = (q10, q50, q90)
        self.model_version = model_version
        self.feature_schema_version = schema or FEATURE_SCHEMA_VERSION

    def predict(self, features: dict) -> QuantileOutput:
        q = sorted(self.q)
        return QuantileOutput(*q, crossing_repaired=list(self.q) != q, model_version=self.model_version,
                              feature_schema_version=self.feature_schema_version)
