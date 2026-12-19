import json
from pathlib import Path

import pytest

from scripts import recover_state as recovery


def test_recovery_isolated(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    infra = root / "infra"
    infra.mkdir(parents=True)
    monkeypatch.setattr(recovery, "ROOT", root)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(recovery, "aws_session", lambda: {})
    monkeypatch.setattr(
        "sys.argv",
        [
            "recover",
            "--api",
            "live",
            "--pool",
            "original",
            "--client",
            "browser",
            "--duplicate-api",
            "other",
            "--duplicate-pool",
            "duplicate",
        ],
    )
    rows = []
    for address, field, value in [
        (recovery.POOL, "id", "duplicate"),
        (recovery.API, "id", "other"),
        (recovery.SERVER, "user_pool_id", "duplicate"),
        (recovery.CLIENT, "user_pool_id", "duplicate"),
        (recovery.AUTH, "api_id", "other"),
        (recovery.STAGE, "api_id", "other"),
    ]:
        kind, name = address.split(".")
        instance = {"attributes": {field: value}}
        if name.endswith("[0]"):
            instance["index_key"] = 0
        rows.append(
            dict(
                mode="managed", type=kind, name=name.split("[")[0], instances=[instance]
            )
        )
    rows.append(
        dict(
            mode="managed",
            type="aws_lambda_function",
            name="app",
            instances=[
                dict(
                    index_key=k,
                    attributes=dict(
                        arn=f"arn:aws:lambda:ap-south-1:123:function:fog-mode-{k}"
                    ),
                )
                for k in ("api", "poller")
            ],
        )
    )
    original = infra / "terraform.tfstate"
    snapshot = json.dumps(dict(resources=rows))
    original.write_text(snapshot)
    responses = {
        "get-caller-identity": {"Account": "123"},
        "describe-user-pool": {"UserPool": {"Domain": "railient"}},
        "get-routes": {
            "Items": [
                {
                    "RouteKey": "GET /trips/{id}",
                    "RouteId": "route",
                    "Target": "integrations/abc",
                    "AuthorizerId": "jwt",
                }
            ]
        },
        "get-authorizer": {
            "JwtConfiguration": {
                "Issuer": "https://cognito-idp.ap-south-1.amazonaws.com/original",
                "Audience": ["browser"],
            }
        },
        "get-ui-customization": {"UICustomization": {"CSS": "css"}},
        "list-role-policies": {"PolicyNames": ["fog-mode-api-data"]},
        "list-attached-role-policies": {"AttachedPolicies": []},
        "get-policy": {"Policy": '{"Statement":[{"Sid":"AllowHttpApi"}]}'},
        "list-targets-by-rule": {"Targets": [{"Id": "poller"}]},
        "describe-budgets": {"Budgets": []},
    }
    monkeypatch.setattr(
        recovery.subprocess,
        "check_output",
        lambda cmd, **kw: json.dumps(responses[cmd[2]]),
    )
    commands = []

    def terraform(cmd, cwd, **kw):
        assert cwd != infra
        assert (cwd.parent / "before.tfstate").read_text() == snapshot
        commands.append(cmd[1:])
        (cwd / "terraform.tfstate").write_text("staged")

    monkeypatch.setattr(recovery.subprocess, "run", terraform)
    recovery.main()
    assert original.read_text() == snapshot
    assert {cmd[0] for cmd in commands} == {"init", "state", "import", "plan"}
    assert commands[1][:2] == ["state", "rm"]
    mapping = {cmd[-2]: cmd[-1] for cmd in commands if cmd[0] == "import"}
    assert mapping[recovery.STAGE] == "live/$default"
    assert mapping[recovery.CLIENT] == "original/browser"
    assert mapping[recovery.SERVER] == "original|railient"
    assert mapping['aws_apigatewayv2_route.routes["GET /trips/{id}"]'] == "live/route"
    assert mapping["aws_cognito_user_pool_ui_customization.web[0]"] == "original,ALL"
    commands.clear()
    responses["get-authorizer"]["JwtConfiguration"]["Audience"] = ["wrong"]
    with pytest.raises(SystemExit, match="audience mismatch"):
        recovery.main()
    assert commands == []
