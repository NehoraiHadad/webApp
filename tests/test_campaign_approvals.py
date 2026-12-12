"""Atomic wave boundaries and per-wave dual control for firmware campaigns."""

import time

import pytest

from omegaApp.db import get_db


@pytest.fixture
def proposal(app):
    now = int(time.time())
    app.config["UPGRADE_MAX_PARALLEL"] = 12
    app.config["ACCOUNTS"]["manager"] = {
        "role": "admin",
        "capabilities": ["automation.parallel_approve"],
    }
    jobs = ["trial", "a1", "a2", "b1"]
    with app.app_context(), get_db() as db:
        db.executemany(
            """INSERT INTO automations(instance_id,user_id,serial_number,server_name,
                   data,status,automation_type,plan_fingerprint,plan_json,plan_expires_at)
                   VALUES (?,'alice',?,?,'target','draft','server_upgrade',?,'{}',?)""",
            [(key, key, key, key + "-hash", now + 1200) for key in jobs],
        )
    return {
        "name": "Reviewed maintenance",
        "starts": now - 1,
        "ends": now + 3600,
        "size": 2,
        "jobs": jobs,
        "trial": "trial",
        "mode": "auto",
        "parallel_limit": 6,
        "reason": "Independent workloads",
        "cooldown": 0,
    }


def create(app, client, proposal):
    reply = client.post("/campaigns/", data=proposal)
    assert reply.status_code == 303, reply.text
    with app.app_context():
        key = get_db().execute("SELECT id FROM upgrade_campaigns").fetchone()[0]
    return f"/campaigns/{key}"


def approve(client, url, *jobs, confirm=True):
    fields = {job: job + "-hash" for job in jobs}
    if confirm:
        fields["confirm"] = "yes"
    return client.post(url + "/approve", data={**fields, "jobs": list(jobs)})


def complete(app, *jobs):
    with app.app_context(), get_db() as db:
        db.executemany(
            "UPDATE automations SET status='completed' WHERE instance_id=?",
            [(job,) for job in jobs],
        )


def request_review(app, client, proposal):
    url = create(app, client, proposal)
    assert approve(client, url, "trial", confirm=False).status_code == 400
    assert approve(client, url, "trial").status_code == 303
    complete(app, "trial")
    assert approve(client, url, "a1", "a2").status_code == 303
    with app.app_context():
        token = (
            get_db()
            .execute("SELECT pending_token FROM upgrade_campaigns")
            .fetchone()[0]
        )
    assert token
    return url, {"token": token, "confirm": "yes"}


def test_manager_signature_is_specific_to_owner_and_wave(app, client, proposal):
    url, body = request_review(app, client, proposal)
    assert approve(client, url, "a1", "a2").status_code == 409
    assert client.post(url + "/endorse", data=body).status_code == 403
    client.environ_base["REMOTE_USER"] = "bob"
    assert client.post(url + "/endorse", data=body).status_code == 403
    assert proposal["name"] not in client.get("/campaigns/").text
    client.environ_base["REMOTE_USER"] = "manager"
    assert body["token"] in client.get("/campaigns/").text
    assert (
        client.post(url + "/endorse", data={"token": body["token"]}).status_code == 400
    )
    assert (
        client.post(url + "/endorse", data={**body, "token": "stale"}).status_code
        == 409
    )
    assert client.post(url + "/endorse", data=body).status_code == 303
    assert client.post(url + "/endorse", data=body).status_code == 409
    assert proposal["name"] not in client.get("/campaigns/").text
    with app.app_context():
        db = get_db()
        group = db.execute("SELECT * FROM upgrade_campaigns").fetchone()
        assert (
            group["endorsed_by"] == "manager"
            and group["endorsed_token"] == body["token"]
        )
        assert not group["pending_token"]
        queued = db.execute(
            "SELECT instance_id,approved_by FROM automations WHERE status='queued' ORDER BY instance_id"
        )
        assert [tuple(row) for row in queued] == [("a1", "alice"), ("a2", "alice")]
        audit = db.execute(
            "SELECT phase,actor,message FROM automation_events WHERE instance_id='a1'"
        )
        assert {
            (phase, actor) for phase, actor, msg in audit if proposal["reason"] in msg
        } >= {
            ("campaign_requested", "alice"),
            ("campaign_endorsed", "manager"),
        }
    complete(app, "a1", "a2")
    client.environ_base["REMOTE_USER"] = "alice"
    assert approve(client, url, "b1").status_code == 303
    client.environ_base["REMOTE_USER"] = "manager"
    assert client.post(url + "/endorse", data=body).status_code == 409


@pytest.mark.parametrize(
    "change", ["plan", "reason", "owner", "cap", "incident", "expiry", "cancel"]
)
def test_stale_manager_request_never_partially_queues(app, client, proposal, change):
    url, body = request_review(app, client, proposal)
    if change == "owner":
        app.config["ACCOUNTS"]["alice"]["role"] = "operator"
    elif change == "cap":
        app.config["UPGRADE_MAX_PARALLEL"] = 5
    elif change == "cancel":
        assert client.post(url + "/cancel").status_code == 303
    else:
        with app.app_context(), get_db() as db:
            db.execute(
                {
                    "plan": "UPDATE automations SET plan_json='[]' WHERE instance_id='a1'",
                    "reason": "UPDATE upgrade_campaigns SET reason='Other reason'",
                    "incident": "INSERT INTO issues(serial_number,priority) VALUES ('a2','high')",
                    "expiry": "UPDATE automations SET plan_expires_at=0 WHERE instance_id='a2'",
                }[change]
            )
    client.environ_base["REMOTE_USER"] = "manager"
    assert client.post(url + "/endorse", data=body).status_code == (
        403 if change == "owner" else 409
    )
    with app.app_context():
        assert (
            not get_db()
            .execute("SELECT 1 FROM automations WHERE status='queued'")
            .fetchone()
        )


def test_cooldown_and_partial_retry_cannot_pull_in_next_wave(app, client, proposal):
    url = create(
        app,
        client,
        {**proposal, "mode": "parallel", "parallel_limit": 5, "cooldown": 5},
    )
    assert approve(client, url, "trial").status_code == 303
    complete(app, "trial")
    assert approve(client, url, "a1", "a2").status_code == 409
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE campaign_jobs SET finished_at=finished_at-301 WHERE instance_id='trial'"
        )
    assert approve(client, url, "a1", "a2").status_code == 303
    with app.app_context(), get_db() as db:
        db.execute("UPDATE automations SET status='draft' WHERE instance_id='a2'")
    assert approve(client, url, "a2").status_code == 409
    complete(app, "a1")
    assert approve(client, url, "a2", "b1").status_code == 409
    assert approve(client, url, "a2").status_code == 303
    complete(app, "a2")
    assert approve(client, url, "b1").status_code == 409


def test_parallel_mode_requires_capability_and_valid_bounds(app, client, proposal):
    client.environ_base["REMOTE_USER"] = "bob"
    assert client.post("/campaigns/", data=proposal).status_code == 403
    client.environ_base["REMOTE_USER"] = "alice"
    for invalid in [
        {"mode": "other"},
        {"parallel_limit": 1},
        {"parallel_limit": 13},
        {"reason": "   "},
        {"reason": "x" * 301},
        {"cooldown": -1},
        {"cooldown": 1441},
        {"cooldown": "bad"},
    ]:
        assert (
            client.post("/campaigns/", data={**proposal, **invalid}).status_code == 400
        )


def test_worker_rechecks_manager_after_endorsement(app, client, proposal):
    url, body = request_review(app, client, proposal)
    client.environ_base["REMOTE_USER"] = "manager"
    assert client.post(url + "/endorse", data=body).status_code == 303
    app.config["ACCOUNTS"]["manager"]["capabilities"] = []
    with app.app_context():
        assert app.automationManager.run_next()
        row = (
            get_db()
            .execute(
                "SELECT status,attempt,message FROM automations WHERE instance_id='a1'"
            )
            .fetchone()
        )
        assert row["status"] == "review_required" and row["attempt"] == 0
        assert "מנהל" in row["message"]
