import csv
from io import StringIO
from uuid import uuid4

from omegaApp.db import get_db


def test_append_only_handoff_and_export(app, client):
    note = {"request_key": str(uuid4()), "date": "2026-12-12", "body": "=A1\n<draft>"}
    assert client.post("/handoff/notes", json=note).status_code == 201
    assert client.post("/handoff/notes", json=note).status_code == 200
    assert (
        client.post("/handoff/notes", json={**note, "body": "changed"}).status_code
        == 409
    )
    assert client.post("/handoff/notes", json={**note, "body": " "}).status_code == 400
    assert (
        client.post("/handoff/notes", json={**note, "date": "9999-12-31"}).status_code
        == 400
    )
    with app.app_context(), get_db() as db:
        db.execute(
            """INSERT INTO automations(instance_id,user_id,server_name,status,isTracked)
               VALUES('1','bob','other-owner','running',1)"""
        )
        db.execute(
            "INSERT INTO issues(server_name,priority,status,description) VALUES('web01','high','open','Check')"
        )
    html = client.get("/handoff/?date=2026-12-12").text
    assert (
        html.count("&lt;draft&gt;") == 1
        and "web01" in html
        and "other-owner" not in html
    )
    assert "&lt;draft&gt;" not in client.get("/handoff/?date=2026-12-13").text
    exported = client.get("/handoff/export.csv?date=2026-12-12")
    rows = list(csv.reader(StringIO(exported.data.decode("utf-8-sig"))))
    assert all(len(row) == 6 for row in rows)
    assert any(row[-1] == "'" + note["body"] for row in rows)
    assert b"other-owner" not in exported.data
    client.environ_base["REMOTE_USER"] = "reader"
    assert client.post("/handoff/notes", json=note).status_code == 403
    assert "note-form" not in client.get("/handoff/").text


def test_lookup_validates_term_and_returns_local_links_only(app, client):
    with app.app_context(), get_db() as db:
        db.execute(
            """INSERT INTO issues(server_name,description,jira_task_id)
               VALUES('srv12','private issue body','LAB-104')"""
        )
    assert client.get("/lookup?q=x").status_code == 400
    results = client.get("/lookup?q=lab-104")
    assert results.status_code == 200
    assert results.json["issues"][0]["url"] == "/issues/?issue=1"
    assert "private issue body" not in results.text
    assert client.get("/lookup?q=%231").json["issues"] == results.json["issues"]
