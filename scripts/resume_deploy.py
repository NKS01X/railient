"""Resume an interrupted Lambda and Cognito rollout from the recovered working state."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from scripts.deploy import ROOT, aws_session, health, run
from scripts.finish_recovery import review
from scripts.recover_state import REGION, require


def main(api, pool, client):
    os.umask(0o077)
    require((ROOT / "infra/terraform.tfstate").is_file(), "Missing recovered local state")
    package = ROOT / "build/lambda.zip"
    digest = base64.b64encode(hashlib.sha256(package.read_bytes()).digest()).decode()
    tf = ("terraform", "-chdir=infra")
    env = aws_session()
    with tempfile.TemporaryDirectory() as directory:
        path = str(Path(directory) / "retry.plan")
        run(*tf, "plan", "-input=false", "-out=" + path, env=env, capture=True)
        plan = json.loads(run(*tf, "show", "-json", path, env=env, capture=True))
        review(plan, api, pool, client)
        if any(r["change"]["actions"] != ["no-op"] for r in plan["resource_changes"]
               if r["mode"] == "managed"):
            run(*tf, "apply", path, env=aws_session())

    def aws(*args):
        return run("aws", *args, "--region", REGION, "--no-cli-pager", "--output", "text",
                   capture=True).strip()

    for name in ("fog-mode-api", "fog-mode-poller"):
        aws("lambda", "wait", "function-updated-v2", "--function-name", name)
        actual = aws("lambda", "get-function-configuration", "--function-name", name,
                     "--query", "CodeSha256")
        require(actual == digest, f"{name} code differs from build/lambda.zip")
        print(name, "code verified")
    logo = aws("cognito-idp", "get-ui-customization", "--user-pool-id", pool,
               "--query", "UICustomization.ImageUrl")
    require(logo.startswith("https://"), "Cognito logo not confirmed")
    print("Cognito logo configured")
    health(f"https://{api}.execute-api.{REGION}.amazonaws.com")


if __name__ == "__main__":
    main(*sys.argv[1:])
