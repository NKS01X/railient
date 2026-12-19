"""Stage recovery of a local Railient state after an interrupted second deployment."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from scripts.deploy import ROOT, aws_session

POOL = "aws_cognito_user_pool.web[0]"
API = "aws_apigatewayv2_api.http"
SERVER = "aws_cognito_resource_server.web[0]"
CLIENT = "aws_cognito_user_pool_client.web[0]"
AUTH = "aws_apigatewayv2_authorizer.web[0]"
STAGE = "aws_apigatewayv2_stage.default"
REGION = "ap-south-1"


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def check_state(state, args, account):
    resources = {}
    for resource in state["resources"]:
        if resource["mode"] != "managed" or "module" in resource:
            continue
        for instance in resource["instances"]:
            key = resource["type"] + "." + resource["name"]
            if "index_key" in instance:
                key += f"[{json.dumps(instance['index_key'])}]"
            require(key not in resources, f"Multiple state entries for {key}")
            resources[key] = instance["attributes"]
    expected = {
        POOL: ("id", args.duplicate_pool),
        API: ("id", args.duplicate_api),
        SERVER: ("user_pool_id", args.duplicate_pool),
        CLIENT: ("user_pool_id", args.duplicate_pool),
        AUTH: ("api_id", args.duplicate_api),
        STAGE: ("api_id", args.duplicate_api),
    }
    for address, (field, value) in expected.items():
        require(
            resources.get(address, {}).get(field) == value,
            f"Unexpected binding at {address}",
        )
    for key in ("api", "poller"):
        arn = resources.get(f'aws_lambda_function.app["{key}"]', {}).get("arn")
        require(
            arn == f"arn:aws:lambda:{REGION}:{account}:function:fog-mode-{key}",
            "Account, region or Lambda mismatch",
        )
    return resources


def imports(args, aws, account):
    api, pool = args.api, args.pool
    gateway = "apigatewayv2"
    cognito = "cognito-idp"
    domain = aws(cognito, "describe-user-pool", "--user-pool-id", pool)["UserPool"][
        "Domain"
    ]
    routes = aws(gateway, "get-routes", "--api-id", api)["Items"]
    targets = {r["Target"] for r in routes}
    auths = {r.get("AuthorizerId") for r in routes if r["RouteKey"] != "GET /health"}
    require(
        len(targets) == len(auths) == 1 and None not in auths,
        "Unexpected API configuration",
    )
    authorizer = auths.pop()
    jwt = aws(
        gateway, "get-authorizer", "--api-id", api, "--authorizer-id", authorizer
    )["JwtConfiguration"]
    require(
        jwt["Issuer"] == f"https://cognito-idp.{REGION}.amazonaws.com/{pool}"
        and jwt["Audience"] == [args.client],
        "API issuer or audience mismatch",
    )
    result = {
        POOL: pool,
        SERVER: pool + "|railient",
        CLIENT: pool + "/" + args.client,
        "aws_cognito_user_pool_domain.web[0]": domain,
        API: api,
        AUTH: api + "/" + authorizer,
        STAGE: api + "/$default",
        "aws_apigatewayv2_integration.lambda": api + "/" + targets.pop().split("/")[-1],
    }
    for route in routes:
        result[f"aws_apigatewayv2_route.routes[{json.dumps(route['RouteKey'])}]"] = (
            api + "/" + route["RouteId"]
        )
    ui = aws(cognito, "get-ui-customization", "--user-pool-id", pool).get(
        "UICustomization", {}
    )
    if ui.get("CSS") or ui.get("ImageUrl"):
        result["aws_cognito_user_pool_ui_customization.web[0]"] = pool + ",ALL"
    for key, permission, sid in (
        ("api", "gateway", "AllowHttpApi"),
        ("poller", "events", "AllowEventBridge"),
    ):
        role = "fog-mode-" + key
        policy = role + "-data"
        if (
            policy
            in aws("iam", "list-role-policies", "--role-name", role)["PolicyNames"]
        ):
            result[f'aws_iam_role_policy.data["{key}"]'] = role + ":" + policy
        logs = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
        attached = aws("iam", "list-attached-role-policies", "--role-name", role)[
            "AttachedPolicies"
        ]
        if any(p["PolicyArn"] == logs for p in attached):
            result[f'aws_iam_role_policy_attachment.logs["{key}"]'] = role + "/" + logs
        policy_doc = aws("lambda", "get-policy", "--function-name", role)
        if any(
            s.get("Sid") == sid for s in json.loads(policy_doc["Policy"])["Statement"]
        ):
            result["aws_lambda_permission." + permission] = role + "/" + sid
    targets = aws("events", "list-targets-by-rule", "--rule", "fog-mode-poller")[
        "Targets"
    ]
    if any(t["Id"] == "poller" for t in targets):
        result["aws_cloudwatch_event_target.poller"] = "fog-mode-poller/poller"
    if any(
        b["BudgetName"] == "fog-mode-monthly"
        for b in aws("budgets", "describe-budgets", "--account-id", account)["Budgets"]
    ):
        result["aws_budgets_budget.monthly[0]"] = account + ":fog-mode-monthly"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("api", "pool", "client", "duplicate-api", "duplicate-pool"):
        parser.add_argument("--" + flag, required=True)
    args = parser.parse_args()
    require(
        args.api != args.duplicate_api and args.pool != args.duplicate_pool,
        "Expected distinct IDs",
    )
    os.umask(0o077)
    env = aws_session()
    require(
        not any(
            k.startswith("TF_CLI_ARGS") or k in ("TF_DATA_DIR", "TF_WORKSPACE")
            for k in env
        ),
        "Use a clean default Terraform workspace",
    )

    def aws(*command):
        return json.loads(
            subprocess.check_output(
                [
                    "aws",
                    *command,
                    "--region",
                    "us-east-1" if command[0] == "budgets" else REGION,
                    "--output",
                    "json",
                    "--no-cli-pager",
                ],
                env=env,
            )
        )

    source = ROOT / "infra"
    original = source / "terraform.tfstate"
    snapshot = original.read_bytes()
    account = aws("sts", "get-caller-identity")["Account"]
    resources = check_state(json.loads(snapshot), args, account)
    bindings = imports(args, aws, account)
    detach = [AUTH, STAGE, API, CLIENT, SERVER, POOL]
    require(
        not (set(resources) & set(bindings) - set(detach)),
        "Unexpected partial imports. Review state first.",
    )
    directory = Path(tempfile.mkdtemp(prefix="railient-recovery-", dir=Path.home()))
    print(f"Private recovery directory: {directory}", flush=True)
    stage = directory / "infra"
    stage.mkdir()
    for pattern in (
        "*.tf",
        "*.tfvars",
        "*.tfvars.json",
        "*.css",
        ".terraform.lock.hcl",
    ):
        for file in source.glob(pattern):
            shutil.copyfile(file, stage / file.name)
    for name in ("web", "build"):
        (directory / name).symlink_to(ROOT / name, target_is_directory=True)
    (directory / "before.tfstate").write_bytes(snapshot)
    (stage / "terraform.tfstate").write_bytes(snapshot)

    def tf(*command):
        subprocess.run(["terraform", *command], check=True, cwd=stage, env=env)

    # A new working directory and disabled backend keep all writes in the copy.
    tf("init", "-backend=false", "-input=false", "-lockfile=readonly")
    tf("state", "rm", *detach)
    for address, identifier in bindings.items():
        tf("import", "-input=false", address, identifier)
    tf("plan", "-input=false", "-no-color")
    require(
        original.read_bytes() == snapshot,
        "Original state changed. Discard this candidate.",
    )
    print(f"Candidate for review: {stage / 'terraform.tfstate'}")
    print(
        "No AWS resources or original state were changed. Do not apply from this directory."
    )


if __name__ == "__main__":
    main()
