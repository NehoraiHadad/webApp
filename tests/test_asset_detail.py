"""A lifecycle revision must be tied to a unique asset and reviewed state."""

import pytest

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.modules.change_policy import retirement_blocked


@pytest.fixture
def asset(app):
    with app.app_context(), get_db() as db:
        observe(db, "tag-1", "dell", hostname="old-server")
        return observe(
            db,
            "TAG-1",
            "dell",
            hostname="new-server",
            dell_tag="TAG-1",
            model="PowerEdge",
            location={"rack": "R1", "u": "12"},
        )


def update(client, key, **changes):
    data = {
        "state": "active",
        "revision": 0,
        "onboarded_on": "2020-03-27",
        "retired_on": None,
        "warranty_end": "2024-03-26",
        "eol": "2029-06-30",
        "note": "Routine update",
    }
    data.update(changes)
    return client.post(f"/api/assets/{key}/lifecycle", json=data)


def test_linked_history_by_serial_and_id(app, client, asset):
    with app.app_context(), get_db() as db:
        db.execute("""INSERT INTO issues(serial_number, description, jira_task_id)
                   VALUES (' tag-1 ', 'fault <script>', 'TEAM-15')""")
        db.executemany(
            """INSERT INTO automations(instance_id,user_id,serial_number,data,automation_type)
               VALUES (?,?, 'TAG-1', ?, 'dell_upgrade')""",
            [("a", "alice", "my-firmware"), ("b", "bob", "other-firmware")],
        )
    for key in (asset, "tag-1"):
        page = client.get("/assets/" + key)
        assert page.status_code == 200
        assert "old-server" in page.text and "new-server" in page.text
        assert "TEAM-15" in page.text and "fault &lt;script&gt;" in page.text
        assert "my-firmware" in page.text and "other-firmware" not in page.text
        assert "provider=dell" in page.text
    assert client.get("/assets/missing").status_code == 404
    assert update(client, "missing").status_code == 404


def test_lifecycle_audited_updates_and_retirement_guard(app, client, asset):
    assert update(client, asset).json["revision"] == 1
    assert update(client, asset).status_code == 409
    result = update(
        client,
        "tag-1",
        state="retired",
        retired_on="2024-08-01",
        revision=1,
        note="Retired chassis",
    )
    assert result.status_code == 200
    assert result.json["actor"] == "alice"
    with app.app_context():
        assert retirement_blocked(get_db(), "tag-1")
    page = client.get("/assets/" + asset)
    assert "Retired chassis" in page.text and "provider=dell" not in page.text
    assert update(client, asset, state="active", revision=2, note="").status_code == 400
    assert (
        update(
            client, asset, state="active", revision=2, note="Recommission"
        ).status_code
        == 200
    )
    with app.app_context():
        assert not retirement_blocked(get_db(), "TAG-1")
    assert "Retired chassis" in client.get("/assets/" + asset).text


def test_lifecycle_disallows_invalid_state_and_conflicts(app, client, asset):
    for invalid in (
        {"state": "unknown"},
        {"warranty_end": "2024-02-30"},
        {"retired_on": "2024-01-01"},
        {"state": "retired"},
        {"state": "retired", "retired_on": "2019-02-01"},
        {"state": "retired", "retired_on": "2025-02-03", "note": " "},
    ):
        assert update(client, asset, **invalid).status_code == 400
    with app.app_context(), get_db() as db:
        db.execute("""INSERT INTO automations(instance_id,serial_number,status)
                      VALUES ('active', 'TAG-1', 'running')""")
    assert (
        update(client, asset, state="retired", retired_on="2024-11-03").status_code
        == 409
    )
    with app.app_context(), get_db() as db:
        observe(db, "TAG-1", "dell", dell_tag="OTHER")
    assert update(client, asset).status_code == 409
    client.environ_base["REMOTE_USER"] = "reader"
    assert update(client, asset).status_code == 403
    assert 'id="asset-edit"' not in client.get("/assets/" + asset).text
