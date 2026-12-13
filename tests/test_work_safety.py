"""Exercise retry, import, linking, operator controls and one-way visibility."""

import pytest
from test_work_dcim import dcim_orders as dcim_orders  # noqa: PLC0414
from test_work_e2e import bridge as bridge  # noqa: PLC0414
from test_work_jira import jira_orders as jira_orders  # noqa: PLC0414

from omegaApp.db import get_db
from omegaApp.work.engine import lock, synchronize
from omegaApp.work.model import WorkError
from omegaApp.work.store import get


def native(ref="99", title="Remove server", serial="SRV101"):
    return {
        "id": ref,
        "number": "WO-" + ref,
        "title": title,
        "state": "New",
        "serial": serial,
        "ownerId": "alice",
        "orderId": None,
        "externalRef": None,
        "version": 1,
        "team": "ops",
    }


def test_paired_import_only_by_explicit_ids_and_read_only_check(app, bridge):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101")
    dcim.rows["99"] = native()
    runner = app.test_cli_runner()
    checked = runner.invoke(args=["work", "check"])
    assert (
        checked.exit_code == 0
        and "jira: 1" in checked.output
        and "dcim: 1" in checked.output
    )
    assert get_db().execute("SELECT count(*) FROM work_items").fetchone()[0] == 0
    assert synchronize() == {"blocked": 2}
    assert len(jira.issues) == len(dcim.rows) == 1
    linked = runner.invoke(args=["work", "pair", "101", "99", "--confirm"])
    assert linked.exit_code == 0, linked.output
    assert synchronize() == {"synced": 1}
    assert not dcim.writes and all(m == "GET" for m, *_ in jira.calls)
    assert get_db().execute("SELECT count(*) FROM work_items").fetchone()[0] == 1


def test_worker_disabled_reader_and_exclusive_lock(app, client, bridge):
    app.config["WORK_SYNC_ENABLED"] = False
    assert client.post("/work/sync").status_code == 403
    assert app.test_cli_runner().invoke(args=["work", "worker"]).exit_code != 0
    app.config["WORK_SYNC_ENABLED"] = True
    client.environ_base["REMOTE_USER"] = "reader"
    assert client.post("/work/sync").status_code == 403
    client.environ_base["REMOTE_USER"] = "alice"
    with lock():
        with pytest.raises(WorkError):
            synchronize()
        assert client.post("/work/1/plan", data={"confirm": "yes"}).status_code == 409
    assert client.post("/work/sync").status_code == 303
    assert get_db().execute("SELECT requested FROM work_control").fetchone()[0]
    result = app.test_cli_runner().invoke(args=["work", "worker"])
    assert result.exit_code == 0, result.output
    assert not get_db().execute("SELECT requested FROM work_control").fetchone()[0]


def test_missing_remote_not_recreated_or_deleted_and_wrong_site_blocked(app, bridge):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101")
    assert synchronize() == {"synced": 1}
    dcim.rows.clear()
    assert synchronize() == {"missing": 1}
    assert len(jira.issues) == 1 and not dcim.rows
    app.config["WORK_JIRA"]["project"] = "OTHER"
    with pytest.raises(WorkError):
        synchronize()
    assert not dcim.rows


def test_unmapped_user_and_one_way_visibility(app, bridge):
    jira, dcim = bridge
    dcim.rows["99"] = native()
    app.config["WORK_ASSIGNEES"] = {}
    assert synchronize() == {"blocked": 1}
    assert not jira.issues and get(get_db(), 1)["intent"] is None
    app.config.update(WORK_ASSIGNEES={"account1": "alice"}, JIRA_WRITE_ENABLED=False)
    assert synchronize() == {"blocked": 1}
    assert get(get_db(), 1)["assignee"] == "account1"
    app.config["JIRA_WRITE_ENABLED"] = True
    assert synchronize() == {"synced": 1}
    assert len(jira.issues) == 1


def test_stale_conflict_and_reopen_require_fresh_review(bridge, client):
    jira, dcim = bridge
    source = jira.entry("101", serial="SRV101")
    synchronize()
    target = next(iter(dcim.rows.values()))
    source["fields"]["summary"] = "Jira"
    target.update(title="First", version=2)
    assert synchronize() == {"conflict": 1}
    version = get(get_db(), 1)["revision"]
    form = {"source": "jira", "revision": version}
    assert client.post("/work/1/resolve", data=form).status_code == 303
    assert client.post("/work/1/resolve", data=form).status_code == 409
    target.update(title="Second", version=3)
    assert synchronize() == {"conflict": 1}
    assert target["title"] == "Second"


def test_pending_change_not_replayed_without_reconciliation(app, bridge):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101")
    assert synchronize() == {"synced": 1}
    dcim.ignore = True
    jira.issues["101"]["fields"]["summary"] = "Change"
    assert synchronize() == {"uncertain": 1}
    writes = len(dcim.writes)
    dcim.ignore = False
    assert synchronize() == {"uncertain": 1}
    assert len(dcim.writes) == writes
    revision = get(get_db(), 1)["revision"]
    args = [
        "work",
        "release",
        "1",
        "--note",
        "Inspected and not applied",
        "--revision",
        str(revision),
    ]
    runner = app.test_cli_runner()
    assert runner.invoke(args=args).exit_code != 0
    result = runner.invoke(args=[*args, "--verified-not-applied"])
    assert result.exit_code == 0, result.output
    assert synchronize() == {"synced": 1}


def test_cancel_planned_publication_after_external_edit(bridge, client):
    jira, dcim = bridge
    source = jira.entry("101", serial="SRV101")
    synchronize()
    form = {
        "confirm": "yes",
        "template": "decommission",
        "revision": get(get_db(), 1)["revision"],
    }
    assert client.post("/work/1/plan", data=form).status_code == 303
    source["fields"]["summary"] = "Changed after approval"
    assert synchronize()["blocked"] == 7
    assert len(dcim.rows) == len(jira.issues) == 1


def test_successful_issue_import_requests_work_scan(app, client, monkeypatch):
    from omegaApp.modules import issues

    app.config.update(WORK_SYNC_ENABLED=True, JIRA_DEFAULT_PROJECT="OPS")
    monkeypatch.setattr(issues, "JiraIntegration", lambda: object())
    monkeypatch.setattr(issues, "synchronize", lambda *args: [])
    assert client.post("/issues/sync-jira").status_code == 200
    with app.app_context():
        assert tuple(
            get_db()
            .execute("SELECT requested,requested_by FROM work_control")
            .fetchone()
        ) == (1, "alice")


def test_first_seen_closed_parent_bootstraps_children_without_early_close(bridge):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101", category="done")
    jira.entry("102", serial="SRV101", parent="101", category="done")
    assert synchronize() == {"blocked": 1, "synced": 1}
    assert len(dcim.rows) == 2
    assert (
        next(row["state"] for row in dcim.rows.values() if not row.get("orderId"))
        == "New"
    )
    assert synchronize() == {"synced": 2}
    assert all(row["state"] == "Closed" for row in dcim.rows.values())


def test_conflicting_serial_change_and_missing_parent(bridge):
    jira, dcim = bridge
    entry = jira.entry("101", serial="SRV101")
    synchronize()
    entry["fields"]["customfield_12345"] = "SRV80"
    assert synchronize() == {"blocked": 1}
    assert next(iter(dcim.rows.values()))["serial"] == "SRV101"
    jira.entry("102", serial="SRV80", parent="404")
    with pytest.raises(WorkError):
        synchronize()
    assert len(dcim.rows) == 1


def test_validate_work_templates():
    from omegaApp.work.planning import validate_templates

    validate_templates({"סקירת תיעוד": ["סקירה", "פרסום"]})
    for invalid in (
        [],
        {"": ["step"]},
        {"bad": "string"},
        {"bad": []},
        {"bad": [" "]},
        {"bad": ["a" * 256]},
        {"bad": ["step"] * 51},
    ):
        with pytest.raises(ValueError, match="WORK_TEMPLATES"):
            validate_templates(invalid)
