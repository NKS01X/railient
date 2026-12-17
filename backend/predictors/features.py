"""THE single feature definition, shared by training (ml/prepare.py) and live
inference (risk_engine). Pure Python - no pandas/numpy - so the Lambda doesn't
need them, and so train/serve can't drift apart.

Training anchor = a GENUINELY REPORTED arrival at a station before the target
(dataset: arrival_reported == True). Live anchor = the same thing: an NTES
"Train has arrived at X" report (StopReport), never a board ETA or a predicted time.

Deliberately NOT in schema fog-fq-1:
  * remaining_stops - the dataset counts every stop of the run, but the live
    corridor timetable omits non-corridor stops, so the same trip would produce
    different values at training and at inference (silent skew).
    remaining_sched_min carries the same signal and is computed identically.
  * any six-ping board drift - the model already learns progression from
    previous_delay/delay_slope; adding board drift would double count it.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Optional

from backend.core.timeutil import IST

FEATURE_SCHEMA_VERSION = "fog-fq-1"
CAT = ["train_number", "category", "current_station", "target_station"]
NUM = ["current_delay_min", "previous_delay_min", "delay_slope", "remaining_sched_min",
       "month", "hour", "weekday"]
FEATURES = CAT + NUM
ALPHAS = (0.1, 0.5, 0.9)
TARGET = "additional_arrival_delay_min"     # delay at target station - delay at current station
NAN = float("nan")


def make_features(train_number: str, category: str,
                  cur_station: str, cur_sched_arr: int, cur_actual_arr: int, cur_delay_min: float,
                  target_station: str, target_sched_arr: int,
                  prev_actual_arr: Optional[int] = None, prev_delay_min: Optional[float] = None) -> dict:
    """All times are epoch SECONDS. Identical for a historical row and a live report.

    delay_slope = (cur_delay - prev_delay) / minutes between the two ACTUAL arrivals
    (minutes of delay gained per minute of clock), NaN without a previous report.
    month/hour/weekday describe the TARGET's scheduled arrival in IST (weekday Mon=0).
    """
    slope = NAN
    if prev_actual_arr is not None and prev_delay_min is not None:
        elapsed = (cur_actual_arr - prev_actual_arr) / 60.0
        if elapsed > 0:
            slope = (cur_delay_min - prev_delay_min) / elapsed
    t = datetime.fromtimestamp(int(target_sched_arr), tz=IST)
    return {
        "train_number": str(train_number), "category": (category or "").upper(),
        "current_station": str(cur_station).upper(), "target_station": str(target_station).upper(),
        "current_delay_min": float(cur_delay_min),
        "previous_delay_min": NAN if prev_delay_min is None else float(prev_delay_min),
        "delay_slope": slope,
        "remaining_sched_min": (target_sched_arr - cur_sched_arr) / 60.0,
        "month": t.month, "hour": t.hour, "weekday": t.weekday(),
    }


def encode_row(f: dict, vocab: dict) -> list:
    """Categoricals -> index in the TRAINING vocabulary (NaN if unseen); numerics -> float."""
    row = []
    for c in CAT:
        v = str(f.get(c))
        row.append(float(vocab[c].index(v)) if v in vocab.get(c, []) else NAN)
    for c in NUM:
        v = f.get(c)
        row.append(NAN if v is None else float(v))
    return row


def feature_types() -> list:
    return ["c"] * len(CAT) + ["q"] * len(NUM)


def unseen_categories(f: dict, vocab: dict, keys=("category", "current_station", "target_station")) -> list:
    """Categories the model never saw. train_number may be unseen (new trains are
    common); stations/category must be known for the prediction to be trusted."""
    return [k for k in keys if str(f.get(k)) not in vocab.get(k, [])]


def is_finite(x) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
