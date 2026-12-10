import asyncio
from types import SimpleNamespace

import pytest

from omegaApp.db import get_db
from omegaApp.modules import update_firmware_server as firmware


def draft(client):
    return client.post(
        "/api/automations/prepare-automation",
        json={
            "automation_type": "server_upgrade",
            "params": {
                "server_name": "rack-1",
                "serial_number": "S1",
                "firmware_version": "bundle",
            },
        },
    ).json["data"]


def start(client, job):
    return client.post(
        "/api/automations/start-automation",
        json={"automation_type": "server_upgrade", "instance_id": job["instance_id"]},
    )


def test_approval_ownership_and_durable_claim(app, client, monkeypatch):
    job = draft(client)
    runner = app.test_cli_runner()
    assert runner.invoke(args=["automation-worker", "--once"]).exit_code == 0
    assert (
        client.get("/api/automations/list").json[job["instance_id"]]["status"]
        == "draft"
    )
    client.environ_base["REMOTE_USER"] = "bob"
    assert start(client, job).status_code == 404
    client.environ_base["REMOTE_USER"] = "alice"
    assert start(client, job).status_code == 202
    assert start(client, job).status_code == 409
    assert start(client, draft(client)).status_code == 409
    monkeypatch.setattr(
        firmware.UCSFirmwareUpgrader, "__init__", lambda self, *args: None
    )
    monkeypatch.setattr(
        firmware.UCSFirmwareUpgrader, "find_upgrade_server", lambda self, s: None
    )
    monkeypatch.setattr(firmware.UCSFirmwareUpgrader, "logout", lambda self: None)
    result = runner.invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    assert (
        client.get("/api/automations/list").json[job["instance_id"]]["status"]
        == "failed"
    )


def test_stopping_and_crash_reconciliation(app, client):
    job = draft(client)
    body = {"instance_id": job["instance_id"]}
    start(client, job)
    assert (
        client.post("/api/automations/stop-automation", json=body).json["status"]
        == "stopped"
    )
    with app.app_context(), get_db() as db:
        db.execute("UPDATE automations SET status='running'")
    assert (
        client.post("/api/automations/stop-automation", json=body).json["status"]
        == "stopping"
    )
    assert (
        app.test_cli_runner().invoke(args=["automation-worker", "--once"]).exit_code
        == 0
    )
    assert (
        client.get("/api/automations/list").json[job["instance_id"]]["status"]
        == "recovery_required"
    )


def test_bad_draft_never_persists(client):
    response = client.post(
        "/api/automations/prepare-automation",
        json={
            "automation_type": "server_upgrade",
            "params": {"server_name": "rack-1", "data": "v1"},
        },
    )
    assert response.status_code == 400
    assert client.get("/api/automations/list").json == {}


@pytest.mark.parametrize("fail_second", [False, True])
def test_double_upgrade_restores_template(app, client, monkeypatch, fail_second):
    job = draft(client)
    server = SimpleNamespace(assigned_to_dn="profile", dn="rack")
    profile = SimpleNamespace(src_templ_name="original")
    upgrader = object.__new__(firmware.UCSFirmwareUpgrader)
    upgrader.handle = SimpleNamespace(
        query_dn=lambda dn: profile,
        query_classid=lambda cls: [
            SimpleNamespace(name=name, rack_bundle_version=version)
            for name, version in [("middle", "4.0"), ("bundle", "5.0")]
        ],
    )
    version = ["3.2"]
    operations = []
    monkeypatch.setattr(upgrader, "find_upgrade_server", lambda _: server)
    monkeypatch.setattr(upgrader, "check_server_profile", lambda _: True)
    monkeypatch.setattr(upgrader, "logout", lambda: None)
    monkeypatch.setattr(firmware, "get_firmware_version", lambda *args: version[0])

    def disconnect(server):
        operations.append("disconnect")
        profile.src_templ_name = ""

    def install(server, package):
        operations.append(package)
        if package == "bundle" and fail_second:
            raise ValueError("simulated failure")
        version[0] = {"middle": "4.0", "bundle": "5.0"}[package]

    monkeypatch.setattr(upgrader, "disconnect_template", disconnect)
    monkeypatch.setattr(upgrader, "upgrade_server", install)
    monkeypatch.setattr(
        upgrader,
        "connect_template",
        lambda server, name: setattr(profile, "src_templ_name", name),
    )

    async def run():
        return [
            update
            async for update in upgrader.upgrade_firmware(
                {**job, "intermediate_version": "middle"}
            )
        ]

    with app.app_context():
        if fail_second:
            with pytest.raises(firmware.RecoveryRequired):
                asyncio.run(run())
        else:
            assert asyncio.run(run())[-1]["progress"] == 100
        assert (
            get_db().execute("SELECT tamplate FROM automations").fetchone()[0]
            == "original"
        )
    assert profile.src_templ_name == "original"
    assert operations == ["disconnect", "middle", "bundle"]


def test_reboot_ack_belongs_to_assigned_profile():
    from unittest.mock import Mock

    server = SimpleNamespace(assigned_to_dn="org-root/ls-sample")
    upgrader = object.__new__(firmware.UCSFirmwareUpgrader)
    upgrader.handle = Mock()
    upgrader.handle.query_dn.return_value = None
    with pytest.raises(firmware.RecoveryRequired):
        upgrader.restart_server(server)
    upgrader.handle.commit.assert_not_called()
    ack = SimpleNamespace(admin_state="triggered")
    upgrader.handle.query_dn.return_value = ack
    upgrader.restart_server(server)
    upgrader.handle.query_dn.assert_called_with("org-root/ls-sample/ack")
    assert ack.admin_state == "trigger-immediate"
    upgrader.handle.set_mo.assert_called_once_with(ack)
    upgrader.handle.commit.assert_called_once()
