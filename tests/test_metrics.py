from omegaApp.db import get_db
from omegaApp.settings import deployment_options


def test_metrics_require_opt_in_and_operator_visibility(app, client, monkeypatch):
    monkeypatch.delenv("OMEGA_METRICS_ENABLED", raising=False)
    app.config["METRICS_ENABLED"] = deployment_options()["METRICS_ENABLED"]
    assert client.get("/metrics").status_code == 404
    monkeypatch.setenv("OMEGA_METRICS_ENABLED", "true")
    app.config["METRICS_ENABLED"] = deployment_options()["METRICS_ENABLED"]
    assert app.test_client().get("/metrics").status_code == 401
    client.environ_base["REMOTE_USER"] = "bob"
    assert client.get("/metrics").status_code == 403
    app.config["ACCOUNTS"]["bob"]["capabilities"] = ["ops.read"]
    assert client.get("/metrics").status_code == 200


def test_metrics_only_export_numeric_data_and_fixed_labels(app, client):
    app.config.update(METRICS_ENABLED=True, JIRA_API_TOKEN="HIDDEN")
    with app.app_context(), get_db() as db:
        db.executemany(
            """INSERT INTO automations(instance_id,user_id,server_name,status,phase)
               VALUES (?, 'HIDDEN-user', 'HIDDEN-host', ?, 'HIDDEN-phase')""",
            [("HIDDEN-1", "queued"), ("HIDDEN-2", 'HIDDEN"\nstatus')],
        )
        db.executemany(
            "INSERT INTO worker_heartbeats(worker,last_seen_at) VALUES (?,?)",
            [("HIDDEN-worker", 202), ("ucs", 101)],
        )
    response = client.get("/metrics")
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.content_type == "text/plain; version=0.0.4; charset=utf-8"
    text = response.get_data(as_text=True)
    assert "HIDDEN" not in text
    assert "omega_schema_ready 1\n" in text
    assert 'omega_queue_items{queue="automations",state="queued"} 1\n' in text
    assert 'omega_queue_items{queue="automations",state="other"} 1\n' in text
    assert 'omega_queue_items{queue="panel_sync",state="conflict"} 0\n' in text
    assert 'omega_worker_last_seen_timestamp_seconds{worker="ucs"} 101\n' in text
    assert text.endswith("\n")


def test_unavailable_schema_does_not_report_empty_queues(app, client):
    app.config["METRICS_ENABLED"] = True
    with app.app_context(), get_db() as db:
        db.execute("PRAGMA user_version = 0")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert b"omega_schema_ready 0\n" in response.data
    assert b"omega_queue_items" not in response.data
