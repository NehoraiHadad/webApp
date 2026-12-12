import sqlite3
from pathlib import Path

import pytest

from omegaApp.db import get_db, init_db
from omegaApp.logger_manager import LoggerManager
from omegaApp.migrations.upgrade import SCHEMA_VERSION, apply_schema
from omegaApp.worker_status import heartbeat


def test_version_one_upgrade_preserves_records_and_does_not_repeat(tmp_path):
    schema = Path("omegaApp/schema.sql").read_text()
    with sqlite3.connect(tmp_path / "old.sqlite") as db:
        db.executescript(schema)
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO panels(dcim_id,name) VALUES ('p','original')")
        db.execute("INSERT INTO issues(id,description) VALUES (42,'original')")
        db.execute(
            "INSERT INTO jira_creations(issue_id,project,token) VALUES(42,'ABC','reference')"
        )
        db.commit()

        apply_schema(db, schema)
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert db.execute("SELECT name,capacity FROM panels").fetchone() == (
            "original",
            None,
        )
        assert db.execute("SELECT state,token FROM jira_creations").fetchone() == (
            "unknown",
            "reference",
        )

        db.execute(
            "UPDATE roster_settings SET value='permanent' WHERE key='calendar_id'"
        )
        db.commit()
        apply_schema(db, "")
        assert db.execute("SELECT value FROM roster_settings").fetchone() == (
            "permanent",
        )
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_failed_migration_keeps_original_schema_version(tmp_path):
    with sqlite3.connect(tmp_path / "broken.sqlite") as db:
        db.executescript(
            "CREATE TABLE existing(content TEXT); INSERT INTO existing VALUES ('preserve');"
        )
        with pytest.raises(sqlite3.OperationalError):
            apply_schema(db, "CREATE TABLE partial(id INTEGER);\nINVALID SQL;\n")
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert db.execute("SELECT content FROM existing").fetchone() == ("preserve",)
        assert (
            db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone()
            is None
        )


def test_backup_readiness_and_operation_visibility(app, client, tmp_path):
    target = tmp_path / "backup.sqlite"
    with app.app_context():
        db = get_db()
        with db:
            db.execute("INSERT INTO panels(dcim_id,name) VALUES ('safe','preserved')")
        heartbeat("inventory")
        heartbeat("inventory")
    backup = app.test_cli_runner().invoke(args=["backup-db", str(target)])
    assert backup.exit_code == 0, backup.output
    assert app.test_cli_runner().invoke(args=["backup-db", str(target)]).exit_code == 1
    with sqlite3.connect(target) as copied:
        assert copied.execute("SELECT name FROM panels").fetchone() == ("preserved",)
        assert copied.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert client.get("/health/ready").status_code == 200
    status = client.get("/api/operations/status").json
    assert status["database"]["required"] == SCHEMA_VERSION
    assert len(status["worker_heartbeats"]) == 1
    assert status["worker_heartbeats"][0]["worker"] == "inventory"
    assert status["integrations"]["dcim"] == {
        "configured": False,
        "write_enabled": False,
    }
    with app.app_context():
        db = get_db()
        db.execute("PRAGMA user_version=1")
        db.commit()
    assert client.get("/health/ready").status_code == 503
    with app.app_context():
        init_db()
    assert client.get("/health/ready").status_code == 200


def test_explicit_capabilities_and_error_correlation(app, client):
    app.config["ACCOUNTS"]["restricted"] = {
        "role": "operator",
        "capabilities": ["roster.assign"],
    }
    client.environ_base["REMOTE_USER"] = "restricted"
    assert client.get("/").status_code == 200
    assert "הצגת לוגים" not in client.get("/").text
    assert client.get("/api/operations/status").status_code == 403
    denied = client.post("/panels/admin/pullallpanels")
    assert denied.status_code == 403
    assert denied.json["code"] == "forbidden"
    assert denied.headers["X-Request-ID"] == denied.json["request_id"]
    assert denied.headers["Cache-Control"] == "no-store"
    assert client.post("/duty-roster/api/assignments", json={}).status_code == 400
    challenge = app.test_client().get("/")
    assert challenge.status_code == 401
    assert challenge.headers["WWW-Authenticate"].lower().startswith("basic ")


def test_write_enablement_is_per_integration(app):
    from werkzeug.exceptions import ServiceUnavailable

    from omegaApp.security import integration_write_allowed, require_integration_write

    app.testing = False
    app.config["JIRA_WRITE_ENABLED"] = True
    with app.app_context():
        assert not integration_write_allowed("ucs")
        assert integration_write_allowed("jira")
        with pytest.raises(ServiceUnavailable):
            require_integration_write("dcim")


def test_log_search_merges_processes_preserves_tracebacks(
    app, client, tmp_path, monkeypatch
):
    base = tmp_path / "agent.log"
    a = tmp_path / "agent.100.log"
    b = tmp_path / "agent.200.log"
    a.write_text(
        "2026-01-02 12:03:00,000 - worker - ERROR - failure\n  in operation [stage]\n"
    )
    b.write_text("2026-01-02 12:01:00,000 - web - INFO - earlier\n")
    monkeypatch.setattr(LoggerManager(), "log_file", str(base))
    endpoint = "/api/logs/search?start_date=2026-01-02&end_date=2026-01-02"
    records = client.get(endpoint).json["results"]["2026-01-02"]
    assert "earlier" in records[0] and "in operation [stage]" in records[1]
    assert client.get(endpoint + "&keyword=[stage]").json["results"]["2026-01-02"] == [
        records[1]
    ]


def test_v4_campaign_upgrade_retains_approved_serial_order(tmp_path):
    from omegaApp.migrations.upgrade import MIGRATIONS

    schema = Path("omegaApp/schema.sql").read_text()
    with sqlite3.connect(tmp_path / "campaign.sqlite") as db:
        for migrate in MIGRATIONS[:4]:
            migrate(db, schema)
        db.execute("PRAGMA user_version=4")
        db.execute("""INSERT INTO upgrade_campaigns(id,owner,name,starts,ends,wave_size)
                      VALUES('legacy','alice','Old batch',1,2,2)""")
        for position, status in enumerate(["completed", "queued", "queued", "draft"]):
            job = str(position)
            db.execute(
                "INSERT INTO automations(instance_id,user_id,status) VALUES (?,'alice',?)",
                (job, status),
            )
            db.execute(
                "INSERT INTO campaign_jobs VALUES ('legacy',?,?)", (job, position)
            )
        db.commit()
        apply_schema(db, schema)
        apply_schema(db, schema)
        assert db.execute(
            "SELECT mode, parallel_limit FROM upgrade_campaigns"
        ).fetchone() == ("serial", 1)
        assert list(
            db.execute(
                "SELECT wave_no,status FROM campaign_jobs JOIN automations USING(instance_id) ORDER BY position"
            )
        ) == [(0, "completed"), (1, "queued"), (1, "queued"), (2, "draft")]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
