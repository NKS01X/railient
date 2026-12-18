"""Smoke test extracted Lambda artifacts on Linux x86_64, isolated from host packages."""

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from scripts.build_lambda import BUILD


def main():
    with tempfile.TemporaryDirectory() as tmp:
        task = Path(tmp) / "task"
        opt = Path(tmp) / "opt"
        for name, dest in [("lambda", task), ("scipy", opt), ("predictor", opt)]:
            with zipfile.ZipFile(BUILD / f"{name}.zip") as archive:
                archive.extractall(dest)
        env = dict(
            os.environ,
            PYTHONPATH=str(opt / "python"),
            FOG_MODEL_DIR=str(opt / "ml/artifacts_eval"),
            FOG_SEASONAL_ML="true",
            FOG_PREDICTION_MODE="hybrid",
            OMP_NUM_THREADS="2",
            OPENBLAS_NUM_THREADS="1",
        )
        subprocess.run(
            [
                sys.executable,
                "-S",
                "-c",
                """
from backend.handlers.trip_api import handler
from backend.handlers.poller_worker import run_cycle
from backend.providers.railway import Railway
from backend.predictors.runtime import engine_from_env
from backend.predictors.features import make_features
from backend.core.timeutil import ist_epoch
from backend.core.timetable_repo import JsonTimetableRepo
assert handler({"httpMethod":"GET", "path":"/health"})["statusCode"] == 200
assert JsonTimetableRepo().list_trains()
Railway()
engine, status = engine_from_env()
assert engine.predictor, status
t = ist_epoch("2026-12-21", "07:45")
q = engine.predictor.predict(make_features("12004","SHT","ALJN",t,t+1800,30,"CNB",ist_epoch("2026-12-21","11:23")))
assert -28 < q.q10 < q.q50 < q.q90 < 31
print(status, q.q10, q.q50, q.q90)
""",
            ],
            env=env,
            cwd=task,
            check=True,
        )


if __name__ == "__main__":
    main()
