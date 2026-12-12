"""Exercise the complete firmware write contract against a local HTTPS endpoint."""

import json
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from omegaApp.auth import DCIMTransport
from omegaApp.modules.ita_write import FirmwareConflict, sync_firmware
from omegaApp.security import IntegrationWriteDisabled


@pytest.fixture
def ita(app, local_https):
    lab = SimpleNamespace(
        matches=[{"id": "server1"}],
        server={
            "id": "server1",
            "type": "server",
            "serialNumber": "ABC",
            "customProperties": {"Bundle": {"value": "4.0"}},
        },
        requests=[],
        status=204,
        apply=True,
        lose_reply=False,
    )

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data=None):
            self.send_response(status)
            if data:
                self.send_header("Content-Type", "application/json")
                self.send_header("ETag", '"revision-1"')
            self.end_headers()
            if data:
                self.wfile.write(json.dumps(data).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/current/authentication" and body == {
                "userName": "lab",
                "password": "lab",
            }:
                self.reply(200, {"token": "lab"})
            else:
                self.reply(404)

        def dispatch(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            payload = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command == "PATCH"
                else None
            )
            lab.requests.append((self.command, query, self.headers, payload))
            if self.headers.get("Authorization") != "bearer lab":
                self.reply(401)
            elif url.path == "/api/current/assets/search" and self.command == "GET":
                self.reply(200, {"items": lab.matches, "total": len(lab.matches)})
            elif url.path != "/api/current/assets/server1" or query != {
                "include": ["custom_properties"]
            }:
                self.reply(404)
            elif self.command == "GET":
                self.reply(200, lab.server)
            else:
                if lab.apply and lab.status == 204:
                    operation = payload[0]
                    name = (
                        operation["path"]
                        .removeprefix("/customProperty/")
                        .replace("~1", "/")
                        .replace("~0", "~")
                    )
                    lab.server["customProperties"][name] = operation["value"]
                    if lab.lose_reply:
                        self.close_connection = True
                        return
                self.reply(lab.status)

        do_GET = do_PATCH = dispatch

        def log_message(self, *args):
            pass

    port, cert = local_https(Handler)
    app.config.update(
        DCIM_FIRMWARE_PROPERTY="Bundle",
        DCIM_OPENAPI_FILE=None,
        DCIM_DELL_FIRMWARE_PROPERTIES={"BIOS": "BIOS/Rev~"},
        DCIM_BASE_URL=f"https://127.0.0.1:{port}",
        DCIM_CA=cert,
        DCIM_WRITE_ENABLED=True,
        DCIM_USER="lab",
        DCIM_PASSWORD="lab",
    )
    app.extensions["dcim_transport"] = DCIMTransport(app.config)
    with app.app_context():
        yield lab


def test_confirmed_revision_and_retry_are_idempotent(ita):
    for _ in range(2):
        assert (
            sync_firmware("abc", "5.0", expected_version="4.0", asset_id="server1")
            == "server1"
        )
    assert [row[0] for row in ita.requests] == [
        "GET",
        "GET",
        "PATCH",
        "GET",
        "GET",
        "GET",
    ]
    assert ita.requests[0][1] == {
        "type": ["server"],
        "q": ["abc"],
        "returnItemLimit": ["100"],
    }
    _, _, headers, patch = ita.requests[2]
    assert headers["If-Match"] == '"revision-1"'
    assert patch == [{"op": "add", "path": "/customProperty/Bundle", "value": "5.0"}]


def test_component_property_and_site_contract(ita, app, tmp_path):
    spec = tmp_path / "spec.json"
    app.config["DCIM_OPENAPI_FILE"] = str(spec)
    route = {"get": {}}
    schema = {"paths": {"/assets/{assetId}": route}}
    spec.write_text(json.dumps(schema))
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "1.2", property_name="BIOS/Rev~")
    assert all(row[0] == "GET" for row in ita.requests)

    route["patch"] = {"requestBody": {"content": {"application/json-patch+json": {}}}}
    spec.write_text(json.dumps(schema))
    assert sync_firmware("ABC", "1.2", property_name="BIOS/Rev~") == "server1"
    _, _, headers, patch = ita.requests[-2]
    assert headers["Content-Type"] == "application/json-patch+json"
    assert patch[0]["path"] == "/customProperty/BIOS~1Rev~0"
    assert ita.server["customProperties"] == {
        "Bundle": {"value": "4.0"},
        "BIOS/Rev~": "1.2",
    }


def test_no_writes_to_unverified_or_changed_assets(ita):
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "5.0", asset_id="another")
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "5.0", expected_version="3.0")
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "5.0", property_name="Other")
    for change in (
        {"id": "different"},
        {"type": "patch-panel"},
        {"serialNumber": "wrong"},
        {"serial": "different"},
        {"customProperties": None},
    ):
        before = ita.server
        ita.server = {**before, **change}
        with pytest.raises(FirmwareConflict):
            sync_firmware("ABC", "5.0", expected_version="4.0")
        ita.server = before
    ita.matches.append({"id": "server2"})
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "5.0", expected_version="4.0")
    assert all(row[0] == "GET" for row in ita.requests)


def test_first_write_pins_identity_even_when_readback_fails(ita):
    pinned = []

    def bind_asset(asset_id):
        assert all(row[0] == "GET" for row in ita.requests)
        pinned.append(asset_id)

    ita.apply = False
    with pytest.raises(ValueError, match="not confirmed"):
        sync_firmware("ABC", "5.0", expected_version="4.0", bind_asset=bind_asset)
    assert pinned == ["server1"]
    ita.matches = [{"id": "different"}]
    with pytest.raises(FirmwareConflict):
        sync_firmware("ABC", "5.0", expected_version="4.0", asset_id=pinned[0])
    assert sum(row[0] == "PATCH" for row in ita.requests) == 1


def test_patch_distinguishes_conflicts_from_transient_failures(ita):
    for status in (409, 412):
        ita.status = status
        with pytest.raises(FirmwareConflict):
            sync_firmware("ABC", "5.0", expected_version="4.0")
    ita.status = 503
    with pytest.raises(requests.HTTPError) as error:
        sync_firmware("ABC", "5.0", expected_version="4.0")
    assert error.value.response.status_code == 503


def test_worker_recovers_applied_patch_after_lost_reply(ita):
    from test_firmware_sync import complete

    from omegaApp.db import get_db
    from omegaApp.firmware_sync import process_due_sync, sync_status

    ita.server["serialNumber"] = "RACK01"
    ita.lose_reply = True
    complete()
    assert process_due_sync()
    first = sync_status("job")
    assert first["status"] == "pending"
    assert first["asset_id"] == "server1"
    assert ita.server["customProperties"]["BIOS/Rev~"] == "2.0"
    with get_db() as db:
        db.execute("UPDATE firmware_sync SET next_attempt=0 WHERE instance_id='job'")
    assert process_due_sync()
    assert sync_status("job")["status"] == "synced"
    assert sum(row[0] == "PATCH" for row in ita.requests) == 1


def test_write_requires_explicit_mapping_and_write_permission(app):
    with app.app_context():
        app.config.update(DCIM_FIRMWARE_PROPERTY="", DCIM_WRITE_ENABLED=True)
        with pytest.raises(FirmwareConflict):
            sync_firmware("ABC", "5.0")
        app.config.update(DCIM_FIRMWARE_PROPERTY="Bundle", DCIM_WRITE_ENABLED=False)
        with pytest.raises(IntegrationWriteDisabled):
            sync_firmware("ABC", "5.0")
