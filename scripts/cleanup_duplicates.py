"""Remove only the empty second Railient API and pool after state recovery."""

import argparse
import json
import subprocess
import time

from scripts.recover_state import API, POOL, REGION, require


def aws(service, operation, *args):
    result = subprocess.run(
        [
            "aws",
            service,
            operation,
            *args,
            "--region",
            REGION,
            "--output",
            "json",
            "--no-cli-pager",
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    return json.loads(result.stdout or "{}")


def cleanup(api, pool, execute):
    state = json.loads(
        subprocess.check_output(["terraform", "-chdir=infra", "state", "pull"])
    )
    addresses = {}
    for resource in state["resources"]:
        if resource["mode"] != "managed":
            continue
        for instance in resource["instances"]:
            address = resource["type"] + "." + resource["name"]
            if "index_key" in instance:
                address += f"[{json.dumps(instance['index_key'])}]"
            attrs = instance["attributes"]
            require(
                api not in json.dumps(attrs) and pool not in json.dumps(attrs),
                "Duplicate still referenced by managed state",
            )
            if "module" not in resource:
                addresses[address] = attrs
    account = aws("sts", "get-caller-identity")["Account"]
    live_api = addresses[API]["id"]
    live_pool = addresses[POOL]["id"]
    require(
        live_api == "wd165ehpa5" and live_pool == "ap-south-1_dIAoBFYbb",
        "Expected recovered production state",
    )
    require(
        addresses[POOL]["arn"]
        == f"arn:aws:cognito-idp:{REGION}:{account}:userpool/{live_pool}",
        "Wrong AWS account",
    )
    require(
        api == "88jo4anoch" and pool == "ap-south-1_xuMUDW6PD",
        "Unexpected deletion targets",
    )
    gateway, cognito = "apigatewayv2", "cognito-idp"

    def inventory():
        apis = {a["ApiId"]: a["Name"] for a in aws(gateway, "get-apis")["Items"]}
        pools = {
            p["Id"]: p["Name"]
            for p in aws(cognito, "list-user-pools", "--max-results", "60")["UserPools"]
        }
        require(
            apis.get(live_api) == "fog-mode-api"
            and pools.get(live_pool) == "fog-mode-users",
            "Production resources missing",
        )
        return apis, pools

    apis, pools = inventory()
    for identifier in apis:
        if identifier != api:
            for auth in aws(gateway, "get-authorizers", "--api-id", identifier).get(
                "Items", []
            ):
                require(pool not in json.dumps(auth), "Another API uses this pool")
    if api in apis:
        require(apis[api] == "fog-mode-api", "API name mismatch")
        for op in ("get-routes", "get-integrations"):
            require(
                not aws(gateway, op, "--api-id", api).get("Items"),
                "API has routes or integrations",
            )
        for domain in aws(gateway, "get-domain-names").get("Items", []):
            mappings = aws(
                gateway, "get-api-mappings", "--domain-name", domain["DomainName"]
            )
            require(
                all(m["ApiId"] != api for m in mappings.get("Items", [])),
                "API has a domain mapping",
            )

    def empty_pool():
        data = aws(cognito, "describe-user-pool", "--user-pool-id", pool)["UserPool"]
        require(
            data["Name"] == "fog-mode-users"
            and not data.get("Domain")
            and not data.get("CustomDomain"),
            "Pool name or domain mismatch",
        )
        require(
            not data.get("EstimatedNumberOfUsers")
            and not aws(cognito, "list-users", "--user-pool-id", pool, "--limit", "1")[
                "Users"
            ],
            "Pool has users",
        )
        clients = aws(cognito, "list-user-pool-clients", "--user-pool-id", pool)[
            "UserPoolClients"
        ]
        require(
            len(clients) <= 1
            and all(c["ClientName"] == "fog-mode-browser" for c in clients),
            "Unexpected pool clients",
        )
        return data.get("DeletionProtection") == "ACTIVE"

    protected = pool in pools and empty_pool()
    if not execute:
        print("Checks passed. Dry run only.")
        return
    if api in apis:
        aws(gateway, "delete-api", "--api-id", api)
        print("Deleted duplicate API", api)
    if pool in pools:
        if protected:
            aws(
                cognito,
                "update-user-pool",
                "--user-pool-id",
                pool,
                "--deletion-protection",
                "INACTIVE",
            )
        try:
            empty_pool()
            aws(cognito, "delete-user-pool", "--user-pool-id", pool)
        except BaseException:
            if protected:
                aws(
                    cognito,
                    "update-user-pool",
                    "--user-pool-id",
                    pool,
                    "--deletion-protection",
                    "ACTIVE",
                )
            raise
        print("Deleted duplicate pool", pool)
    for _ in range(6):
        apis, pools = inventory()
        if api not in apis and pool not in pools:
            print(
                "Verified both duplicates absent and both production resources present."
            )
            return
        time.sleep(3)
    raise SystemExit("Deletion not yet confirmed. Check AWS inventory.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delete", action="store_true")
    args = parser.parse_args()
    cleanup("88jo4anoch", "ap-south-1_xuMUDW6PD", args.delete)
