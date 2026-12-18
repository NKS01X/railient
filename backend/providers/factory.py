"""Factory helper returning the configured DelayProvider ('live' or 'replay')."""

from __future__ import annotations

from typing import Any, Literal

from backend.providers.replay import ReplayProvider
from backend.providers.ntes_live import NTESLiveProvider


def get_provider(mode: Literal["live", "replay"], **kwargs: Any) -> NTESLiveProvider | ReplayProvider:
    """Instantiate a DelayProvider for `mode` ('live' or 'replay')."""
    if mode == "live":
        return NTESLiveProvider(**kwargs)
    if mode == "replay":
        from pathlib import Path
        from backend.providers.replay import load_scenario

        if "scenario" not in kwargs:
            kwargs["scenario"] = load_scenario(
                Path(__file__).resolve().parents[2] / "data/scenarios/demo_story.json"
            )
        return ReplayProvider(**kwargs)
    raise ValueError(f"Unsupported DelayProvider mode: {mode!r}")
