"""Exercise read-only provider contracts over a loopback HTTPS endpoint."""

import json
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from omegaApp.asset_registry import observe
from omegaApp.db import get_db


@pytest.fixture
def registered(app):
    with app.app_context(), get_db() as db:
        return observe(db, "ABC123", "inventory", hostname="node.lab")


@pytest.fixture
def lab(app, local_https):
    state = SimpleNamespace(
        calls=[],
        netbox={
            "count": 1,
            "next": None,
            "results": [
                {
                    "id": 42,
                    "serial": "abc123",
                    "name": "ny-01",
                    "primary_ip4": {"address": "192.0.2.4/24"},
                    "primary_ip6": None,
                    "site": {"name": "Lab"},
                    "role": {"name": "ESXi"},
                    "rack": {"name": "R01"},
                    "device_type": {"model": "PowerEdge"},
                    "status": {"label": "Active"},
                    "position": 0,
                    "config_context": {"private": "fixture-hidden"},
                }
            ],
        },
        ome={
            "@odata.count": 1,
            "value": [
                {
                    "DeviceServiceTag": "ABC123",
                    "Id": 18,
                    "Model": "R760",
                    "DeviceName": "node.lab",
                }
            ],
        },
        zabbix=[
            {
                "hostid": "42",
                "host": "node.lab",
                "status": "0",
                "inventory": {"serialno_a": "ABC123"},
            }
        ],
        hosts=[
            {
                "host": "host-5",
                "name": "node.lab",
                "connection_state": "CONNECTED",
                "power_state": "POWERED_ON",
            }
        ],
        machines=[
            {
                "vm": "vm-1",
                "name": "private-vm",
                "power_state": "POWERED_ON",
                "cpu_count": 4,
                "memory_size_mib": 4096,
            },
            {
                "vm": "vm-2",
                "power_state": "POWERED_OFF",
                "cpu_count": 2,
                "memory_size_mib": 2048,
            },
        ],
        systems=[
            {
                "@odata.id": "/redfish/v1/Systems/1",
                "SerialNumber": "ABC123",
                "Manufacturer": "HPE",
                "Model": "ProLiant DL380",
                "BiosVersion": "2.0",
                "PowerState": "On",
                "Status": {"Health": "OK"},
            }
        ],
        redirect=False,
    )

    class Endpoint(BaseHTTPRequestHandler):
        def reply(self, data, status=200):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.calls.append((self.path, body))
            if self.headers.get("Authorization") != "Bearer fixture-token":
                return self.reply({}, 401)
            if self.path != "/zabbix/api_jsonrpc.php":
                return self.reply({}, 404)
            if body["method"] == "host.get":
                result = state.zabbix
            elif body["method"] == "problem.get":
                result = "2"
            else:
                return self.reply({}, 400)
            self.reply({"jsonrpc": "2.0", "id": body["id"], "result": result})

        def do_GET(self):
            path = urlsplit(self.path)
            state.calls.append((path.path, parse_qs(path.query)))
            if path.path == "/api/dcim/devices/":
                if self.headers.get("Authorization") not in (
                    "Bearer nbt_fixture-token",
                    "Token fixture-legacy",
                ):
                    return self.reply({}, 403)
                return self.reply(state.netbox)
            if path.path == "/api/DeviceService/Devices":
                if self.headers.get("X-Auth-Token") != "fixture-ome":
                    return self.reply({}, 401)
                return self.reply(state.ome)
            if path.path.startswith("/api/vcenter/"):
                if self.headers.get("vmware-api-session-id") != "fixture-session":
                    return self.reply({}, 403)
                if state.redirect:
                    self.send_response(302)
                    self.send_header("Location", "/should-not-follow")
                    self.end_headers()
                    return
                if path.path == "/api/vcenter/host":
                    return self.reply(state.hosts)
                if path.path == "/api/vcenter/vm":
                    return self.reply(state.machines)
            if not self.headers.get("Authorization", "").startswith("Basic "):
                return self.reply({}, 401)
            if path.path == "/redfish/v1/":
                return self.reply({"Systems": {"@odata.id": "/redfish/v1/Systems"}})
            if path.path == "/redfish/v1/Systems":
                return self.reply({"Members": state.systems})
            return self.reply({}, 404)

        def log_message(self, *args):
            pass

    port, ca = local_https(Endpoint)
    url = f"https://127.0.0.1:{port}"
    app.config.update(
        ZABBIX_API_URL=url + "/zabbix/api_jsonrpc.php",
        ZABBIX_API_TOKEN="fixture-token",
        ZABBIX_CA=ca,
        VMWARE_VCENTER_URL=url,
        VMWARE_CA=ca,
        VMWARE_SESSION_ID="fixture-session",
        REDFISH_TARGETS=json.dumps({"abc123": url}),
        REDFISH_USER="reader",
        REDFISH_PASSWORD="fixture-password",
        REDFISH_CA=ca,
        NETBOX_URL=url,
        NETBOX_TOKEN="nbt_fixture-token",
        NETBOX_CA=ca,
        OME_URL=url,
        OME_AUTH_TOKEN="fixture-ome",
        OME_CA=ca,
    )
    return state


def inspect(client, asset_id):
    response = client.get(
        f"/api/providers/{asset_id}", environ_overrides={"REMOTE_USER": "reader"}
    )
    assert response.status_code == 200, response.json
    assert "fixture-" not in response.get_data(as_text=True)
    assert "private-vm" not in response.get_data(as_text=True)
    return {row["provider"]: row for row in response.json["providers"]}


def test_registered_asset_observations(registered, lab, client):
    data = inspect(client, registered)
    assert all(item["status"] == "ok" for item in data.values())
    assert data["zabbix"]["data"] == {
        "name": "node.lab",
        "monitored": True,
        "alerts": 2,
    }
    assert data["vmware"]["data"] == {
        "name": "node.lab",
        "connection_state": "CONNECTED",
        "power_state": "POWERED_ON",
        "vm_count": 2,
        "running_vms": 1,
        "cpu_count": 6,
        "memory_mib": 6144,
    }
    assert data["redfish"]["data"]["bios_version"] == "2.0"
    assert data["redfish"]["data"]["health"] == "OK"
    assert ("/api/vcenter/host", {"names": ["node.lab"]}) in lab.calls
    assert ("/api/vcenter/vm", {"hosts": ["host-5"]}) in lab.calls
    host, problem = [row for path, row in lab.calls if path.endswith(".php")]
    assert host["params"]["filter"] == {"host": ["node.lab"]}
    assert problem["params"] == {
        "hostids": ["42"],
        "countOutput": True,
        "recent": False,
    }


def test_serial_fallback_and_missing_vm_metrics(app, registered, lab, client):
    with app.app_context(), get_db() as db:
        observe(db, "OTHER", "inventory", hostname="NODE.lab")
    app.config["VMWARE_HOSTS"] = {"ABC123": "node.lab"}
    del lab.machines[0]["cpu_count"]
    lab.systems[0]["Manufacturer"] = "Lenovo"
    data = inspect(client, registered)
    assert data["redfish"]["data"]["manufacturer"] == "Lenovo"
    assert "cpu_count" not in data["vmware"]["data"]
    assert data["vmware"]["data"]["memory_mib"] == 6144
    host = next(row for path, row in lab.calls if path.endswith(".php"))
    assert host["params"]["searchInventory"] == {"serialno_a": "ABC123"}
    lab.zabbix[0]["inventory"]["serialno_a"] = "ABC1234"
    app.config["VMWARE_HOSTS"] = {}
    data = inspect(client, registered)
    assert data["zabbix"]["status"] == "identity_mismatch"
    assert data["vmware"]["status"] == "missing_identity"


def test_identity_mismatch_and_ambiguity_never_expand_queries(client, registered, lab):
    lab.hosts *= 2
    lab.zabbix[0]["inventory"]["serialno_a"] = "other"
    lab.systems[0]["SerialNumber"] = "other"
    lab.netbox["count"] = 2
    lab.ome["value"][0]["DeviceServiceTag"] = "other"
    data = inspect(client, registered)
    assert data["zabbix"]["status"] == data["redfish"]["status"] == "identity_mismatch"
    assert data["vmware"]["status"] == "ambiguous"
    assert all(row["data"] == {} for row in data.values())
    assert data["netbox"]["status"] == "ambiguous"
    assert data["ome"]["status"] == "identity_mismatch"
    assert len(lab.calls) == 6


def test_provider_failure_isolation_and_rejected_redirects(
    app, client, registered, lab
):
    lab.redirect = True
    app.config.update(REDFISH_CA=True, ZABBIX_API_TOKEN="expired")
    data = inspect(client, registered)
    assert data["vmware"]["status"] == data["redfish"]["status"] == "unavailable"
    assert data["zabbix"]["status"] == "unauthorized"
    assert not any(path == "/should-not-follow" for path, _ in lab.calls)
    app.config.update(REDFISH_CA=False, ZABBIX_API_URL="http://127.0.0.1")
    lab.redirect = False
    data = inspect(client, registered)
    assert data["vmware"]["status"] == "ok"
    assert (
        data["zabbix"]["status"] == data["redfish"]["status"] == "configuration_error"
    )


def test_unknown_conflicted_and_unauthenticated_never_make_requests(app, client, lab):
    with app.app_context(), get_db() as db:
        conflict = observe(
            db, "ABC123", "inventory", hostname="node.lab", inventory_conflict=True
        )
    assert client.get("/api/providers/unknown").status_code == 404
    assert app.test_client().get(f"/api/providers/{conflict}").status_code == 401
    assert {row["status"] for row in inspect(client, conflict).values()} == {
        "ambiguous"
    }
    assert not lab.calls


def test_optional_providers_default_to_off(client, registered):
    assert {row["status"] for row in inspect(client, registered).values()} == {
        "unconfigured"
    }


def test_vcenter_alias_cannot_claim_another_serial(app, registered, client, lab):
    app.config["VMWARE_HOSTS"] = {"OTHER": "NODE.lab"}
    assert inspect(client, registered)["vmware"]["status"] == "ambiguous"
    assert not any(path.startswith("/api/vcenter") for path, _ in lab.calls)


def test_netbox_and_openmanage_scope_serial_and_only_return_display_data(
    app, registered, client, lab
):
    app.config["NETBOX_TOKEN"] = "fixture-legacy"
    data = inspect(client, registered)
    assert data["netbox"]["data"] == {
        "serial": "abc123",
        "name": "ny-01",
        "device_id": 42,
        "site": "Lab",
        "rack": "R01",
        "role": "ESXi",
        "position": 0,
        "management_state": "Active",
        "model": "PowerEdge",
        "ipv4": "192.0.2.4/24",
    }
    assert data["ome"]["data"] == {
        "serial": "ABC123",
        "device_id": 18,
        "name": "node.lab",
        "model": "R760",
    }
    assert (
        "/api/dcim/devices/",
        {"serial": ["ABC123"], "limit": ["2"], "exclude": ["config_context"]},
    ) in lab.calls
    assert (
        "/api/DeviceService/Devices",
        {"$filter": ["DeviceServiceTag eq 'ABC123'"]},
    ) in lab.calls
    lab.netbox["next"] = "https://elsewhere.invalid"
    lab.ome["@odata.count"] = 0
    data = inspect(client, registered)
    assert data["netbox"]["status"] == "ambiguous"
    assert data["ome"]["status"] == "unavailable"
