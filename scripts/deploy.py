"""Run from the checkout with python3.12 -m scripts.deploy [build|plan|deploy]."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import tempfile
import zipfile
from urllib.request import urlopen

from scripts.build_lambda import BUILD, ROOT, build


def run(*args, env=None, capture=False):
    return subprocess.run(
        args, cwd=ROOT, env=env, check=True, text=True, stdout=subprocess.PIPE if capture else None
    ).stdout


def aws_session():
    # Bridge AWS CLI login profiles to providers that predate console login support.
    # Pass temporary credentials to child processes only, never to Terraform variables.
    data = json.loads(
        run("aws", "configure", "export-credentials", "--format", "process", "--no-cli-pager", capture=True)
    )
    env = os.environ.copy()
    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN", "AWS_SECURITY_TOKEN"):
        env.pop(key, None)
    env.update(AWS_ACCESS_KEY_ID=data["AccessKeyId"], AWS_SECRET_ACCESS_KEY=data["SecretAccessKey"])
    if data.get("SessionToken"):
        env["AWS_SESSION_TOKEN"] = data["SessionToken"]
    identity = json.loads(
        run(
            "aws",
            "sts",
            "get-caller-identity",
            "--region",
            "ap-south-1",
            "--output",
            "json",
            "--no-cli-pager",
            env=env,
            capture=True,
        )
    )
    print(f"Deploying as {identity['Arn']}. Review the Terraform plan before approving.", flush=True)
    return env


def health(url):
    for attempt in range(8):
        try:
            with urlopen(url + "/health", timeout=6) as response:
                if json.load(response).get("status") == "ok":
                    print(f"Health check passed. API endpoint: {url}")
                    return
        except (OSError, ValueError):
            pass
        if attempt < 7:
            time.sleep(4)
    raise RuntimeError(f"Resources applied, but health check failed. Check {url}/health and API logs.")


def deploy(action):
    build()
    tf = ("terraform", "-chdir=infra")
    run(*tf, "init", "-input=false")
    run(*tf, "validate")
    if action == "build":
        return
    env = aws_session()
    if action == "plan":
        run(*tf, "plan", "-input=false", env=env)
        return
    # Interactive apply shows the plan and asks for approval on changes.
    run(*tf, "apply", env=env)
    outputs = json.loads(run(*tf, "output", "-json", env=env, capture=True))
    values = {k: v["value"] for k, v in outputs.items()}
    with tempfile.TemporaryDirectory(dir=BUILD) as sdk:
        # Reuse only platform-independent SDK packages from the Lambda build.
        with zipfile.ZipFile(BUILD / "lambda.zip") as archive:
            modules = {"boto3", "botocore", "s3transfer", "urllib3", "dateutil", "jmespath", "tzdata"}
            archive.extractall(sdk, [name for name in archive.namelist() if name.split("/")[0] in modules])
        run(
            sys.executable,
            "-S",
            "-m",
            "scripts.seed_dynamodb",
            "--missing-only",
            "--region",
            values["region"],
            "--timetable-table",
            values["timetable_table"],
            "--station-state-table",
            values["station_state_table"],
            env=dict(env, PYTHONPATH=sdk),
        )
    health(values["api_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="deploy", choices=["build", "plan", "deploy"])
    args = parser.parse_args()
    for tool in ["terraform"] if args.action == "build" else ["terraform", "aws"]:
        if not shutil.which(tool):
            parser.error(f"Install {tool} and add it to PATH.")
    if sys.version_info[:2] != (3, 12):
        parser.error("Run with Python 3.12")
    try:
        deploy(args.action)
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc.cmd[0]} failed (exit {exc.returncode}). Check the output above and rerun.")
    except (RuntimeError, ValueError, OSError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
