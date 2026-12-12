"""Server context must use exact identifiers and retain automation ownership."""

from omegaApp.db import get_db

API = "/api/server-context"


def test_context_matches_one_serial_and_scopes_upgrade_history(app, client):
    with app.app_context(), get_db() as db:
        db.executemany(
            """INSERT INTO issues
               (server_name,serial_number,status,location,description,jira_task_id)
               VALUES ('rack', ?, ?, 'Lab', ?, ?)""",
            [(" tag1 ", "open", "x" * 200, None)] * 5
            + [
                ("TAG1", "in_progress", "Check BIOS", "LAB-42"),
                ("TAG1", "resolved", "resolved", None),
                ("TAG12", "open", "different serial", None),
            ],
        )
        db.executemany(
            """INSERT INTO automations
               (instance_id,user_id,serial_number,automation_type,status,data)
               VALUES (?, ?, ?, ?, 'completed', 'BIOS-2')""",
            [
                ("a", "alice", "TAG1", "dell_upgrade"),
                ("b", "bob", "tag1 ", "server_upgrade"),
                ("c", "alice", "TAG12", "server_upgrade"),
            ],
        )
        db.execute(
            """INSERT INTO firmware_sync
               (instance_id,serial,component,property_name,destination,
                source_version,version,status,updated_at)
               VALUES ('a','TAG1','BIOS','Firmware','private','1','2','synced',0)"""
        )

    response = client.get(API, query_string={"serial": " Tag1 "})
    assert response.status_code == 200
    result = response.json
    assert result["open_issue_count"] == 6
    assert len(result["issues"]) == 5
    assert result["issues"][0]["description"] == "Check BIOS"
    assert result["issues"][0]["jira_key"] == "LAB-42"
    assert len(result["issues"][1]["description"]) == 180
    assert [row["instance_id"] for row in result["upgrades"]] == ["a"]
    assert result["upgrades"][0]["provider"] == "dell"
    assert result["upgrades"][0]["dcim_status"] == "synced"
    assert b"private" not in response.data
    client.environ_base["REMOTE_USER"] = "bob"
    jobs = client.get(API + "?serial=TAG1").json["upgrades"]
    assert [row["instance_id"] for row in jobs] == ["b"]
    assert jobs[0]["provider"] == "ucs" and jobs[0]["dcim_status"] is None
    client.environ_base["REMOTE_USER"] = "reader"
    assert client.get(API + "?serial=TAG1").json["upgrades"] == []
    client.environ_base.clear()
    assert client.get(API + "?serial=TAG1").status_code == 401


def test_context_rejects_missing_or_ambiguous_identity(client):
    for serial in ("", " ", "N/A", "Unknown", "none", "0", "-", "a" * 161, "%"):
        assert client.get(API, query_string={"serial": serial}).status_code == 400
    assert client.get(API + "?serial=a&serial=b").status_code == 400
    assert client.get(API + "?serial=TAG1").json == {
        "serial": "TAG1",
        "open_issue_count": 0,
        "issues": [],
        "upgrades": [],
    }
