# Integration boundaries

## Person 2: risk engine

`backend.handlers.risk_adapter` loads `backend.core.risk_engine.evaluate_trip` when present. This is a proposed narrow adapter, not a claim that Person 2 has already implemented this signature:

```python
def evaluate_trip(*, trip, observations, poll_metadata, now_epoch):
    # Adapt shared Trip / TrainObservation models and run RiskEngine + StateMachine.
    # Return JSON-compatible values; no boto3 in the domain engine.
    return {
        "state": "WATCH",
        "p_miss": 0.42,
        "eta_1_epoch": 0,  # replace with real projected arrival epoch
        "tau_min": 25,
        "consecutive_risk_ticks": 2,
        "consecutive_safe_ticks": 0,
    }
```

This example illustrates the shape only. `observations` contains leg 1 then leg 2, each with raw Person 1 data, observed time, platform, rolling history and source error. An absent observation is represented by an empty/error-bearing object, never a zero-minute delay. `poll_metadata` includes tier, exceptions and near-station poll health. Canonical states are SAFE, WATCH, AT_RISK, STALE, MISSED and CANCELLED. The adapter must evaluate freshness, cancellations, transfer uncertainty and hysteresis. Additional risk payload fields are preserved; `fallbacks` can be supplied directly or the worker can use Person 1's finder with `eta_1_epoch` and `tau_min`.

The replay factory currently expects `backend.providers.replay.ReplayDelayProvider`. Its proposed `apply_action(body, state_repo)` returns a simulated epoch. Implementing deterministic scenarios, the clock, and replay controls is Person 2's responsibility. The worker's scheduled entry point currently uses wall-clock time, so use demo ticks for replay until a shared simulated clock is wired.

## Remaining integration checks

1. Freeze the exact Person 2 model exports and risk adapter signature; do not duplicate domain types.
2. Verify NTES 0.1.3 live response shapes and TLS in Python 3.12 Lambda. The pinned library is intentionally preserved; do not assume a later release's TLS behavior exists in 0.1.3.
3. Add live train schedule ingestion, current date-specific runs, exception date validation and stale-on-error fallback for timetable META. Seeded route behavior is not proof of corridor-agnostic live support.
4. Confirm provider service-date semantics; board observations must match the origin date, not the interchange calendar date. Targeted calls must report meaningful station status. Validate real delay observations before enabling the schedule.
5. Integrate live delay overlay and exact horizon on fallbacks, cancellation handling, and probability/state-machine tests.
6. Confirm SNS subscribers, durable retry strategy, replay isolation, per-user access, and browser authentication before real deployment.
7. Integrate React with the API, exercise LocalStack and AWS, and verify complete end-to-end flows.

## Optional ML

The XGBoost model belongs behind the Person 2 delay projection interface. Do not train it in the Lambda or alter the Terraform packaging until inference memory and cold starts are measured. The current code includes no ML artifact or trained predictor.
