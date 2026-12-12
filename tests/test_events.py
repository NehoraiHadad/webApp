from omegaApp.asset_registry import observe
from omegaApp.db import get_db


def test_private_alerts_and_scoped_read_receipts(app, client):
    assert client.get("/events/").status_code == 200
    with app.app_context(), get_db() as db:
        db.execute(
            "INSERT INTO automations(instance_id,user_id,server_name) VALUES ('a','alice','rack-a')"
        )
        db.execute("UPDATE automations SET status='failed'")
        db.execute("UPDATE automations SET status='failed'")
        db.execute("INSERT INTO issues(priority) VALUES ('high')")
    alerts = client.get("/events/feed?view=unread").json
    assert alerts["unread"] == 2
    assert {item["rule"] for item in alerts["items"]} == {"failure", "urgent"}
    ids = [row["id"] for row in alerts["items"]]
    client.environ_base["REMOTE_USER"] = "bob"
    assert b"rack-a" not in client.get("/events/feed").data
    assert client.get("/events/unread").json["unread"] == 1
    assert client.post("/events/read", json={"ids": ids}).json["unread"] == 0
    assert client.post("/events/read", json={"ids": ids}).json["unread"] == 0
    client.environ_base["REMOTE_USER"] = "alice"
    assert client.get("/events/unread").json["unread"] == 2
    assert client.post("/events/rules", json={"rules": ["failure"]}).json["unread"] == 1
    assert (
        client.get("/events/feed?view=notifications").json["items"][0]["subject"]
        == "rack-a"
    )
    assert client.post("/events/rules", json={"rules": ["bogus"]}).status_code == 400


def test_issue_rule_is_opt_in_idempotent_and_rechecks_permissions(app, client):
    settings = {"rules": ["failure"], "auto_issue": True}
    client.environ_base["REMOTE_USER"] = "reader"
    assert client.post("/events/rules", json=settings).status_code == 403
    client.environ_base["REMOTE_USER"] = "alice"
    assert client.post("/events/rules", json=settings).status_code == 200
    with app.app_context(), get_db() as db:
        for owner in ["alice", "bob"]:
            db.execute(
                "INSERT INTO automations(instance_id,user_id,server_name,serial_number) VALUES (?,?,'Lab','ABC')",
                (owner, owner),
            )
        db.execute("UPDATE automations SET status='recovery_required'")
        db.execute("UPDATE automations SET status='failed'")
        app.config["ACCOUNTS"]["alice"]["role"] = "reader"
        db.execute(
            "INSERT INTO automations(instance_id,user_id) VALUES ('second','alice')"
        )
        db.execute("UPDATE automations SET status='failed' WHERE instance_id='second'")
        assert db.execute("SELECT count(*) FROM issues").fetchone()[0] == 1
        issue = db.execute("SELECT * FROM issues").fetchone()
        assert issue["serial_number"] == "ABC" and issue["created_by"] == "alice"
        assert not db.execute("SELECT 1 FROM jira_creations").fetchone()
        assert (
            db.execute("SELECT issue_id FROM event_incidents").fetchone()[0]
            == issue["id"]
        )


def test_panel_crossing_and_missing_asset_alerts(app, client):
    with app.app_context(), get_db() as db:
        db.execute(
            "INSERT INTO panels(name,capacity,destination,how_many_ports_remain) VALUES ('P',20,'a,b','a:3,b:0')"
        )
        db.execute("UPDATE panels SET how_many_ports_remain='a:1,b:1'")
        db.execute("UPDATE panels SET how_many_ports_remain='a:1,b:0'")
        db.execute(
            "INSERT INTO panels(name,capacity,destination,how_many_ports_remain) VALUES('bad',20,'a,b','unknown')"
        )
        observe(db, "TAG1", "inventory", hostname="rack")
        db.execute("UPDATE assets SET status='missing'")
        db.execute("""INSERT INTO asset_history(asset_id,source,observed_at,changes)
                      SELECT asset_id,'inventory',CURRENT_TIMESTAMP,'{"status":{"new":"missing"}}' FROM assets""")
    items = client.get("/events/feed?view=unread").json["items"]
    assert [(item["subject"], item["rule"]) for item in items] == [
        ("TAG1", "missing"),
        ("P", "capacity"),
    ]
    assert client.get(items[0]["url"]).status_code == 200


def test_audit_actor_and_rollback(app, client):
    client.post(
        "/issues/create",
        json={"server_name": "Lab", "location": "R", "description": "test"},
    )
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO issues(server_name) VALUES('rolled-back')")
        db.rollback()
    rows = client.get("/events/feed?area=issues").json["items"]
    assert [(item["actor"], item["subject"]) for item in rows] == [("alice", "Lab")]
