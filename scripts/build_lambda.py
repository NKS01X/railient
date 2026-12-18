"""Build reproducible ZIPs for Lambda Python 3.12 on Linux x86_64."""

from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
MIB = 1024 * 1024


def install(target):
    platforms = [
        "manylinux_2_28_x86_64",
        "manylinux_2_27_x86_64",
        "manylinux2014_x86_64",
        "manylinux_2_17_x86_64",
    ]
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--only-binary=:all:",
            "--no-compile",
            "--target",
            str(target),
            "--implementation",
            "cp",
            "--python-version",
            "312",
            "--abi",
            "cp312",
            *[f"--platform={platform}" for platform in platforms],
            "--no-deps",
            "-r",
            str(ROOT / "infra/requirements-lambda.txt"),
        ],
        check=True,
    )


def write_zip(file, entries):
    size = 0
    with zipfile.ZipFile(file, "w") as archive:
        for name, path in sorted(entries):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            data = path.read_bytes()
            size += len(data)
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    if file.stat().st_size >= 50 * MIB:
        raise ValueError(f"{file.name} exceeds Lambda's direct upload limit")
    print(f"{file.name}: {file.stat().st_size / MIB:.1f} MiB compressed, {size / MIB:.1f} MiB extracted")
    return size


def package(deps, out):
    app, scientific, booster = [], [], []
    for path in deps.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(deps)
        top = rel.parts[0]
        if top == "bin" or set(rel.parts) & {"__pycache__", "tests", "SelfTest"}:
            continue
        if top.startswith("scipy"):
            scientific.append(("python/" + rel.as_posix(), path))
        elif top.startswith(("xgboost", "numpy")):
            booster.append(("python/" + rel.as_posix(), path))
        else:
            app.append((rel.as_posix(), path))

    for pattern in [
        "backend/**/*.py",
        "data/scenarios/*.json",
        "data/corridor.json",
        "data/corridor_trains.json",
        "data/corridors.json",
        "data/station_tiers.json",
        "data/station_profiles.sample.json",
    ]:
        for path in ROOT.glob(pattern):
            app.append((path.relative_to(ROOT).as_posix(), path))
    for name in ("metadata.json", "delay_quantiles.json.xz"):
        path = ROOT / "ml/artifacts_eval" / name
        booster.append((path.relative_to(ROOT).as_posix(), path))
    size = write_zip(out / "lambda.zip", app)
    size += write_zip(out / "scipy.zip", scientific)
    size += write_zip(out / "predictor.zip", booster)
    if size >= 250 * MIB:
        raise ValueError(f"Combined poller package exceeds 250 MiB ({size / MIB:.1f} MiB)")


def build():
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder = Path(tmp)
        install(folder / "deps")
        package(folder / "deps", folder)
        for archive in folder.glob("*.zip"):
            archive.replace(BUILD / archive.name)


if __name__ == "__main__":
    build()
