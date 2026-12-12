"""Read-only campaign gates against simulated Jira and VMware responses."""

import json
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.modules.firmware import ReviewRequired
from omegaApp.modules.upgrade_preflight import preflight

JOB = {"serial_number": "ABC123"}
CAMPAIGN = {"jira_key": "CHG-123"}
VIM = "/sdk/vim25/8.0.3.0"


def runtime(maintenance=False):
    return {
        "connectionState": "connected",
        "powerState": "poweredOn",
        "inMaintenanceMode": maintenance,
    }


@pytest.fixture
def services(app, local_https):
    state = SimpleNamespace(
        calls=[],
        issue={"key": "CHG-123", "fields": {"status": {"name": "Approved"}}},
        host=[{"name": "esxi.lab", "host": "host-1"}],
        parent={"type": "ClusterComputeResource", "value": "domain-c7"},
        members=[
            {"type": "HostSystem", "value": f"host-{index}"} for index in range(1, 4)
        ],
        runtimes={"host-1": runtime(True), "host-2": runtime(), "host-3": runtime()},
        failure=None,
    )

    class Endpoint(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            state.calls.append((path, parse_qs(url.query)))
            if path == state.failure:
                return self.send_error(503, "private-upstream-data")
            if path in ("/rest/api/2/issue/CHG-123", "/rest/api/3/issue/CHG-123"):
                if not self.headers.get("Authorization"):
                    return self.send_error(401)
                data = state.issue
            elif self.headers.get("vmware-api-session-id") != "lab-session":
                return self.send_error(401)
            elif path == "/api/vcenter/host":
                data = state.host
            elif path == VIM + "/HostSystem/host-1/parent":
                data = state.parent
            elif path == VIM + "/ClusterComputeResource/domain-c7/host":
                data = state.members
            elif path.startswith(VIM + "/HostSystem/") and path.endswith("/runtime"):
                data = state.runtimes[path.split("/")[-2]]
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def log_message(self, *args):
            pass

    port, ca = local_https(Endpoint)
    url = f"https://127.0.0.1:{port}"
    app.config.update(
        UPGRADE_VMWARE_MIN_REMAINING=2,
        VMWARE_VIM_RELEASE="8.0.3.0",
        VMWARE_VCENTER_URL=url,
        VMWARE_SESSION_ID="lab-session",
        VMWARE_HOSTS={"ABC123": "esxi.lab"},
        VMWARE_CA=ca,
        UPGRADE_JIRA_APPROVED_STATUSES=["Approved", "Authorized"],
        JIRA_SERVER=url,
        JIRA_DEPLOYMENT="cloud",
        JIRA_API_TOKEN="test-token",
        JIRA_EMAIL="operator@example.invalid",
        JIRA_CA=ca,
    )
    with app.app_context():
        yield state


def test_live_readbacks_return_cluster_domain_and_recheck_change(services):
    assert preflight(JOB, CAMPAIGN) == frozenset({"cluster:domain-c7"})
    assert services.calls[0] == ("/rest/api/3/issue/CHG-123", {"fields": ["status"]})
    assert services.calls[1] == ("/api/vcenter/host", {"names": ["esxi.lab"]})
    services.issue["fields"]["status"]["name"] = "Cancelled"
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    assert services.calls[-1] == services.calls[0]


def test_approval_key_and_jira_unavailability_fail_closed(app, services):
    app.config.update(JIRA_DEPLOYMENT="data_center", UPGRADE_VMWARE_MIN_REMAINING=0)
    assert preflight(JOB, CAMPAIGN) == frozenset()
    assert services.calls[0][0] == "/rest/api/2/issue/CHG-123"
    for group in (None, {"jira_key": None}, {"jira_key": "CHG-1/extra"}):
        with pytest.raises(ReviewRequired):
            preflight(JOB, group)
    assert len(services.calls) == 1
    services.issue["key"] = "WRONG-42"
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    services.failure = services.calls[0][0]
    with pytest.raises(ReviewRequired) as exc:
        preflight(JOB, CAMPAIGN)
    assert "private-upstream-data" not in str(exc.value)


def test_vmware_requires_available_peers_and_maintenance(app, services):
    app.config["UPGRADE_JIRA_APPROVED_STATUSES"] = []
    for runtime_change in (
        {"inMaintenanceMode": True},
        {"inQuarantineMode": True},
        {"powerState": "poweredOff"},
        {"connectionState": "disconnected"},
    ):
        services.runtimes["host-2"] = {**runtime(), **runtime_change}
        with pytest.raises(ReviewRequired):
            preflight(JOB, CAMPAIGN)
    app.config["UPGRADE_VMWARE_MIN_REMAINING"] = 1
    assert preflight(JOB, CAMPAIGN) == frozenset({"cluster:domain-c7"})
    services.runtimes["host-1"] = runtime(False)
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    services.runtimes["host-1"] = runtime(True)
    services.members.append(services.members[0])
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)


def test_registry_name_only_when_unique_and_live_cluster_verified(app, services):
    app.config.update(VMWARE_HOSTS={}, UPGRADE_JIRA_APPROVED_STATUSES=[])
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    assert not services.calls
    with get_db() as db:
        observe(db, "ABC123", "inventory", hostname="esxi.lab")
    assert preflight(JOB, CAMPAIGN) == frozenset({"cluster:domain-c7"})
    services.parent["type"] = "ComputeResource"
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    services.host *= 2
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    with get_db() as db:
        observe(db, "OTHER", "inventory", hostname="esxi.lab")
    services.calls.clear()
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    assert not services.calls


def test_disabled_and_malformed_gates_do_not_issue_requests(app, services):
    app.config.update(UPGRADE_VMWARE_MIN_REMAINING=0, UPGRADE_JIRA_APPROVED_STATUSES=[])
    assert preflight(JOB, CAMPAIGN) == frozenset()
    for invalid in (None, 0.0, "0", -1, 96):
        app.config["UPGRADE_VMWARE_MIN_REMAINING"] = invalid
        with pytest.raises(ReviewRequired):
            preflight(JOB, CAMPAIGN)
    app.config.update(
        UPGRADE_VMWARE_MIN_REMAINING=0, UPGRADE_JIRA_APPROVED_STATUSES="Approved"
    )
    with pytest.raises(ReviewRequired):
        preflight(JOB, CAMPAIGN)
    assert not services.calls
