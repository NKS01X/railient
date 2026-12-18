# Machine learning

The optional quantile predictor estimates uncertainty in future railway delays. The mathematical risk engine remains the default; the ML pipeline is separate from the AWS Lambda dependencies.

## Pipeline

- `prepare.py` converts historical station-level Parquet records into observation-to-target examples, preserving journey identity and target timestamps.
- `train.py` fits XGBoost quantile regressors, evaluates chronological splits and writes model artifacts and metadata.
- `evaluate.py` compares learned quantiles with mathematical and persistence baselines and checks interval coverage.
- `make_synthetic.py` generates schema-compatible synthetic railway observations for pipeline smoke tests.
- `../backend/predictors/` defines the inference interface, feature schema and quantile distribution.

## Offline experiment

Create a separate Python environment compatible with the pinned requirements and run commands from the repository root.

```bash
python -m pip install -r ml/requirements.txt
python -m ml.make_synthetic ml/work/synthetic.parquet --trains 30 --days 60
python -m ml.prepare ml/work/synthetic.parquet --out ml/work/examples.parquet
python -m ml.train ml/work/examples.parquet --out ml/artifacts
python -m ml.evaluate ml/work/examples.parquet --artifacts ml/artifacts
```

Synthetic results validate pipeline mechanics, not railway prediction accuracy. For real experiments, use the documented schema of the historical delay dataset, filter unreported observations, split by time and journey, and report pinball loss and quantile coverage on held-out data. A small synthetic dataset may not support all chronological split requirements; increase the date range if needed.

## Artifacts and rollout

No trained weights are committed. Keep raw datasets, temporary work files and generated models outside source control unless a reviewed release explicitly includes them. Enable hybrid inference only after real held-out evaluation establishes an improvement over the mathematical baseline. Keep inference out of the default Lambda package until deployment size, memory and cold-start costs have been measured.

See [pipeline details](../docs/ml_pipeline.md) and [risk engine reference](../docs/risk_engine.md).
