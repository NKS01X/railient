# Quantile delay prediction

Fog Mode uses the mathematical risk engine by default. The optional XGBoost predictor estimates the 10th, 50th and 90th percentiles of **additional arrival delay in minutes** from a reported stop to the target. A negative value means the train recovers time. The engine adds these estimates to the current delay.

## Run the bundled model offline

From the repository root, install `python -m pip install -r ml/requirements.txt` in a separate environment. The following example uses train 12004 from ALJN to CNB with a 30-minute delay and no previous report.

```python
from backend.core.timeutil import ist_epoch
from backend.predictors.features import make_features
from backend.predictors.quantile_predictor import QuantilePredictor

model = QuantilePredictor("ml/artifacts_eval", allow_evaluation_only=True)
scheduled = ist_epoch("2026-12-21", "07:45")
features = make_features("12004", "SHT", "ALJN", scheduled, scheduled + 30 * 60,
                         30, "CNB", ist_epoch("2026-12-21", "11:23"))
print(model.predict(features))
```

The expected additional delays are approximately −27.24, −1.03 and 30.74 minutes. This example checks loading and inference. It has no observed outcome for measuring accuracy.

Model `fq-20261218-292e46d846ce` is **evaluation only**. The training partition contains October, November and December. Live loading rejects it even in shadow mode. The original 189,831,282-byte JSON is losslessly compressed as `delay_quantiles.json.xz`. The loader checks the uncompressed SHA-256 against `metadata.json`. The metadata retains the original feature order, vocabularies, split dates, calibration, metrics and source file hashes. File paths are relative to the dataset directory.

The supplied metadata credits [pjay-in/indian-railways-delays](https://huggingface.co/datasets/pjay-in/indian-railways-delays/tree/2539816776e66a0212e5ae294d8ef5ebf8f9e0ef), collected from NTES (CRIS), under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Training used filtered station reports converted into stop-to-target examples. Raw records are excluded.

## Train and evaluate

For a synthetic pipeline check, run the following commands. Synthetic results cannot establish performance on real trains.

```bash
python -m ml.make_synthetic ml/work/synthetic.parquet --trains 2 --days 90
python -m ml.prepare ml/work/synthetic.parquet --out ml/work/examples.parquet
python -m ml.train ml/work/examples.parquet --check
python -m ml.train ml/work/examples.parquet --out ml/artifacts --evaluation-only --rounds 10
python -m ml.evaluate ml/work/examples.parquet --artifacts ml/artifacts
```

To repeat the historical workflow, use a clean download directory. Each daily partition must contain complete runs. The download manifest pins the source revision and records per-file hashes and licensing. Preparation normalizes identifiers, removes duplicates and excludes runs with conflicting stop records. Keep the provenance sidecar with the prepared examples.

```bash
python -m ml.fetch_dataset --config 2026-10-10_ --revision 2539816776e66a0212e5ae294d8ef5ebf8f9e0ef --out data/hf
python -m ml.inspect_dataset data/hf
python -m ml.prepare data/hf --provenance data/hf/provenance.json --k 1 --out ml/work/examples.parquet
python -m ml.train ml/work/examples.parquet --check --train-end 2026-12-08 --test-start 2026-12-13
python -m ml.train ml/work/examples.parquet --evaluation-only --train-end 2026-12-08 --test-start 2026-12-13 --max-depth 5 --lr 0.1 --max-cat-threshold 16 --rounds 180 --out ml/artifacts
python -m ml.evaluate ml/work/examples.parquet --artifacts ml/artifacts
```

Training purges runs that overlap chronological boundaries. Evaluation writes `evaluation_report.json` with refusal counts and compares usable rows against the mathematical, persistence and slope baselines. Check the example hash and test period before interpreting coverage or pinball loss. The metrics bundled with the model came from its original training run.

## Optional inference

Use `engine, status = backend.predictors.runtime.engine_from_env(stations)` at startup. The replay CLI uses this factory. Set `FOG_PREDICTION_MODE` to `shadow` or `hybrid` and `FOG_MODEL_DIR` to a separately trained artifact directory. The factory caches the load result per directory for the process lifetime. Restart after replacing artifacts. The default mathematical mode skips model loading.

Live artifacts require real-data provenance, all twelve months in the training partition, compatible schema and weights, and training without `--evaluation-only`. Missing or rejected models and unavailable inputs leave decisions on the mathematical projection. Shadow mode records valid predictions without changing decisions. Review held-out performance before enabling hybrid mode. Lambda packaging and deployment are separate.

See the [pipeline overview](../docs/ml_pipeline.md) and [risk engine reference](../docs/risk_engine.md).
