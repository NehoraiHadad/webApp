"""Approval gates on real reconciliation, with local TLS simulated Jira, ITA and monitor."""

import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest
from test_work_e2e import bridge as bridge  # noqa: PLC0414
from test_work_e2e import dcim_orders as dcim_orders  # noqa: PLC0414
from test_work_e2e import jira_orders as jira_orders  # noqa: PLC0414

from omegaApp.asset_registry import observe
from omegaApp.db import get_db
from omegaApp.migrations.upgrade import apply_schema
from omegaApp.work import verification
from omegaApp.work.checks import validate_checks
from omegaApp.work.engine import synchronize
from omegaApp.work.store import get, migrate


def submit(client, action, item=1, **options):
    rev = get(get_db(), item)["revision"]
    return client.post(
        f"/work/{item}/verify", data={"revision": rev, "action": action, **options}
    ).status_code


def test_manual_work_order_verification_both_directions(bridge, client):
    jira, dcim = bridge
    issue = jira.entry("101", serial="", title="סקירת נהלים")
    synchronize()
    order = next(iter(dcim.rows.values()))
    assert submit(client, "attach", kind="inventory") == 400
    assert submit(client, "attach", kind="manual") == 303
    assert submit(client, "attach", kind="inventory") == 400
    assert submit(client, "attach", kind="manual") == 409
    order.update(state="Closed", version=2)
    assert synchronize() == {"blocked": 1}
    assert issue["fields"]["status"]["statusCategory"]["key"] == "new"
    assert submit(client, "confirm", note="x") == 400
    assert submit(client, "confirm", note="נבדקה טיוטה מול הצוות") == 303
    assert synchronize() == {"synced": 1}
    assert issue["fields"]["status"]["statusCategory"]["key"] == "done"
    assert submit(client, "confirm", note="פעולה כפולה") == 409
    order.update(state="New", version=3)
    assert synchronize() == {"synced": 1}
    assert verification.lookup(get_db(), 1)["state"] == "pending"
    assert submit(client, "confirm", note="אישור חדש") == 303
    issue["fields"]["summary"] = "סקירת תהליך אחר"
    issue["fields"]["status"]["statusCategory"]["key"] = "done"
    issue["fields"]["updated"] = "2026-12-31T09:31:00Z"
    assert synchronize() == {"blocked": 1}
    assert order["state"] == "New"
    assert verification.lookup(get_db(), 1)["state"] == "pending"
    assert "סקירת תהליך אחר" in client.get("/work/").text
    assert submit(client, "confirm", note="אושר מחדש בישיבה") == 303
    assert synchronize() == {"synced": 1}
    assert order["state"] == "Closed"


@pytest.fixture
def monitor(app, local_https):
    lab = SimpleNamespace(override={}, calls=[], redirect=False)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            values = dict(parse_qsl(url.query, keep_blank_values=True))
            lab.calls.append((url.path, values, self.headers.get("Authorization")))
            if lab.redirect:
                self.send_response(302)
                self.send_header("Location", "/other")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        **values,
                        "passed": True,
                        "observed_at": int(time.time()),
                        "evidence_id": "result-1",
                        **lab.override,
                    }
                ).encode()
            )

        def log_message(self, *args):
            pass

    port, ca = local_https(Handler)
    app.config.update(
        WORK_CHECKS={"ng": {"label": "אימות גישה לרשת NG", "max_age": 120}},
        WORK_MONITOR_URL=f"https://127.0.0.1:{port}/evidence",
        WORK_MONITOR_CA=str(ca),
        WORK_MONITOR_TOKEN="local-monitor",
    )
    validate_checks(app.config)
    return lab


def test_ng_monitor_checked_before_closing_jira_task(bridge, client, monitor):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101", title="אישור קישוריות NG")
    child = jira.entry("102", serial="SRV101", title="בדיקת שירות", parent="101")
    synchronize()
    assert submit(client, "attach", item=2, kind="ng") == 303
    assert submit(client, "confirm", item=2, note="עקיפה ידנית") == 400
    child["fields"]["status"]["statusCategory"]["key"] = "done"
    task = next(v for v in dcim.rows.values() if v["orderId"])
    monitor.override = {"passed": False}
    assert synchronize()["blocked"] == 1
    assert task["state"] == "New"
    assert verification.lookup(get_db(), 2)["state"] == "failed"
    path, request, header = monitor.calls[0]
    assert path == "/evidence" and header == "Bearer local-monitor"
    assert request["check"] == "ng" and request["serial"] == "SRV101"
    assert (
        request["jira_id"] == "102"
        and request["dcim_id"] == get(get_db(), 2)["dcim_id"]
    )
    for bad in (
        {"observed_at": 1},
        {"jira_id": "101"},
        {"passed": "true"},
        {"request_id": "old"},
        {"observed_at": int(time.time()) + 3600},
    ):
        monitor.override = bad
        assert submit(client, "run", item=2) == 303
        assert synchronize()["blocked"] == 1
        assert task["state"] == "New"
    monitor.override = {}
    monitor.redirect = True
    assert submit(client, "run", item=2) == 303
    assert synchronize()["blocked"] == 1
    assert len(monitor.calls) == 7
    monitor.redirect = False
    assert submit(client, "run", item=2) == 303
    assert synchronize() == {"synced": 2}
    assert task["state"] == "Closed"
    assert synchronize() == {"synced": 2}
    assert len(monitor.calls) == 8
    body = client.get("/work/").text
    assert "result-1" in body and "local-monitor" not in body


def test_delayed_monitor_and_configuration_change(
    app, bridge, client, monitor, monkeypatch
):
    jira, dcim = bridge
    now = int(time.time())
    monkeypatch.setattr(time, "time", lambda: now)
    app.config["WORK_CHECKS"]["ng"]["repeat_after"] = 1800
    issue = jira.entry("101", serial="", title="בדיקת שירות")
    synchronize()
    assert submit(client, "attach", kind="ng") == 303
    assert submit(client, "run") == 303
    assert synchronize() == {"synced": 1}
    check = verification.lookup(get_db(), 1)
    assert check["state"] == "waiting" and check["due_at"] == now + 1800
    assert submit(client, "run") == 409
    issue["fields"]["status"]["statusCategory"]["key"] = "done"
    now += 1799
    assert synchronize() == {"blocked": 1}
    assert len(monitor.calls) == 1
    now += 1
    monitor.override = {"evidence_id": "result-2"}
    assert synchronize() == {"synced": 1}
    assert len(monitor.calls) == 2
    assert next(iter(dcim.rows.values()))["state"] == "Closed"


def test_order_template_prerequisite_and_inventory(bridge, client):
    jira, dcim = bridge
    jira.entry("101", serial="SRV101")
    synchronize()
    db = get_db()
    data = {
        "revision": get(db, 1)["revision"],
        "step": ["עדכון מצאי", "אישור מסירה"],
        "sequence": "yes",
        "check": ["inventory", "unknown"],
        "save_as": "מסירה",
        "confirm": "yes",
    }
    assert client.post("/work/1/plan", data=data).status_code == 400
    assert not db.execute("SELECT * FROM work_templates").fetchall()
    assert not db.execute("SELECT * FROM work_checks").fetchall()
    data["check"] = ["inventory", "manual"]
    assert client.post("/work/1/plan", data=data).status_code == 303
    assert synchronize() == {"synced": 3}
    assert submit(client, "confirm", item=3, note="אישור מסירה") == 409
    children = sorted(
        (r for r in dcim.rows.values() if r["orderId"]), key=lambda r: r["id"]
    )
    for child in children:
        child.update(version=child["version"] + 1, state="Closed")
    assert synchronize()["blocked"] == 2
    assert verification.lookup(db, 2)["state"] == "failed"
    observe(db, "SRV101", "dcim", dcim_id="linked-1")
    db.commit()
    assert submit(client, "run", item=2) == 303
    assert synchronize()["blocked"] == 1
    assert submit(client, "confirm", item=3, note="אישור מסירה") == 303
    assert synchronize() == {"synced": 3}
    assert all(
        i["fields"]["status"]["statusCategory"]["key"] == "done"
        for i in jira.issues.values()
        if i["id"] != "101"
    )


def test_local_ita_discovery(app, dcim_orders, tmp_path):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["work", "inspect-ita"])
    assert result.exit_code == 0, result.output
    assert (
        "GET   /work-orders" in result.output and "PATCH /work-tasks" in result.output
    )
    assert "passed local route checks" in result.output
    assert not dcim_orders.writes
    other = tmp_path / "other.json"
    other.write_text('{"paths":{"/assets":{"get":{}}}}')
    assert runner.invoke(args=["work", "inspect-ita", str(other)]).exit_code == 1


def test_v6_upgrade_preserves_work_order(tmp_path):
    with sqlite3.connect(tmp_path / "existing.db") as db:
        migrate(db, "")
        db.execute("PRAGMA user_version=6")
        db.execute("INSERT INTO work_items(token,title) VALUES ('token','original')")
        db.commit()
        for _ in range(2):
            apply_schema(db, Path("omegaApp/schema.sql").read_text())
        assert db.execute("SELECT title FROM work_items").fetchone() == ("original",)
        assert db.execute("SELECT COUNT(*) FROM work_checks").fetchone() == (0,)


def test_control_permissions_config_drift_and_revision(app, client, bridge, monitor):
    jira, dcim = bridge
    jira.entry("101", serial="", title="בדיקת שירות")
    synchronize()
    original = get(get_db(), 1)["revision"]
    client.environ_base["REMOTE_USER"] = "reader"
    assert submit(client, "attach", kind="ng") == 403
    client.environ_base["REMOTE_USER"] = "alice"
    assert submit(client, "attach", kind="ng") == 303
    assert (
        client.post(
            "/work/1/verify", data={"revision": original, "action": "run"}
        ).status_code
        == 409
    )
    app.config["WORK_CHECKS"]["ng"]["max_age"] = 200
    assert submit(client, "run") == 409
    app.config["WORK_CHECKS"] = {}
    assert submit(client, "run") == 409
    next(iter(dcim.rows.values())).update(state="Closed", version=2)
    assert synchronize() == {"blocked": 1}
    assert not monitor.calls
    assert jira.issues["101"]["fields"]["status"]["statusCategory"]["key"] == "new"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://user:pass@example.org",
        "https://example.org/?api=key",
        "https://example.org/#frag",
    ],
)
def test_reject_monitor_url_with_credentials_or_non_tls(url):
    with pytest.raises(ValueError):
        validate_checks(
            {
                "WORK_CHECKS": {"ng": {"label": "NG"}},
                "WORK_MONITOR_URL": url,
                "WORK_MONITOR_TOKEN": "token",
                "WORK_MONITOR_CA": True,
            }
        )
