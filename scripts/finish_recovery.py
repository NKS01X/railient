"""Verify a staged local recovery, promote it and offer only a reviewed, limited apply."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from scripts.deploy import ROOT, aws_session
from scripts.recover_state import require, CLIENT, POOL, API


def review(plan, api, pool, client):
    allowed = {
        'aws_lambda_function.app["api"]': ["update"],
        'aws_lambda_function.app["poller"]': ["update"],
        "aws_cognito_user_pool_ui_customization.web[0]": ["create"],
    }
    changes = {
        r["address"]: r["change"]
        for r in plan["resource_changes"]
        if r["mode"] == "managed"
    }
    for address, expected in ((API, api), (POOL, pool), (CLIENT, client)):
        change = changes[address]
        require(
            change["actions"] == ["no-op"] and change["after"]["id"] == expected,
            f"Unexpected identity or change at {address}",
        )
    for address, change in changes.items():
        actions = change["actions"]
        if actions == ["no-op"]:
            continue
        print(address, actions)
        require(allowed.get(address) == actions, f"Unexpected plan at {address}")
        if actions == ["create"]:
            require(change["after"]["user_pool_id"] == pool, "Wrong branding target")
        else:
            before, after = change["before"], change["after"]
            require(
                before["function_name"] == "fog-mode-" + address.split('"')[1],
                "Unexpected Lambda function",
            )
            for key in (
                "environment",
                "role",
                "handler",
                "runtime",
                "memory_size",
                "timeout",
            ):
                require(
                    before.get(key) == after.get(key),
                    f"Unexpected Lambda change in {key}",
                )


def main():
    _, directory, api, pool, client = sys.argv
    os.umask(0o077)
    folder = Path(directory).resolve()
    source = ROOT / "infra"
    staged = folder / "infra"
    candidate = staged / "terraform.tfstate"
    original = source / "terraform.tfstate"
    backup = (folder / "before.tfstate").read_bytes()
    require(original.read_bytes() == backup, "Working state changed since recovery")
    require(
        json.loads(backup)["lineage"] == json.loads(candidate.read_bytes())["lineage"],
        "State lineage mismatch",
    )
    env = aws_session()
    require(
        not any(
            k.startswith("TF_CLI_ARGS") or k in ("TF_DATA_DIR", "TF_WORKSPACE")
            for k in env
        ),
        "Use the default Terraform workspace",
    )

    def tf(cwd, *args, capture=False):
        return subprocess.run(
            ["terraform", *args],
            cwd=cwd,
            env=env,
            check=True,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    def checked_plan(cwd, name):
        path = str(folder / name)
        tf(cwd, "plan", "-input=false", "-no-color", "-out=" + path, capture=True)
        plan = json.loads(tf(cwd, "show", "-json", path, capture=True))
        review(plan, api, pool, client)
        return path

    for cwd in (source, staged):
        require(
            tf(cwd, "workspace", "show", capture=True).strip() == b"default",
            "Unexpected workspace",
        )
    shutil.copyfile(source / "cognito.tf", staged / "cognito.tf")
    checked_plan(staged, "preview.plan")
    require(original.read_bytes() == backup, "Working state changed during recovery")
    tf(source, "state", "push", str(candidate))
    print("Recovered local state. Original backup:", folder / "before.tfstate")
    path = checked_plan(source, "verified.plan")
    if input("Type yes to deploy the listed changes to AWS: ") == "yes":
        tf(source, "apply", path)


if __name__ == "__main__":
    main()
