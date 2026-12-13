"""Exercise both remote APIs over TLS with the real synchronizer and database."""

import json

import pytest
from test_ita_write import ita as ita  # noqa: PLC0414
from test_work_dcim import dcim_orders as dcim_orders  # noqa: PLC0414
from test_work_jira import jira_orders as jira_orders  # noqa: PLC0414

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.work.engine import synchronize
from omegaApp.work.routes import STEPS


@pytest.fixture
def bridge(app, jira_orders, dcim_orders):
    app.config.update(
        WORK_SYNC_ENABLED=True,
        WORK_ASSIGNEES={"account1": "alice", "account2": "bob"},
    )
    with app.app_context():
        with get_db() as db:
            for serial in ("SRV101", "SRV80"):
                observe(db, serial, "inventory", location={"rack": "R1"})
        yield jira_orders, dcim_orders


def _writes(jira, dcim):
    return len(dcim.writes), sum(method != "GET" for method, *_ in jira.calls)


def _rows():
    return [
        dict(row) for row in get_db().execute("SELECT * FROM work_items ORDER BY id")
    ]


def test_native_orders_and_subtasks_from_both_directions(bridge, client):
    jira, dcim = bridge
    jira.entry("101", title="פירוק שרת", serial="SRV101", assignee="account1")
    jira_child = jira.entry(
        "102",
        title="אישור בעל השירות",
        serial="SRV101",
        parent="101",
        assignee="account2",
    )
    # The child may appear in a separate page before its parent.
    for ref, title, parent, user in [
        ("81", "בדיקת תיעוד", "80", "alice"),
        ("80", "סקירת תחזוקה", None, "bob"),
    ]:
        dcim.rows[ref] = {
            "id": ref,
            "number": "WO-" + ref,
            "title": title,
            "state": "New",
            "serial": "SRV80",
            "ownerId": user,
            "orderId": parent,
            "externalRef": None,
            "version": 1,
            "team": "ops",
        }

    synchronize()
    rows = _rows()
    assert len(rows) == len(jira.issues) == len(dcim.rows) == 4
    assert all(row["state"] == "synced" for row in rows), rows
    source_jira = {r["jira_id"]: r for r in rows if r["serial"] == "SRV101"}
    source_dcim = {r["dcim_key"]: r for r in rows if r["serial"] == "SRV80"}
    assert source_jira["102"]["parent_id"] == source_jira["101"]["id"]
    assert source_dcim["WO-81"]["parent_id"] == source_dcim["WO-80"]["id"]

    def copied_to_dcim(jira_id):
        key = source_jira[jira_id]["dcim_key"]
        return next(record for record in dcim.rows.values() if record["number"] == key)

    def copied_to_jira(number):
        return jira.issues[source_dcim[number]["jira_id"]]["fields"]

    assert copied_to_dcim("102")["orderId"] == copied_to_dcim("101")["id"]
    assert copied_to_dcim("102")["ownerId"] == "bob"
    assert copied_to_jira("WO-81")["parent"]["id"] == source_dcim["WO-80"]["jira_id"]
    assert copied_to_jira("WO-81")["assignee"]["accountId"] == "account1"
    writes = _writes(jira, dcim)
    synchronize()
    assert _writes(jira, dcim) == writes

    jira_child["fields"].update(
        summary="וידוא השבתת השירות", updated="2026-12-31T09:30:00Z"
    )
    dcim.rows["81"].update(version=2, state="Active", ownerId="bob")
    synchronize()
    assert copied_to_dcim("102")["title"] == "וידוא השבתת השירות"
    assert copied_to_jira("WO-81")["status"]["statusCategory"]["key"] == "indeterminate"
    assert copied_to_jira("WO-81")["assignee"]["accountId"] == "account2"
    assert all(row["state"] == "synced" for row in _rows())
    writes = _writes(jira, dcim)
    synchronize()
    assert _writes(jira, dcim) == writes

    # Both edits must survive a three-way conflict. No last-writer-wins fallback.
    jira_child["fields"].update(summary="Jira change", updated="2026-12-31T09:31:00Z")
    copied_to_dcim("102").update(title="DCIM change", version=3)
    synchronize()
    assert _writes(jira, dcim) == writes
    (conflict,) = [r for r in _rows() if r["state"] == "conflict"]
    assert conflict["jira_id"] == "102"
    resolution = client.post(
        f"/work/{conflict['id']}/resolve",
        data={"revision": conflict["revision"], "source": "jira"},
    )
    assert resolution.status_code == 303
    synchronize()
    assert (
        copied_to_dcim("102")["title"]
        == jira_child["fields"]["summary"]
        == "Jira change"
    )
    assert all(row["state"] == "synced" for row in _rows())


def test_decommission_checklist_creates_one_copy_per_system(bridge, client):
    jira, dcim = bridge
    jira.entry("101", title="פירוק שרת", serial="SRV101", assignee="account1")
    synchronize()
    (order,) = _rows()
    path = f"/work/{order['id']}/plan"
    form = {"revision": order["revision"], "confirm": "yes"}
    assert client.post(path, data=form).status_code == 303
    assert client.post(path, data=form).status_code == 409
    children = [row for row in _rows() if row["parent_id"] == order["id"]]
    assert len(children) == len(STEPS)
    synchronize()
    rows = _rows()
    assert len(rows) == len(children) + 1 == len(jira.issues) == len(dcim.rows)
    assert all(row["state"] == "synced" for row in rows), rows
    dcim_parent = next(
        row["id"] for row in dcim.rows.values() if row["number"] == order["dcim_key"]
    )
    for row in rows:
        if row["parent_id"]:
            assert row["parent_id"] == order["id"]
            assert jira.issues[row["jira_id"]]["fields"]["parent"]["id"] == "101"
    assert all(
        row["orderId"] == dcim_parent
        for row in dcim.rows.values()
        if row["id"] != dcim_parent
    )
    writes = _writes(jira, dcim)
    synchronize()
    assert _writes(jira, dcim) == writes
    assert (
        get_db()
        .execute("SELECT status FROM assets WHERE serial='SRV101'")
        .fetchone()[0]
        == "active"
    )


def test_asset_annotation_survives_lost_reply_then_imports_native_child(
    app, jira_orders, ita
):
    app.config.update(
        WORK_SYNC_ENABLED=True,
        WORK_ASSIGNEES={"account1": "alice", "account2": "bob"},
        WORK_DCIM={"property": "Work list", "assets": ["server1"], "writable": True},
    )
    with get_db() as db:
        observe(db, "ABC", "dcim", dcim_id="server1")
    props = ita.server["customProperties"]
    props["Work list"] = "[]"
    jira_orders.entry("101", serial="ABC", assignee="account1")
    # The first PATCH is applied by the remote site, but the HTTP reply is lost.
    ita.lose_reply = True
    synchronize()
    (parent,) = json.loads(props["Work list"])
    assert parent["assignee"] == "alice"
    ita.lose_reply = False
    synchronize()
    (local,) = _rows()
    assert local["state"] == "synced" and local["jira_id"] == "101"
    assert sum(method == "PATCH" for method, *_ in ita.requests) == 1

    child = {
        "id": "WO-new",
        "parent": parent["id"],
        "title": "אישור פירוק",
        "status": "open",
        "assignee": "bob",
    }
    props["Work list"] = json.dumps([parent, child])
    synchronize()
    synchronize()
    assert len(_rows()) == len(jira_orders.issues) == 2
    (linked,) = [r for r in _rows() if r["parent_id"] == local["id"]]
    fields = jira_orders.issues[linked["jira_id"]]["fields"]
    assert fields["parent"]["id"] == "101"
    assert fields["assignee"]["accountId"] == "account2"
    assert fields["summary"] == child["title"]
    assert props["Bundle"] == {"value": "4.0"}
    assert sum(method == "PATCH" for method, *_ in ita.requests) == 1


def test_independent_updates_merge_and_noop_on_next_scan(bridge):
    jira, dcim = bridge
    first = jira.entry("101", serial="SRV101", assignee="account1")
    synchronize()
    (mirror,) = dcim.rows.values()
    first["fields"].update(summary="תיעוד לפני פירוק", updated="2026-01-01T00:00:02Z")
    mirror.update(ownerId="bob", version=2)
    synchronize()
    (row,) = _rows()
    assert row["state"] == "synced"
    assert mirror["ownerId"] == "bob"
    assert first["fields"]["assignee"]["accountId"] == "account2"
    assert (
        row["title"]
        == first["fields"]["summary"]
        == mirror["title"]
        == "תיעוד לפני פירוק"
    )
    writes = _writes(jira, dcim)
    synchronize()
    assert _writes(jira, dcim) == writes


@pytest.mark.parametrize("closing", ["jira", "dcim"])
def test_reopening_a_child_prevents_propagating_parent_close_in_same_scan(
    bridge, closing
):
    jira, dcim = bridge
    root = jira.entry("101", serial="SRV101")
    child = jira.entry("102", serial="SRV101", parent="101", category="done")
    synchronize()
    order = next(row for row in dcim.rows.values() if not row.get("orderId"))
    task = next(row for row in dcim.rows.values() if row.get("orderId"))
    assert task["state"] == "Closed"
    assert all(row["state"] == "synced" for row in _rows())

    def move(issue, category):
        issue["fields"]["status"]["statusCategory"]["key"] = category
        issue["fields"]["updated"] = "2026-01-01T00:00:03Z"

    if closing == "jira":
        move(root, "done")
        task.update(state="New", version=2)
    else:
        order.update(state="Closed", version=2)
        move(child, "new")
    synchronize()
    # The prior local snapshot still said "done", but the latest remote child reopened.
    if closing == "jira":
        assert order["state"] == "New"
    else:
        assert root["fields"]["status"]["statusCategory"]["key"] == "new"
    (parent,) = [row for row in _rows() if not row["parent_id"]]
    assert parent["state"] == "blocked"
