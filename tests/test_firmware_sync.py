"""Verify delivery, permissions and recovery independently from hardware execution."""

import json
from unittest.mock import ANY, Mock

import pytest
import requests

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.firmware_sync import enqueue_sync, process_due_sync, sync_status
from omegaApp.modules import ita_write

RETRY = "/api/automations/job/dcim/retry"


@pytest.fixture
def delivery(app, monkeypatch):
    app.extensions["dcim_transport"].base = "https://ita.example/api/current"
    app.config.update(
        DCIM_WRITE_ENABLED=True,
        DCIM_FIRMWARE_PROPERTY="Bundle",
        DCIM_DELL_FIRMWARE_PROPERTIES={"BIOS": "BIOS version", "iDRAC": "Controller"},
    )
    remote = Mock(return_value="asset1")
    monkeypatch.setattr(ita_write, "sync_firmware", remote)
    return remote


def complete(job="job", component="BIOS", version="2.0"):
    plan = {
        "component": component,
        "source_version": "1.0",
        "serial": "RACK01",
        "steps": [{"version": version}],
    }
    kind = "dell_upgrade" if component else "server_upgrade"
    db = get_db()
    with db:
        row = db.execute(
            """INSERT INTO automations (instance_id, user_id, status, automation_type, plan_json)
               VALUES (?, 'alice', 'completed', ?, ?) RETURNING *""",
            (job, kind, json.dumps(plan)),
        ).fetchone()
        enqueue_sync(db, row)


def test_sync_recovery_and_isolation(app, client, delivery):
    with app.app_context():
        complete()
        complete("other", "iDRAC")
        with get_db() as db:
            db.execute(
                "UPDATE firmware_sync SET status='syncing' WHERE instance_id='job'"
            )
        assert process_due_sync()
        assert process_due_sync()
        assert not process_due_sync()
        assert {c.kwargs["property_name"] for c in delivery.call_args_list} == {
            "BIOS version",
            "Controller",
        }
        assert sync_status("job")["asset_id"] == "asset1"
    assert client.post(RETRY, json={}).status_code == 409
    assert client.get("/api/operations/status").json["queues"]["firmware_sync"] == {
        "synced": 2
    }


def test_retry_is_owner_scoped_and_never_replays_hardware(app, client, delivery):
    delivery.side_effect = ita_write.FirmwareConflict("verification required")
    with app.app_context():
        complete()
        assert process_due_sync()
        assert sync_status("job")["status"] == "conflict"
        assert not process_due_sync()
    for user, status in (("reader", 403), ("bob", 404), ("alice", 202), ("alice", 409)):
        client.environ_base["REMOTE_USER"] = user
        assert client.post(RETRY, json={}).status_code == status
    delivery.side_effect = None
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.output
    job = client.get("/api/automations/list").json["job"]
    assert job["status"] == "completed" and job["attempt"] == 0
    assert job["dcim_sync"]["status"] == "synced"
    assert job["dcim_sync"]["attempts"] == 2


def test_delayed_retry_and_supersession(app, client, delivery):
    delivery.side_effect = requests.Timeout()
    with app.app_context():
        complete()
        for _ in range(3):
            assert process_due_sync()
            assert not process_due_sync()
            with get_db() as db:
                db.execute("UPDATE firmware_sync SET next_attempt=0")
        assert sync_status("job")["status"] == "failed"
        complete("new", version="3.0")
        assert sync_status("job")["status"] == "superseded"
        delivery.side_effect = None
        assert process_due_sync()
        delivery.assert_called_with(
            "RACK01",
            "3.0",
            expected_version="1.0",
            property_name="BIOS version",
            asset_id=None,
            bind_asset=ANY,
        )
    assert client.post(RETRY, json={}).status_code == 409


def test_delivery_rechecks_permissions_and_destination(app, delivery):
    with app.app_context():
        complete()
        app.config["ACCOUNTS"]["alice"]["capabilities"] = ["automation.execute"]
        assert process_due_sync()
        assert sync_status("job")["status"] == "conflict"
        complete("restricted")
        assert sync_status("restricted")["status"] == "disabled"
        del app.config["ACCOUNTS"]["alice"]["capabilities"]
        complete("remapped")
        app.config["DCIM_DELL_FIRMWARE_PROPERTIES"]["BIOS"] = "wrong-field"
        assert process_due_sync()
        assert sync_status("remapped")["status"] == "conflict"
        complete("unknown", component="Unconfigured")
        assert sync_status("unknown")["status"] == "disabled"
        app.config["DCIM_WRITE_ENABLED"] = False
        complete("off")
        assert sync_status("off")["status"] == "disabled"
    delivery.assert_not_called()


@pytest.mark.parametrize("serial,pinned", [("RACK01", None), ("other", "asset1")])
def test_registry_mismatch_prevents_write(app, delivery, serial, pinned):
    def resolve(*args, bind_asset, **kwargs):
        bind_asset("asset1")
        pytest.fail("A conflicting DCIM identity was accepted for writing")

    delivery.side_effect = resolve
    with app.app_context():
        complete()
        with get_db() as db:
            observe(db, serial, "dcim", dcim_id="asset2" if not pinned else "asset1")
            db.execute("UPDATE firmware_sync SET asset_id=?", (pinned,))
        assert process_due_sync()
        assert sync_status("job")["status"] == "conflict"
        assert delivery.call_count == (0 if pinned else 1)
