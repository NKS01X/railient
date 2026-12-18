"""Exercise the deployment sequence without using an AWS account."""

import json
import subprocess
import zipfile
from unittest.mock import Mock

import pytest

from scripts import deploy, seed_dynamodb


def test_deploy_steps(monkeypatch, tmp_path):
    monkeypatch.setattr(deploy, "BUILD", tmp_path)
    with zipfile.ZipFile(tmp_path / "lambda.zip", "w") as archive:
        archive.writestr("boto3/__init__.py", "")
    build = Mock()
    login = Mock(return_value={})
    health = Mock()
    monkeypatch.setattr(deploy, "build", build)
    monkeypatch.setattr(deploy, "aws_session", login)
    monkeypatch.setattr(deploy, "health", health)
    outputs = dict(
        api_url="https://example.test",
        region="ap-south-1",
        timetable_table="test-timetable",
        station_state_table="test-state",
    )
    run = Mock(return_value=json.dumps({k: {"value": v} for k, v in outputs.items()}))
    monkeypatch.setattr(deploy, "run", run)
    deploy.deploy("build")
    login.assert_not_called()
    assert [c.args[2] for c in run.call_args_list] == ["init", "validate"]
    run.reset_mock()
    deploy.deploy("plan")
    assert [c.args[2] for c in run.call_args_list] == ["init", "validate", "plan"]
    run.reset_mock()
    deploy.deploy("deploy")
    assert [c.args[2] for c in run.call_args_list[:-1]] == ["init", "validate", "apply", "output"]
    assert "-auto-approve" not in run.call_args_list[2].args
    assert "--missing-only" in run.call_args.args and "test-timetable" in run.call_args.args
    health.assert_called_once_with(outputs["api_url"])


def test_cancelled_apply_stops_before_seed(monkeypatch):
    monkeypatch.setattr(deploy, "build", Mock())
    monkeypatch.setattr(deploy, "aws_session", Mock(return_value={}))
    run = Mock(side_effect=[None, None, subprocess.CalledProcessError(1, ["terraform"])])
    monkeypatch.setattr(deploy, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        deploy.deploy("deploy")
    assert run.call_args.args[-1] == "apply"


def test_seed_preserves_existing_data():
    import boto3

    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        db = boto3.resource("dynamodb", region_name="ap-south-1")
        seed_dynamodb.ensure_tables_exist(db.meta.client, "timetable", "state")
        tt, ss = db.Table("timetable"), db.Table("state")
        items, stations = seed_dynamodb.build_seed_items()
        assert seed_dynamodb.seed_tables(tt, ss, items, stations, missing_only=True) == (
            len(items),
            len(stations),
        )
        for table, item in [(tt, items[0]), (ss, stations[0])]:
            table.put_item(Item=dict(item, updated=True))
        assert seed_dynamodb.seed_tables(tt, ss, items, stations, missing_only=True) == (0, 0)
        for table, item in [(tt, items[0]), (ss, stations[0])]:
            assert table.get_item(Key=dict(PK=item["PK"], SK=item["SK"]))["Item"]["updated"]


def test_cli_session_is_scoped_to_children(monkeypatch, capsys):
    monkeypatch.setenv("AWS_PROFILE", "dev")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "previous")
    run = Mock(
        side_effect=[
            json.dumps(dict(AccessKeyId="example", SecretAccessKey="placeholder", SessionToken="temporary")),
            json.dumps(dict(Arn="arn:aws:iam::123456789012:user/demo")),
        ]
    )
    monkeypatch.setattr(deploy, "run", run)
    env = deploy.aws_session()
    assert "AWS_PROFILE" not in env
    assert env["AWS_SESSION_TOKEN"] == "temporary"
    assert run.call_args.kwargs["env"] == env
    assert "placeholder" not in capsys.readouterr().out


def test_health_retries(monkeypatch):
    import io

    monkeypatch.setattr(deploy.time, "sleep", Mock())
    fetch = Mock(side_effect=[TimeoutError(), io.BytesIO(b'{"status":"ok"}')])
    monkeypatch.setattr(deploy, "urlopen", fetch)
    deploy.health("https://example.test")
    assert fetch.call_count == 2
