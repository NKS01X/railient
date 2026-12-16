"""Factory helper returning the configured DelayProvider ('live' or 'replay')."""

from __future__ import annotations

from typing import Any, Literal

from backend.providers.base import DelayProvider
from backend.providers.ntes_live import NTESLiveProvider


def get_provider(mode: Literal["live", "replay"], **kwargs: Any) -> DelayProvider:
    """Instantiate a DelayProvider for `mode` ('live' or 'replay')."""
    if mode == "live":
        return NTESLiveProvider(**kwargs)
    if mode == "replay":
        try:
            from backend.providers.replay import ReplayDelayProvider  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "ReplayDelayProvider (Person 2: backend/providers/replay.py) is not installed yet."
            ) from exc
        return ReplayDelayProvider(**kwargs)
    raise ValueError(f"Unsupported DelayProvider mode: {mode!r}")
