"""Exercise the automation API and worker through the vendor SDK over local HTTPS."""

import os
import re
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from ucs_central_lab import (
    COMPONENT,
    PACKAGES,
    PASSWORD,
    PROFILE,
    SERIAL,
    SERVER,
    SOURCE_VERSION,
    TARGET,
    USER,
    CentralLab,
    lab_rule,
)

from omegaApp.modules import update_firmware_server
from omegaApp.modules.jira_rest import JiraRest

API = "/api/automations"
pytestmark = pytest.mark.filterwarnings(
    "ignore::pyparsing.PyparsingDeprecationWarning:ucscsdk.ucscfilter"
)


@pytest.fixture
def central_lab(app, ucs_https):
    central = CentralLab()
    host, cert = ucs_https(central)
    app.config.update(
        USE_FIXTURES=False,
        IP_CENTRAL=host,
        USER_NAME_CENTRAL=USER,
        PASSWORD_CENTRAL=PASSWORD,
        UCS_CA_BUNDLE=cert,
        UCS_COMPATIBILITY_RULES=[lab_rule()],
        UCS_WRITE_ENABLED=True,
        FIRMWARE_TIMEOUT=15,
    )
    return central


@pytest.fixture
def approved_lab_job(app, client, central_lab):
    readiness = app.test_cli_runner().invoke(args=["integration-check", "ucs"])
    assert readiness.exit_code == 0, readiness.output
    assert "registered domains visible: 1" in readiness.output

    server = client.post(
        f"{API}/search_server",
        json={"search_type": "serial_number", "search_term": SERIAL},
    )
    assert server.status_code == 200, server.json
    assert server.json["data"]["version"] == SOURCE_VERSION
    versions = client.get(f"{API}/pull-fw-list-package")
    assert versions.status_code == 200, versions.json
    assert {version["name"] for version in versions.json["data"]} == set(PACKAGES)

    draft = client.post(
        f"{API}/prepare-automation",
        json={
            "automation_type": "server_upgrade",
            "params": {
                "server_name": "lab-rack-1",
                "serial_number": SERIAL,
                "firmware_version": TARGET,
            },
        },
    )
    assert draft.status_code in (200, 201), draft.json
    job = draft.json["data"]["instance_id"]
    preview = client.post(f"{API}/{job}/preview")
    assert preview.status_code == 200, preview.json
    assert central_lab.changes == []
    approval = client.post(
        f"{API}/start-automation",
        json={
            "instance_id": job,
            "automation_type": "server_upgrade",
            "fingerprint": preview.json["plan_fingerprint"],
        },
    )
    assert approval.status_code == 202, approval.json
    return job


def run_worker(app):
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.output


def assert_completed_upgrade(app, client, monkeypatch, central, job):
    acknowledgements = []

    async def acknowledge_maintenance(_seconds):
        if acknowledgements:
            return
        with app.app_context():
            waiting = client.get(f"{API}/list").json[job]
            assert "ack" in waiting["allowed_actions"]
            assert central.changes == ["detach", "lab-middle", TARGET]
            response = client.post(
                f"{API}/{job}/ack",
                json={
                    "fingerprint": waiting["plan_fingerprint"],
                    "attempt": waiting["attempt"],
                    "wait_event": waiting["wait_event"],
                },
            )
            assert response.status_code == 202, response.json
            acknowledgements.append(waiting["wait_event"])

    # Advance polling without waiting five seconds between real SDK XML requests.
    monkeypatch.setattr(
        update_firmware_server,
        "asyncio",
        SimpleNamespace(sleep=acknowledge_maintenance),
    )
    run_worker(app)

    final = client.get(f"{API}/list").json[job]
    assert final["status"] == "completed", final["message"]
    assert acknowledgements
    assert central.changes == ["detach", "lab-middle", TARGET, "reboot", "restore"]
    assert central.objects[PROFILE].get("srcTemplName") == "lab-template"
    assert central.objects[f"{SERVER}/{COMPONENT}"].get("version") == PACKAGES[TARGET]
    assert not central.sessions


def test_ucs_lab_upgrade_with_maintenance_ack(
    app, client, monkeypatch, central_lab, approved_lab_job
):
    assert_completed_upgrade(app, client, monkeypatch, central_lab, approved_lab_job)


def test_ucs_lab_does_not_repeat_commit_after_lost_response(
    app, client, central_lab, approved_lab_job
):
    central_lab.drop_response_after = TARGET
    run_worker(app)
    run_worker(app)

    job = approved_lab_job
    row = client.get(f"{API}/list").json[job]
    assert row["status"] == "recovery_required", row["message"]
    assert central_lab.changes == ["detach", "lab-middle", TARGET]
    assert central_lab.pending_package == TARGET
    assert central_lab.objects[PROFILE].get("srcTemplName") == ""
    events = client.get(f"{API}/{job}/events").json
    outcomes = [
        event["phase"]
        for event in events
        if event["message"].startswith(f"Apply {TARGET}")
    ]
    assert outcomes == ["apply_policy_intent"]
    assert not central_lab.sessions


@pytest.fixture
def jira_cloud_lab(app):
    url = os.getenv("OMEGA_JIRA_LAB_URL", "").rstrip("/")
    if not url:
        pytest.skip("Set OMEGA_JIRA_LAB_URL to use a dedicated Jira Cloud site")
    if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]*\.atlassian\.net", url):
        pytest.fail("OMEGA_JIRA_LAB_URL must be a Jira Cloud HTTPS site")
    project = os.getenv("OMEGA_JIRA_LAB_PROJECT", "")
    kind = os.getenv("OMEGA_JIRA_LAB_ISSUE_TYPE_ID", "")
    email = os.getenv("OMEGA_JIRA_LAB_EMAIL")
    token = os.getenv("OMEGA_JIRA_LAB_TOKEN")
    if not (
        re.fullmatch(r"[A-Z][A-Z0-9]+", project)
        and re.fullmatch(r"[0-9]+", kind)
        and email
        and token
    ):
        pytest.fail("Set OMEGA_JIRA_LAB_PROJECT, ISSUE_TYPE_ID, EMAIL and TOKEN")
    app.config.update(
        JIRA_DEPLOYMENT="cloud",
        JIRA_SERVER=url,
        JIRA_EMAIL=email,
        JIRA_API_TOKEN=token,
        JIRA_DEFAULT_PROJECT=project,
        JIRA_ISSUE_TYPE_ID=kind,
        JIRA_SERVICE_DESK_ID=None,
        JIRA_REQUEST_TYPE_ID=None,
        JIRA_CORRELATION_FIELD="labels",
        JIRA_REQUIRED_FIELDS={},
        JIRA_EPIC_MAP={},
        JIRA_CA=True,
        JIRA_WRITE_ENABLED=False,
    )
    jira = JiraRest(app.config)
    try:
        remote = jira.request("GET", f"/rest/api/3/project/{project}")
        assert remote["key"] == project
        app.config["JIRA_PROJECT_ID"] = str(remote["id"])
        runner = app.test_cli_runner()
        for command in (["integration-check", "jira"], ["issues", "jira-check"]):
            result = runner.invoke(args=command)
            assert result.exit_code == 0, result.output
        yield jira
    finally:
        jira.session.close()


def test_jira_cloud_lab_readiness(jira_cloud_lab):
    assert jira_cloud_lab.cloud


def test_jira_cloud_with_ucs_lab(app, client, monkeypatch, request):
    if os.getenv("OMEGA_JIRA_LAB_WRITE") != "1":
        pytest.skip("Set OMEGA_JIRA_LAB_WRITE=1 to create one issue in the lab project")
    if not os.getenv("OMEGA_JIRA_LAB_URL"):
        pytest.fail("Set OMEGA_JIRA_LAB_URL before enabling Jira lab writes")
    jira = request.getfixturevalue("jira_cloud_lab")
    central = request.getfixturevalue("central_lab")
    job = request.getfixturevalue("approved_lab_job")
    assert_completed_upgrade(app, client, monkeypatch, central, job)

    app.config["JIRA_WRITE_ENABLED"] = True
    marker = f"[OmegaApp lab] {uuid4().hex[:12]}"
    report = client.post(
        "/issues/create",
        json={
            "server_name": marker,
            "location": "Local UCS simulator",
            "description": "Synthetic integration test. Safe to archive.",
            "queue_jira": True,
        },
    )
    assert report.status_code == 201, report.json
    assert report.json["jira_state"] == "pending"
    issue = f"/issues/{report.json['id']}"
    for expected in (1, 0):
        worker = app.test_cli_runner().invoke(args=["issues", "jira-worker"])
        assert worker.exit_code == 0, worker.output
        assert f"Processed {expected} queued creations" in worker.output

    linked = client.get(issue).json
    assert linked["jira_state"] == "linked"
    remote_id = linked["jira_issue_id"]
    assert re.fullmatch(r"[0-9]+", remote_id)
    remote = jira.request(
        "GET", f"/rest/api/3/issue/{remote_id}", params={"fields": "summary,project"}
    )
    assert remote["fields"]["project"]["key"] == app.config["JIRA_DEFAULT_PROJECT"]
    assert marker in remote["fields"]["summary"]
    assert remote["key"] == linked["jira_task_id"]
    repeat = client.post(f"{issue}/create-jira", json={})
    assert repeat.json["jira_key"] == remote["key"]

    transition = os.getenv("OMEGA_JIRA_LAB_TRANSITION_ID")
    if transition:
        path = f"{issue}/jira-transitions"
        available = client.get(path).json
        assert transition in {entry["id"] for entry in available["transitions"]}
        result = client.post(
            path,
            json={
                "transition_id": transition,
                "expected_updated": available["updated"],
                "request_id": str(uuid4()),
            },
        )
        assert result.status_code == 200, result.json
        assert result.json["state"] == "confirmed"
    # Jira Cloud's enhanced search may take time to index a newly created issue.
    deadline = time.monotonic() + 45
    expected = {"id": report.json["id"], "jira_key": remote["key"]}
    while True:
        sync = client.post("/issues/sync-jira")
        assert sync.status_code == 200, sync.json
        if expected in sync.json["synced_issues"]:
            break
        if time.monotonic() >= deadline:
            pytest.fail(f"Jira search did not return the lab issue {remote['key']}")
        time.sleep(3)
    assert client.get(issue).json["jira_issue_id"] == remote_id
    print(f"Jira lab issue: {remote['key']}")


def test_verified_ucs_upgrade_reconciles_lost_ita_reply(
    app, client, monkeypatch, central_lab, approved_lab_job
):
    """The first patch succeeds remotely but its response is lost."""
    import requests

    from omegaApp.db import get_db

    app.config.update(DCIM_WRITE_ENABLED=True, DCIM_FIRMWARE_PROPERTY="UCS Bundle")
    transport = app.extensions["dcim_transport"]
    transport.base = "https://lab.example/api/current"
    properties = {"UCS Bundle": SOURCE_VERSION}
    asset = {
        "id": "lab",
        "type": "server",
        "serialNumber": SERIAL,
        "customProperties": properties,
    }
    writes = []

    def request(method, path, **kwargs):
        assert central_lab.changes[-1] == "restore"
        if path == "assets/search":
            assert kwargs["params"]["q"] == SERIAL
            return SimpleNamespace(json=lambda: [asset])
        assert path == "assets/lab"
        if method == "GET":
            return SimpleNamespace(json=lambda: asset, headers={"ETag": '"1"'})
        assert method == "PATCH"
        assert kwargs["headers"]["If-Match"] == '"1"'
        writes.append(kwargs["json"])
        properties["UCS Bundle"] = kwargs["json"][0]["value"]
        raise requests.Timeout()

    monkeypatch.setattr(transport, "request", request)
    job = approved_lab_job
    assert_completed_upgrade(app, client, monkeypatch, central_lab, job)
    pending = client.get(f"{API}/list").json[job]["dcim_sync"]
    assert pending["status"] == "pending"
    assert pending["asset_id"] == "lab"
    with app.app_context(), get_db() as db:
        db.execute("UPDATE firmware_sync SET next_attempt=0")
    run_worker(app)
    detail = client.get(f"{API}/list").json[job]
    assert detail["dcim_sync"]["status"] == "synced"
    assert detail["status"] == detail["phase"] == "completed"
    assert writes == [
        [{"op": "add", "path": "/customProperty/UCS Bundle", "value": PACKAGES[TARGET]}]
    ]
    assert central_lab.changes.count("reboot") == 1
