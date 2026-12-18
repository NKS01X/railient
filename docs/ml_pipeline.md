# ML pipeline and evaluation

## Dataset and feature contract

Historical station-level observations must distinguish scheduled from actual times, identify the train and origin service date, and retain reporting and run-quality flags. The training preparation module generates examples only using information available at the observation time. The shared feature module keeps inference aligned with training.

## Modeling

XGBoost quantile regression predicts a distribution of target delays rather than a single point estimate. Quantile ordering and interval coverage matter because the connection engine uses uncertainty in both train arrival and departure. The mathematical predictor remains available when model inputs or artifacts are unavailable.

## Evaluation and calibration

Use chronological held-out data, with journey identities kept intact. Compare pinball loss, median errors and interval coverage with persistence and the mathematical predictor. Assess winter/fog periods separately, and calibrate connection probabilities against actual outcomes. Synthetic examples test code paths and cannot establish real-world performance.

## Operational constraints

Training runs offline. The bundled evaluation model covers October through December and requires explicit seasonal opt-in for inference. Model rollout requires a reviewed evaluation report, compatible feature metadata, reliable fallback behavior, and separate measurement of inference package size, memory and cold start. See the [ML guide](../ml/README.md) for commands.
