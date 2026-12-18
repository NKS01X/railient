"""Build an optional, faster local runtime copy of the exact bundled booster."""
import hashlib
import lzma
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.predictors.quantile_predictor import QuantilePredictor, SEASONAL_UBJ_SHA


def prepare(destination):
    source = Path(__file__).resolve().parent / "artifacts_eval"
    predictor = QuantilePredictor(str(source), seasonal=True)
    payload = predictor.model.save_raw(raw_format="ubj")
    if hashlib.sha256(payload).hexdigest() != SEASONAL_UBJ_SHA:
        raise ValueError("Unexpected booster encoding. Use the pinned XGBoost version.")
    target = Path(destination)
    target.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=target) as tmp:
        model = Path(tmp) / "seasonal.ubj.xz"
        model.write_bytes(lzma.compress(payload, preset=1))
        metadata = Path(tmp) / "metadata.json"
        metadata.write_bytes((source / "metadata.json").read_bytes())
        model.replace(target / model.name)
        metadata.replace(target / metadata.name)


if __name__ == "__main__":
    prepare("ml/work/seasonal")
