import asyncio
from types import SimpleNamespace

import pytest

from omegaApp.db import get_db
from omegaApp.modules import update_firmware_server as firmware


class Simulator:
    """A deterministic, in-process model of the SDK objects used by the worker."""

    def __init__(self):
        self.server = SimpleNamespace(
            serial="S1",
            assigned_to_dn="profile",
            dn="rack",
            model="M1",
            oper_state="ok",
        )
        self.profile = SimpleNamespace(
            type="instance",
            oper_src_templ_name="template",
            dn="profile",
            pn_dn="rack",
            src_templ_name="original",
            host_fw_policy_name="old",
            oper_maint_policy_name="org-root/maint-manual",
            oper_state="ok",
            domain="lab",
        )
        self.template = SimpleNamespace(
            type="updating-template", oper_host_fw_policy_name="org-root/fw-bundle"
        )
        self.version = "3.2"
        self.component = SimpleNamespace(version="1")
        self.packages = [
            SimpleNamespace(name=p, dn=f"org-root/fw-{p}", rack_bundle_version=v)
            for p, v in (("middle", "4.0"), ("bundle", "5.0"))
        ]
        self.mutations = []
        self.faults = []
        self.ack = SimpleNamespace(admin_state="untriggered", oper_state="applied")
        self.pending = False

    def login(self):
        return True

    def logout(self):
        return True

    def query_classid(self, kind, **kwargs):
        return {
            "ComputeRackUnit": [self.server],
            "ComputeBlade": [],
            "FaultInst": self.faults,
            "ExtpolClient": [
                SimpleNamespace(
                    name="lab",
                    version="4.2",
                    connection_state="connected",
                    oper_state="registered",
                )
            ],
            "FirmwareComputeHostPack": self.packages,
        }[kind]

    def query_dn(self, dn):
        return {
            "rack": self.server,
            "profile": self.profile,
            "rack/bios/fw": self.component,
            "profile/ack": self.ack,
            "template": self.template,
            "org-root/maint-manual": SimpleNamespace(uptime_disr="user-ack"),
        }.get(dn)

    def query_children(self, in_dn, class_id):
        return (
            [SimpleNamespace(package_version=self.version)]
            if class_id == "FirmwareStatus"
            else self.faults
        )

    def set_mo(self, obj):
        if obj is self.ack:
            self.mutations.append("reboot")
            self.pending = False
            self.ack.oper_state = "applied"
            self.profile.oper_state = "ok"
            self.install(self.profile.host_fw_policy_name)
        else:
            self.mutations.append("restore" if obj.src_templ_name else "detach")

    def install(self, name):
        self.version = next(
            p.rack_bundle_version for p in self.packages if p.name == name
        )
        if name == "bundle":
            self.component.version = "2"

    def add_mo(self, profile, modify_present):
        self.mutations.append(profile.host_fw_policy_name)
        if self.pending:
            self.profile.oper_state = "pending-reboot"
            self.ack.oper_state = "waiting-for-user"
        else:
            self.install(profile.host_fw_policy_name)

    def commit(self):
        return None


@pytest.fixture(autouse=True)
def ucs(app):
    sim = Simulator()
    app.config.update(
        UCS_HANDLE_FACTORY=lambda *args: sim,
        UCS_COMPATIBILITY_RULES=[
            {
                "model": "M1",
                "domain_version": "4.2",
                "source_version": "3.2",
                "target_package": "bundle",
                "maintenance_policy": "org-root/maint-manual",
                "steps": [
                    {"package": "middle", "version": "4.0"},
                    {"package": "bundle", "version": "5.0"},
                ],
                "components": [{"relative_dn": "bios/fw", "target_version": "2"}],
                "source": "Lab compatibility record",
                "reviewed_on": "2024-01-01",
                "outage": "Maintenance reboot may be required",
                "allow_profile_detach": True,
            }
        ],
    )
    return sim


def preview(client, job):
    return client.post(f"/api/automations/{job['instance_id']}/preview")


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
    previewed = preview(client, job)
    if previewed.status_code != 200:
        return previewed
    return client.post(
        "/api/automations/start-automation",
        json={
            "automation_type": "server_upgrade",
            "instance_id": job["instance_id"],
            "fingerprint": previewed.json["plan_fingerprint"],
        },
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
    monkeypatch.setattr(firmware.UCSFirmwareUpgrader, "logout", lambda self: None)
    result = runner.invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    assert (
        client.get("/api/automations/list").json[job["instance_id"]]["status"]
        == "review_required"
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
def test_double_upgrade_restores_template(app, client, monkeypatch, fail_second, ucs):
    job = draft(client)
    assert start(client, job).status_code == 202
    original = firmware.UCSFirmwareUpgrader.upgrade_server

    def install(self, server, package):
        if package == "bundle" and fail_second:
            raise TimeoutError()
        original(self, server, package)

    monkeypatch.setattr(firmware.UCSFirmwareUpgrader, "upgrade_server", install)
    assert (
        app.test_cli_runner().invoke(args=["automation-worker", "--once"]).exit_code
        == 0
    )
    row = client.get("/api/automations/list").json[job["instance_id"]]
    assert row["status"] == ("recovery_required" if fail_second else "completed")
    assert row["tamplate"] == "original"
    assert ucs.profile.src_templ_name == ("" if fail_second else "original")
    assert ucs.mutations == (
        ["detach", "middle"]
        if fail_second
        else ["detach", "middle", "bundle", "restore"]
    )
    history = client.get(f"/api/automations/{job['instance_id']}/events").json
    assert history[-1]["phase"] == row["status"]
    assert any(
        e["phase"]
        == ("restore_deferred" if fail_second else "restore_template_accepted")
        and e["attempt"] == 1
        for e in history
    )


def test_reboot_ack_belongs_to_assigned_profile():
    from unittest.mock import Mock

    server = SimpleNamespace(assigned_to_dn="org-root/ls-sample")
    upgrader = object.__new__(firmware.UCSFirmwareUpgrader)
    upgrader.handle = Mock()
    upgrader.handle.query_dn.return_value = None
    with pytest.raises(firmware.RecoveryRequired):
        upgrader.restart_server(server)
    upgrader.handle.commit.assert_not_called()
    ack = SimpleNamespace(admin_state="untriggered", oper_state="waiting-for-user")
    upgrader.handle.query_dn.return_value = ack
    upgrader.restart_server(server)
    upgrader.handle.query_dn.assert_called_with("org-root/ls-sample/ack")
    assert ack.admin_state == "trigger-immediate"
    upgrader.handle.set_mo.assert_called_once_with(ack)
    upgrader.handle.commit.assert_called_once()


def test_serial_variants_cannot_queue_a_second_upgrade(app, client):
    job = draft(client)
    assert start(client, job).status_code == 202
    # Rows from older releases may contain whitespace and mixed case.
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE automations SET serial_number=' s1 ' WHERE instance_id=?",
            (job["instance_id"],),
        )
    assert start(client, draft(client)).status_code == 409


@pytest.mark.parametrize(
    "scenario", ["already_installed", "stop_before_dispatch", "lost_final_read"]
)
def test_single_upgrade_dispatch_boundaries(app, client, monkeypatch, scenario, ucs):
    rule = app.config["UCS_COMPATIBILITY_RULES"][0]
    rule["steps"] = rule["steps"][-1:]
    if scenario == "already_installed":
        ucs.install("bundle")
        rule["source_version"] = "5.0"
    job = draft(client)
    assert start(client, job).status_code == 202
    original = firmware.get_firmware_version

    def read_version(*args):
        if scenario == "lost_final_read" and "restore" in ucs.mutations:
            raise TimeoutError()
        return original(*args)

    monkeypatch.setattr(firmware, "get_firmware_version", read_version)

    async def run():
        upgrader = firmware.UCSFirmwareUpgrader(None, None, None)
        with get_db() as db:
            db.execute("UPDATE automations SET status='running'")
        row = get_db().execute("SELECT * FROM automations").fetchone()
        async for update in upgrader.upgrade_firmware(row):
            if scenario == "stop_before_dispatch" and "message" in update:
                with get_db() as db:
                    db.execute("UPDATE automations SET status='stopping'")

    with app.app_context():
        if scenario == "already_installed":
            asyncio.run(run())
            assert ucs.mutations == []
        elif scenario == "stop_before_dispatch":
            with pytest.raises(firmware.StopRequested):
                asyncio.run(run())
            assert ucs.mutations == ["detach", "restore"]
        else:
            with pytest.raises(
                firmware.RecoveryRequired, match="could not be verified"
            ):
                asyncio.run(run())
            assert ucs.mutations == ["detach", "bundle", "restore"]


def test_worker_preserves_legacy_queue_during_recovery(app, client, monkeypatch):
    interrupted = draft(client)
    blocked = draft(client)
    runnable = draft(client)
    executed = []

    class Recorder:
        def __init__(self, job_id):
            pass

        async def run(self, job_id):
            executed.append(job_id)
            with get_db() as db:
                db.execute(
                    "UPDATE automations SET status='completed' WHERE instance_id=?",
                    (job_id,),
                )

    monkeypatch.setitem(
        app.automationManager.automation_types, "server_upgrade", Recorder
    )
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE automations SET status='running',serial_number=' s1 ' WHERE instance_id=?",
            (interrupted["instance_id"],),
        )
        db.execute(
            "UPDATE automations SET status='queued' WHERE instance_id=?",
            (blocked["instance_id"],),
        )
        db.execute(
            "UPDATE automations SET status='queued',serial_number='S2' WHERE instance_id=?",
            (runnable["instance_id"],),
        )

    runner = app.test_cli_runner()
    assert runner.invoke(args=["automation-worker", "--once"]).exit_code == 0
    assert executed == []
    assert runner.invoke(args=["automation-worker", "--once"]).exit_code == 0
    assert executed == []
    assert (
        runner.invoke(
            args=[
                "resolve-automation",
                interrupted["instance_id"],
                "--note",
                "Verified locally",
            ]
        ).exit_code
        == 0
    )
    assert runner.invoke(args=["automation-worker", "--once"]).exit_code == 0
    assert executed == []
    rows = client.get("/api/automations/list").json
    assert (
        rows[runnable["instance_id"]]["status"]
        == rows[blocked["instance_id"]]["status"]
        == "review_required"
    )


def test_preview_bound_to_identity_compatibility_and_expiry(app, client, ucs):
    job = draft(client)
    body = {"instance_id": job["instance_id"], "automation_type": "server_upgrade"}
    assert (
        client.post("/api/automations/start-automation", json=body).status_code == 409
    )
    planned = preview(client, job).json
    assert planned["plan"]["components"][0]["observed"] == "1"
    assert planned["plan"]["profile_dn"] == "profile"
    assert ucs.mutations == []
    body["fingerprint"] = "incorrect"
    assert (
        client.post("/api/automations/start-automation", json=body).status_code == 409
    )
    body["fingerprint"] = planned["plan_fingerprint"]
    with app.app_context(), get_db() as db:
        db.execute("UPDATE automations SET plan_expires_at=0")
    assert (
        client.post("/api/automations/start-automation", json=body).status_code == 409
    )
    assert start(client, job).status_code == 202
    ucs.profile.src_templ_name = "different-template"
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0
    refreshed = client.get("/api/automations/list").json[job["instance_id"]]
    assert refreshed["status"] == "review_required"
    assert "start" not in refreshed["allowed_actions"]
    assert ucs.mutations == []


@pytest.mark.parametrize(
    "problem",
    [
        "unknown_model",
        "unhealthy",
        "missing_components",
        "ambiguous_package",
        "template_downgrade",
        "pending_maintenance",
        "policy_changed",
    ],
)
def test_unverified_plan_cannot_be_started(app, client, ucs, problem):
    job = draft(client)
    if problem == "unknown_model":
        ucs.server.model = "unknown"
    elif problem == "unhealthy":
        ucs.faults.append(SimpleNamespace(severity="major"))
    elif problem == "template_downgrade":
        ucs.template.oper_host_fw_policy_name = "org-root/fw-old"
    elif problem == "pending_maintenance":
        ucs.ack.oper_state = "waiting-for-user"
    elif problem == "missing_components":
        app.config["UCS_COMPATIBILITY_RULES"][0]["components"] = []
    elif problem == "ambiguous_package":
        ucs.packages.append(ucs.packages[-1])
    else:
        ucs.profile.oper_maint_policy_name = "changed"
    response = preview(client, job).json
    assert response["status"] == "review_required"
    assert response["message"] and response["plan_fingerprint"] is None
    assert "start" not in response["allowed_actions"]
    assert start(client, job).status_code == 409
    assert ucs.mutations == []


def test_write_switch_blocks_approved_worker_and_ack(app, client, ucs):
    job = draft(client)
    assert start(client, job).status_code == 202
    app.config["UCS_WRITE_ENABLED"] = False
    assert (
        app.test_cli_runner().invoke(args=["automation-worker", "--once"]).exit_code
        == 0
    )
    assert "start" not in preview(client, job).json["allowed_actions"]
    assert start(client, job).status_code == 503
    assert (
        client.post(f"/api/automations/{job['instance_id']}/ack", json={}).status_code
        == 503
    )
    assert ucs.mutations == []


def test_explicit_ack_bound_to_wait_event(app, client, ucs, monkeypatch):
    rule = app.config["UCS_COMPATIBILITY_RULES"][0]
    rule["steps"] = rule["steps"][-1:]
    ucs.pending = True
    job = draft(client)
    job_id = job["instance_id"]
    assert start(client, job).status_code == 202
    ack_url = f"/api/automations/{job_id}/ack"
    assert client.post(ack_url, json={}).status_code == 409
    acknowledgements = []

    async def acknowledge_on_wait(_):
        if acknowledgements:
            return
        # A second request represents the operator, with its own app and DB context.
        with app.app_context():
            observed = client.get("/api/automations/list").json[job_id]
            assert "ack" in observed["allowed_actions"]
            assert "reboot" not in ucs.mutations
            body = {
                "fingerprint": observed["plan_fingerprint"],
                "attempt": observed["attempt"],
                "wait_event": observed["wait_event"],
            }
            client.environ_base["REMOTE_USER"] = "bob"
            assert client.post(ack_url, json=body).status_code == 404
            client.environ_base["REMOTE_USER"] = "alice"
            assert (
                client.post(
                    ack_url, json={**body, "wait_event": body["wait_event"] - 1}
                ).status_code
                == 409
            )
            assert client.post(ack_url, json=body).status_code == 202
            assert client.post(ack_url, json=body).status_code == 409
            acknowledgements.append(body)

    monkeypatch.setattr(firmware.asyncio, "sleep", acknowledge_on_wait)
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    observed = client.get("/api/automations/list").json[job_id]
    assert observed["status"] == "completed", observed["message"]
    assert acknowledgements and ucs.mutations.count("reboot") == 1
    assert observed["maintenance_ack_by"] == "alice"


@pytest.mark.parametrize("change", ["revoked", "changed_snapshot", "no_verification"])
def test_dispatch_requires_current_authority_and_verified_plan(
    app, client, ucs, monkeypatch, change
):
    job = draft(client)
    assert start(client, job).status_code == 202
    if change == "revoked":
        app.config["ACCOUNTS"]["alice"]["role"] = "reader"
    elif change == "changed_snapshot":
        with app.app_context(), get_db() as db:
            db.execute("UPDATE automations SET plan_json='{}'")
    else:

        async def incomplete_update(self, row):
            yield {"progress": 100}

        monkeypatch.setattr(
            firmware.UCSFirmwareUpgrader, "upgrade_firmware", incomplete_update
        )
    result = app.test_cli_runner().invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    row = client.get("/api/automations/list").json[job["instance_id"]]
    assert row["status"] == (
        "recovery_required" if change == "no_verification" else "review_required"
    )
    assert row["dcim_sync"] is None
    assert not ucs.mutations


def test_provider_selection_and_dell_write_gate(app, client, monkeypatch):
    from omegaApp.modules import dell_update
    from omegaApp.modules.dell_inventory import DellInventory

    app.extensions["dell_inventory"] = DellInventory(
        {
            "DELL_IDRAC_TARGETS": {
                "Rack-A": {"url": "https://lab.invalid", "service_tag": "TAG1"}
            },
            "DELL_IDRAC_USER": "reader",
            "DELL_IDRAC_PASSWORD": "fixture",
        }
    )
    app.config.update(UCS_WRITE_ENABLED=True, DELL_WRITE_ENABLED=False)
    catalog = [{"name": "Bios-A"}]
    monkeypatch.setattr(dell_update, "list_packages", lambda: catalog)
    monkeypatch.setattr(dell_update, "build_plan", lambda row: {"serial": "TAG1"})
    api = "/api/automations"
    packages = f"{api}/pull-fw-list-package"
    assert client.get(packages + "?provider=dell").json["data"] == catalog
    assert client.get(packages + "?provider=other").status_code == 400
    params = {
        "provider": "dell",
        "server_name": "unverified label",
        "serial_number": " tag1 ",
        "firmware_version": "Bios-A",
    }
    body = {"automation_type": "server_upgrade", "params": params}
    job = client.post(f"{api}/prepare-automation", json=body).json["data"]
    assert job["automation_type"] == "dell_upgrade"
    assert job["server_name"] == "Rack-A" and job["serial_number"] == "TAG1"
    planned = preview(client, job).json
    assert planned["provider"] == "dell" and planned["plan_fingerprint"]
    assert not planned["write_enabled"] and "start" not in planned["allowed_actions"]
    approval = {
        "instance_id": job["instance_id"],
        "automation_type": "dell_upgrade",
        "fingerprint": planned["plan_fingerprint"],
    }
    start_url = f"{api}/start-automation"
    assert client.post(start_url, json=approval).status_code == 503
    app.config.update(UCS_WRITE_ENABLED=False, DELL_WRITE_ENABLED=True)
    wrong = {**approval, "automation_type": "server_upgrade"}
    assert client.post(start_url, json=wrong).status_code == 409
    assert client.post(start_url, json=approval).status_code == 202


def test_search_returns_all_matching_ucs_servers(app, client, ucs, monkeypatch):
    app.config["USE_FIXTURES"] = False
    shared = {
        "name": "Room",
        "usr_lbl": "lab",
        "local_id": "1",
        "assigned_to_dn": "profile",
    }
    rack = SimpleNamespace(**shared, dn="rack", serial="S1", id="rack-1")
    blade = SimpleNamespace(**shared, dn="blade", serial="S2", server_id="blade-2")
    inventory = {"ComputeRackUnit": [rack], "ComputeBlade": [blade]}
    monkeypatch.setattr(ucs, "query_classid", lambda kind, **kw: inventory[kind])
    result = client.post(
        "/api/automations/search_server",
        json={"search_type": "location", "search_term": "Room"},
    )
    assert result.status_code == 200
    assert [item["serial"] for item in result.json["data"]] == ["S1", "S2"]


def test_chat_rejects_unconfigured_dell_draft_without_falling_back_to_ucs(
    app, client, monkeypatch
):
    import json
    from unittest.mock import AsyncMock

    plan = {
        "endpoint": "/api/automations/prepare-automation",
        "parameters": {
            "automation_type": "server_upgrade",
            "params": {
                "provider": "dell",
                "serial_number": "ABC",
                "server_name": "Lab",
                "data": "BIOS-A",
            },
        },
    }
    model = AsyncMock(side_effect=['{"name":"upgrade_server"}', json.dumps(plan)])
    monkeypatch.setattr(app.llm_client, "generate_response", model)
    reply = client.post("/chat/message", json={"message": "Prepare Dell update"})
    assert reply.status_code == 200
    assert reply.json["result"]["status"] == "invalid"
    assert client.get("/api/automations/list").json == {}
