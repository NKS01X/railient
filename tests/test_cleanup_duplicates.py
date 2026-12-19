import json
import pytest
from scripts import cleanup_duplicates as cleanup


@pytest.mark.parametrize("block", ["users", "routes", "dry", "delete"])
def test_duplicate_cleanup(monkeypatch, block):
    live, old = "wd165ehpa5", "88jo4anoch"
    pool, extra = "ap-south-1_dIAoBFYbb", "ap-south-1_xuMUDW6PD"
    state = {
        "resources": [
            dict(
                mode="managed",
                type="aws_apigatewayv2_api",
                name="http",
                instances=[dict(attributes=dict(id=live))],
            ),
            dict(
                mode="managed",
                type="aws_cognito_user_pool",
                name="web",
                instances=[
                    dict(
                        index_key=0,
                        attributes=dict(
                            id=pool,
                            arn=f"arn:aws:cognito-idp:ap-south-1:123:userpool/{pool}",
                        ),
                    )
                ],
            ),
        ]
    }
    monkeypatch.setattr(
        cleanup.subprocess, "check_output", lambda cmd: json.dumps(state)
    )
    writes = []
    apis, pools = [live, old], [pool, extra]

    def aws(service, op, *args):
        if op.startswith(("delete-", "update-")):
            assert old in args or extra in args
            assert pool not in args and live not in args
            writes.append(op)
            if op == "delete-api":
                apis.remove(old)
            if op == "delete-user-pool":
                pools.remove(extra)
            return {}
        return {
            "get-caller-identity": {"Account": "123"},
            "get-apis": {"Items": [dict(ApiId=i, Name="fog-mode-api") for i in apis]},
            "list-user-pools": {
                "UserPools": [dict(Id=i, Name="fog-mode-users") for i in pools]
            },
            "get-routes": {"Items": [{}] if block == "routes" else []},
            "describe-user-pool": {
                "UserPool": dict(Name="fog-mode-users", DeletionProtection="ACTIVE")
            },
            "list-users": {"Users": [{}] if block == "users" else []},
            "list-user-pool-clients": {"UserPoolClients": []},
        }.get(op, {"Items": []})

    monkeypatch.setattr(cleanup, "aws", aws)
    if block in ("users", "routes"):
        with pytest.raises(SystemExit):
            cleanup.cleanup(old, extra, True)
    else:
        cleanup.cleanup(old, extra, block == "delete")
    assert writes == (
        ["delete-api", "update-user-pool", "delete-user-pool"]
        if block == "delete"
        else []
    )
