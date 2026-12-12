from datetime import datetime
from unittest.mock import patch

from omegaApp.db import get_db
from omegaApp.home_summary import on_duty


def test_current_assignment_follows_overnight_shift(app, client):
    app.config.update(ROSTER_SHIFT_START="22:00", ROSTER_SHIFT_END="06:15")
    with app.app_context(), patch("omegaApp.home_summary.datetime") as clock:
        with get_db() as db:
            db.execute("INSERT INTO team_members(name,employee_number) VALUES ('A & B','private-id')")
            db.execute("INSERT INTO duty_assignments(member_id,date) VALUES (1,'2026-12-12')")
        clock.now.return_value = datetime(2026, 12, 13, 6, 14)
        assert on_duty()["date"] == "2026-12-12"
        assert on_duty()["active"]
        assert str(clock.now.call_args.args[0]) == app.config["ROSTER_TZ"]
        html = client.get("/").text
        assert "A &amp; B" in html and "private-id" not in html
        clock.now.return_value = datetime(2026, 12, 13, 6, 15)
        assert on_duty()["name"] is None and not on_duty()["active"]


def test_attention_list_is_bounded_scoped_and_links_to_issue(app, client):
    with app.app_context(), get_db() as db:
        db.executemany(
            "INSERT INTO automations(instance_id,user_id,server_name,status,isTracked) VALUES (?,?,?,?,?)",
            [
                ("1", "alice", "needs-check", "recovery_required", 1),
                ("2", "bob", "other-user", "running", 1),
                ("3", "alice", "untracked-job", "failed", 0),
                ("4", "alice", "sync-server", "completed", 1),
            ],
        )
        db.execute(
            """INSERT INTO firmware_sync(instance_id,serial,component,property_name,destination,
               source_version,version,status,updated_at)
               VALUES ('4','abc','','name','target','v1','v2','conflict',0)"""
        )
        db.executemany(
            "INSERT INTO issues(server_name,priority,status) VALUES (?,?,?)",
            [
                ("urgent", "high", "in_progress"),
                ("already-done", "high", "resolved"),
                ("low-priority", "low", "open"),
                ("current-a", "medium", "open"),
                ("current-b", "medium", "open"),
            ],
        )
    html = client.get("/").text
    assert "urgent" in html and "/issues/?issue=1" in html
    assert "current-a" in html and "current-b" in html
    assert "needs-check" in html and "sync-server" in html
    for excluded in ["low-priority", "already-done", "untracked-job", "other-user"]:
        assert excluded not in html
    client.environ_base["REMOTE_USER"] = "reader"
    html = client.get("/").text
    assert "needs-check" not in html and "sync-server" not in html and "/logs" not in html
