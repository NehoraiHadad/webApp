"""Full worker through real loopback iDRAC and IT Advisor HTTPS sessions."""

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_ita_write import ita as ita  # noqa: PLC0414 - shared HTTPS fixture

from omegaApp.asset_registry import observe
from omegaApp.automation_manager import run_batch
from omegaApp.db import get_db
from omegaApp.modules import dell_update, ita_write
from omegaApp.modules.dell_inventory import DellInventory

ROOT = "/redfish/v1/"
UPDATE = ROOT + "UpdateService"
ACTION = UPDATE + "/Actions/UpdateService.SimpleUpdate"
INVENTORY = UPDATE + "/FirmwareInventory"
TASK = ROOT + "TaskService/Tasks/JID_001"
IMAGE = "https://repo.example.org/bios.EXE"
API = "/api/automations"


def controller(local_https, name, serial):
    lab = SimpleNamespace(
        posts=[],
        overlap=None,
        task_calls=0,
        response=202,
        location=TASK.replace("/Tasks/", "/TaskMonitors/"),
        status={"TaskState": "Completed", "TaskStatus": "OK"},
        version="2.1",
        system={
            "@odata.id": ROOT + "Systems/System.Embedded.1",
            "Manufacturer": "Dell Inc.",
            "Model": "PowerEdge R760",
            "SerialNumber": serial,
            "Status": {"Health": "OK", "State": "Enabled"},
        },
        action={
            "target": ACTION,
            "TransferProtocol@Redfish.AllowableValues": ["HTTPS", "HTTP"],
        },
        component={
            "@odata.id": INVENTORY + "/Installed-BIOS-2.0",
            "Id": "Installed-BIOS-2.0",
            "Name": "BIOS",
            "Version": "2.0",
            "Updateable": True,
        },
    )
    pages = {
        ROOT: {
            "Systems": {"@odata.id": ROOT + "Systems"},
            "UpdateService": {"@odata.id": UPDATE},
        },
        ROOT + "Systems": {"Members": [lab.system]},
        UPDATE: {
            "Actions": {"#UpdateService.SimpleUpdate": lab.action},
            "FirmwareInventory": {"@odata.id": INVENTORY},
        },
        INVENTORY: {"Members": [lab.component]},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == TASK:
                lab.task_calls += 1
                if lab.task_calls == 1:
                    row = {
                        "TaskState": "Pending",
                        "Oem": {"Dell": {"JobState": "Scheduled"}},
                    }
                else:
                    row = lab.status
                    lab.component.update(
                        Version=lab.version, Id="Installed-BIOS-" + lab.version
                    )
            elif self.path in pages:
                row = pages[self.path]
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(row).encode())

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            lab.posts.append((self.path, data))
            if lab.overlap:
                lab.overlap.wait()
            self.send_response(lab.response)
            self.send_header("Location", lab.location)
            self.end_headers()

        def log_message(self, *args):
            pass

    lab.port, lab.ca = local_https(Handler, name=name)
    return lab


@pytest.fixture
def idrac(app, local_https, monkeypatch):
    lab = controller(local_https, "localhost", "ABC")
    port, ca = lab.port, lab.ca
    app.extensions["dell_inventory"] = DellInventory(
        {
            "DELL_IDRAC_TARGETS": {
                "Lab": {"url": f"https://localhost:{port}", "service_tag": "ABC"}
            },
            "DELL_IDRAC_USER": "lab",
            "DELL_IDRAC_PASSWORD": "fixture",
            "DELL_IDRAC_CA": ca,
        }
    )
    app.config.update(
        DELL_WRITE_ENABLED=True,
        DELL_FIRMWARE_PACKAGES=[
            {
                "name": "BIOS-2.1",
                "component": "BIOS",
                "model": "PowerEdge R760",
                "source_version": "2.0",
                "version": "2.1",
                "image_uri": IMAGE,
                "reviewed_on": "2025-01-01",
                "source": "Lab approval",
                "outage": "Manual restart",
            }
        ],
        FIRMWARE_TIMEOUT=10,
    )

    async def skip_delay(seconds):
        pass

    monkeypatch.setattr(dell_update.asyncio, "sleep", skip_delay)
    return lab


def preview(client, serial="ABC", alias="Lab"):
    draft = client.post(
        f"{API}/prepare-automation",
        json={
            "automation_type": "dell_upgrade",
            "params": {
                "provider": "dell",
                "serial_number": serial,
                "server_name": alias,
                "data": "BIOS-2.1",
                "image_uri": "https://unexpected.invalid/package.EXE",
            },
        },
    )
    assert draft.status_code == 200, draft.json
    job_id = draft.json["data"]["instance_id"]
    result = client.post(f"{API}/{job_id}/preview")
    assert result.status_code == 200, result.json
    return result.json


def approve(client):
    plan = preview(client)
    assert plan["plan_fingerprint"], plan
    assert IMAGE not in json.dumps(plan)
    result = client.post(
        f"{API}/start-automation",
        json={
            "instance_id": plan["instance_id"],
            "automation_type": "dell_upgrade",
            "fingerprint": plan["plan_fingerprint"],
        },
    )
    assert result.status_code == 202, result.json


def run_worker(app):
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    with app.app_context():
        return get_db().execute("SELECT status FROM automations").fetchone()[0]


def test_dell_update_verified_and_published_once(app, client, idrac, ita):
    approve(client)
    assert not idrac.posts
    assert run_worker(app) == "completed"
    assert run_worker(app) == "completed"
    assert idrac.posts == [
        (
            ACTION,
            {
                "ImageURI": IMAGE,
                "TransferProtocol": "HTTPS",
                "@Redfish.OperationApplyTime": "OnReset",
            },
        )
    ]
    assert idrac.task_calls == 2
    assert ita.server["customProperties"]["BIOS/Rev~"] == "2.1"
    assert sum(row[0] == "PATCH" for row in ita.requests) == 1
    phases = [
        row[0]
        for row in get_db().execute("SELECT phase FROM automation_events ORDER BY id")
    ]
    assert (
        phases.index("dell_waiting_reset")
        < phases.index("verified")
        < phases.index("dcim_synced")
    )


@pytest.mark.parametrize("scenario", ["source", "url", "health", "action", "disabled"])
def test_dell_rechecks_approval_before_dispatch(app, client, idrac, scenario):
    approve(client)
    if scenario == "source":
        idrac.component["Version"] = "1.8"
    elif scenario == "url":
        app.config["DELL_FIRMWARE_PACKAGES"][0]["image_uri"] = IMAGE.replace(
            "bios", "other"
        )
    elif scenario == "health":
        idrac.system["Status"]["HealthRollup"] = "Warning"
    elif scenario == "action":
        idrac.action["target"] = ROOT + "Systems/Other"
    else:
        app.config["DELL_WRITE_ENABLED"] = False
    assert run_worker(app) == "review_required"
    assert not idrac.posts


@pytest.mark.parametrize(
    "scenario", ["foreign", "timeout", "failed", "stale", "redirect", "wrong_task"]
)
def test_dell_uncertain_outcomes_never_replay_or_publish(
    app, client, idrac, ita, scenario
):
    approve(client)
    if scenario == "foreign":
        idrac.location = "https://unexpected.invalid" + TASK
    elif scenario == "timeout":
        app.config["FIRMWARE_TIMEOUT"] = 0
    elif scenario == "failed":
        idrac.status["Oem"] = {"Dell": {"JobState": "Failed"}}
    elif scenario == "wrong_task":
        idrac.status["Id"] = "JID_999"
    elif scenario == "stale":
        idrac.version = "2.0"
    else:
        idrac.response = 307
    assert run_worker(app) == "recovery_required"
    assert run_worker(app) == "recovery_required"
    assert len(idrac.posts) == 1
    assert not ita.requests


def test_catalog_rejects_unreviewed_delivery_sources(app, idrac):
    with app.app_context():
        assert len(dell_update.list_packages()) == 1
        entry = app.config["DELL_FIRMWARE_PACKAGES"][0]
        for uri in (
            "http://files.invalid/DUP.exe",
            "https://user@files.invalid/DUP.exe",
            IMAGE + "?token=abc",
            IMAGE + "#secret",
            IMAGE + "/../other.exe",
            IMAGE + ".bin",
        ):
            entry["image_uri"] = uri
            assert dell_update.list_packages() == []


def test_parallel_endorsement_to_two_redfish_sessions_and_dcim(
    app, client, idrac, local_https, tmp_path, monkeypatch
):
    # Neither HTTPS endpoint responds to SimpleUpdate until both are inside POST.
    peer = controller(local_https, "peer.test", "DEF")
    resolve = socket.getaddrinfo

    def local(name, *args, **kwargs):
        return resolve("127.0.0.1" if name == "peer.test" else name, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", local)
    monkeypatch.setenv("NO_PROXY", "localhost,peer.test,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,peer.test,127.0.0.1")
    idrac.overlap = peer.overlap = threading.Barrier(2, timeout=5)
    bundle = tmp_path / "controllers.pem"
    bundle.write_bytes(Path(idrac.ca).read_bytes() + Path(peer.ca).read_bytes())
    app.extensions["dell_inventory"] = DellInventory(
        {
            "DELL_IDRAC_TARGETS": {
                "Lab": {"url": f"https://localhost:{idrac.port}", "service_tag": "ABC"},
                "Peer": {"url": f"https://peer.test:{peer.port}", "service_tag": "DEF"},
            },
            "DELL_IDRAC_USER": "lab",
            "DELL_IDRAC_PASSWORD": "fixture",
            "DELL_IDRAC_CA": str(bundle),
        }
    )
    app.config.update(
        UPGRADE_DOMAINS={"ABC": ["cluster:east"], "DEF": ["cluster:west"]},
        DCIM_WRITE_ENABLED=True,
        DCIM_DELL_FIRMWARE_PROPERTIES={"BIOS": "BIOS version"},
    )
    app.config["ACCOUNTS"]["manager"] = {"role": "admin"}
    app.extensions["dcim_transport"].base = "https://ita.example/api/current"
    deliveries = []

    def publish(serial, version, *, bind_asset, **kwargs):
        assert idrac.task_calls == peer.task_calls == 2
        bind_asset("ita-" + serial)
        deliveries.append((serial, version, threading.get_ident()))
        return "ita-" + serial

    monkeypatch.setattr(ita_write, "sync_firmware", publish)
    with app.app_context(), get_db() as db:
        for serial in ("ABC", "DEF"):
            observe(db, serial, "inventory", location={"rack": "rack-" + serial})
        db.execute("""INSERT INTO automations(instance_id,user_id,serial_number,status,automation_type)
                      VALUES('pilot','alice','TRIAL','draft','dell_upgrade')""")
    plans = [preview(client), preview(client, "DEF", "Peer")]
    ids = [row["instance_id"] for row in plans]
    now = int(time.time())
    response = client.post(
        "/campaigns/",
        data={
            "jobs": ["pilot", *ids],
            "trial": "pilot",
            "name": "Lab",
            "starts": now - 10,
            "ends": now + 1800,
            "mode": "auto",
            "parallel_limit": 6,
            "size": 6,
            "reason": "Isolated labs",
        },
    )
    assert response.status_code == 303
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE automations SET status='completed' WHERE instance_id='pilot'"
        )
        key = db.execute("SELECT id FROM upgrade_campaigns").fetchone()[0]
    fields = {plan["instance_id"]: plan["plan_fingerprint"] for plan in plans}
    assert (
        client.post(
            f"/campaigns/{key}/approve", data={"jobs": ids, "confirm": "yes", **fields}
        ).status_code
        == 303
    )
    with app.app_context():
        assert run_batch(app.automationManager) == 0
        token = (
            get_db()
            .execute("SELECT pending_token FROM upgrade_campaigns")
            .fetchone()[0]
        )
    client.environ_base["REMOTE_USER"] = "manager"
    assert (
        client.post(
            f"/campaigns/{key}/endorse", data={"token": token, "confirm": "yes"}
        ).status_code
        == 303
    )
    with app.app_context():
        assert run_batch(app.automationManager) == 2
        assert run_batch(app.automationManager) == 0
        assert (
            get_db()
            .execute("SELECT count(*) FROM firmware_sync WHERE status='synced'")
            .fetchone()[0]
            == 2
        )
    assert deliveries == [(tag, "2.1", threading.get_ident()) for tag in ("ABC", "DEF")]
    assert len(idrac.posts) == len(peer.posts) == 1
