"""Full worker through real loopback iDRAC and IT Advisor HTTPS sessions."""

import json
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace

import pytest
from test_ita_write import ita as ita  # noqa: PLC0414 - shared HTTPS fixture

from omegaApp.db import get_db
from omegaApp.modules import dell_update
from omegaApp.modules.dell_inventory import DellInventory

ROOT = "/redfish/v1/"
UPDATE = ROOT + "UpdateService"
ACTION = UPDATE + "/Actions/UpdateService.SimpleUpdate"
INVENTORY = UPDATE + "/FirmwareInventory"
TASK = ROOT + "TaskService/Tasks/JID_001"
IMAGE = "https://repo.example.org/bios.EXE"
API = "/api/automations"


@pytest.fixture
def idrac(app, local_https, monkeypatch):
    lab = SimpleNamespace(
        posts=[],
        task_calls=0,
        response=202,
        location=TASK.replace("/Tasks/", "/TaskMonitors/"),
        status={"TaskState": "Completed", "TaskStatus": "OK"},
        version="2.1",
        system={
            "@odata.id": ROOT + "Systems/System.Embedded.1",
            "Manufacturer": "Dell Inc.",
            "Model": "PowerEdge R760",
            "SerialNumber": "ABC",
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
            self.send_response(lab.response)
            self.send_header("Location", lab.location)
            self.end_headers()

        def log_message(self, *args):
            pass

    port, ca = local_https(Handler, name="localhost")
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


def preview(client):
    draft = client.post(
        f"{API}/prepare-automation",
        json={
            "automation_type": "dell_upgrade",
            "params": {
                "provider": "dell",
                "serial_number": "ABC",
                "server_name": "Lab",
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
