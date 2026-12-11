"""Verify Dell inventory through the application's API and the HTTPS wire."""

import base64
import json
from http.server import BaseHTTPRequestHandler

import pytest

from omegaApp.db import get_db
from omegaApp.modules.dell_inventory import DellInventory

ROOT = "/redfish/v1/"
SYSTEMS = ROOT + "Systems"
SYSTEM = SYSTEMS + "/System.Embedded.1"
UPDATE = ROOT + "UpdateService"
FIRMWARE = UPDATE + "/FirmwareInventory"
BIOS = FIRMWARE + "/Installed-BIOS"
IDRAC = FIRMWARE + "/Installed-iDRAC"
SEARCH = "/api/automations/search_server"


def link(path):
    return {"@odata.id": path}


@pytest.fixture
def idrac(app, local_https):
    requests = []
    pages = {
        ROOT: {"Systems": link(SYSTEMS), "UpdateService": link(UPDATE)},
        SYSTEMS: {"Members": [link(SYSTEM)]},
        SYSTEM: {
            "Manufacturer": "Dell Inc.",
            "Model": "PowerEdge R760",
            "SerialNumber": "LAB1234",
            "HostName": "server-lab",
            "PowerState": "On",
            "BiosVersion": "1.2",
            "Status": {"Health": "OK", "HealthRollup": "Warning", "State": "Enabled"},
        },
        UPDATE: {"FirmwareInventory": link(FIRMWARE)},
        FIRMWARE: {
            "Members": [link(BIOS)],
            "Members@odata.count": 2,
            "Members@odata.nextLink": FIRMWARE + "?$skip=1",
        },
        FIRMWARE + "?$skip=1": {
            "Members": [
                {
                    **link(IDRAC),
                    "Id": "Installed-iDRAC",
                    "Name": "iDRAC",
                    "Version": "7.0",
                }
            ],
        },
        BIOS: {"Id": "Installed-BIOS", "Name": "BIOS", "Version": "1.2"},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(
                (self.command, self.path, self.headers.get("Authorization"))
            )
            if (
                self.headers.get("Authorization")
                != "Basic " + base64.b64encode(b"reader:lab-secret").decode()
            ):
                self.send_response(401)
                self.end_headers()
                return
            item = pages.get(self.path)
            if item is None:
                self.send_response(404)
                self.end_headers()
                return
            if isinstance(item, str):
                self.send_response(302)
                self.send_header("Location", item)
                self.end_headers()
                return
            body = json.dumps(item).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    port, ca = local_https(Handler)
    cfg = {
        "DELL_IDRAC_TARGETS": {
            "LAB-R760": {"url": f"https://127.0.0.1:{port}", "service_tag": "LAB1234"}
        },
        "DELL_IDRAC_USER": "reader",
        "DELL_IDRAC_PASSWORD": "lab-secret",
        "DELL_IDRAC_CA": ca,
    }
    app.extensions["dell_inventory"] = DellInventory(cfg)
    return cfg, pages, requests


def lookup(client, query="LAB-R760", criteria="name"):
    return client.post(
        SEARCH,
        json={"provider": "dell", "search_type": criteria, "search_term": query},
    )


def test_inventory_detail_and_cli_use_verified_read_only_transport(app, client, idrac):
    _, _, requests = idrac
    client.environ_base["REMOTE_USER"] = "reader"
    response = lookup(client, " lab1234 ", "serial_number")
    assert response.status_code == 200, response.json
    assert response.json["data"] == {
        "provider": "dell",
        "id": "LAB-R760",
        "serial": "LAB1234",
        "name": "server-lab",
        "model": "PowerEdge R760",
        "manufacturer": "Dell Inc.",
        "health": "Warning",
        "state": "Enabled",
        "power_state": "On",
        "bios_version": "1.2",
        "firmware_status": "complete",
        "firmware": [
            {"name": "BIOS", "version": "1.2", "scope": "installed"},
            {"name": "iDRAC", "version": "7.0", "scope": "installed"},
        ],
    }
    assert [path for _, path, _ in requests] == [
        ROOT,
        SYSTEMS,
        SYSTEM,
        UPDATE,
        FIRMWARE,
        BIOS,
        FIRMWARE + "?$skip=1",
    ]
    assert all(method == "GET" and auth for method, _, auth in requests)
    command = app.test_cli_runner().invoke(
        args=["integration-check", "dell", "--target", "lab-r760"]
    )
    assert command.exit_code == 0, command.output
    assert "Firmware inventory: complete (2 entries)" in command.output
    client.environ_base["REMOTE_USER"] = "alice"
    status = client.get("/api/operations/status").json["integrations"]["dell"]
    assert status == {"configured": True, "write_enabled": False, "target_count": 1}


def test_service_tag_mismatch_and_firmware_partial(client, idrac):
    _, pages, requests = idrac
    pages[SYSTEM]["SerialNumber"] = "NOTMINE"
    mismatch = lookup(client)
    assert mismatch.status_code == 502
    assert mismatch.json["code"] == "dell_identity_mismatch"
    assert "NOTMINE" not in mismatch.get_data(as_text=True)
    assert [row[1] for row in requests] == [ROOT, SYSTEMS, SYSTEM]
    pages[SYSTEM]["SerialNumber"] = "LAB1234"
    del pages[FIRMWARE]["Members@odata.nextLink"]
    partial = lookup(client)
    assert partial.status_code == 200
    assert partial.json["data"]["firmware_status"] == "partial"
    assert len(partial.json["data"]["firmware"]) == 1


@pytest.mark.parametrize(
    "target",
    ["https://elsewhere.invalid/redfish/v1/Systems", "/redfish/v1/%2e%2e/private"],
)
def test_cannot_follow_a_foreign_or_out_of_scope_link(client, idrac, target):
    _, pages, requests = idrac
    pages[ROOT]["Systems"] = link(target)
    result = lookup(client)
    assert result.status_code == 502
    assert result.json["code"] == "dell_invalid_link"
    assert [row[1] for row in requests] == [ROOT]


def test_cannot_follow_redirect_and_does_not_accept_untrusted_cert(app, client, idrac):
    cfg, pages, requests = idrac
    pages[ROOT] = SYSTEMS
    assert lookup(client).json["code"] == "dell_upstream"
    assert [row[1] for row in requests] == [ROOT]
    app.extensions["dell_inventory"] = DellInventory({**cfg, "DELL_IDRAC_CA": True})
    assert lookup(client).json["code"] == "dell_tls"
    assert len(requests) == 1


def test_unknown_searches_stay_local_and_dell_cannot_create_ucs_draft(
    app, client, idrac
):
    _, _, requests = idrac
    assert lookup(client, "unknown").status_code == 404
    assert lookup(client, "https://127.0.0.1").status_code == 400
    assert lookup(client, "LAB-R760", "location").status_code == 400
    assert client.post(SEARCH, json=[]).status_code == 400
    assert not requests
    prepared = client.post(
        "/api/automations/prepare-automation",
        json={
            "automation_type": "server_upgrade",
            "params": {
                "provider": "dell",
                "server_name": "lab",
                "serial_number": "LAB1234",
                "data": "lab-only",
            },
        },
    )
    assert prepared.status_code == 400
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM automations").fetchone()[0] == 0


@pytest.mark.parametrize(
    "configured_targets",
    [
        "not-json",
        {"bad": {"url": "https://user:pw@lab.invalid", "service_tag": "LAB01"}},
        {
            "first": {"url": "https://first.invalid", "service_tag": "LAB01"},
            "second": {"url": "https://second.invalid", "service_tag": "lab01"},
        },
    ],
)
def test_invalid_dell_configuration_keeps_other_services_available(
    app, client, configured_targets
):
    app.extensions["dell_inventory"] = DellInventory(
        {"DELL_IDRAC_TARGETS": configured_targets}
    )
    assert client.get("/health/ready").status_code == 200
    state = client.get("/api/operations/status").json["integrations"]["dell"]
    assert state["state"] == "configuration_error"
    assert state["configured"] is False
    assert lookup(client).status_code == 503
