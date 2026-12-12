import time

import pytest

from omegaApp.asset_registry import observe
from omegaApp.db import get_db


@pytest.fixture
def campaign(app, client):
    with app.app_context(), get_db() as db:
        now = int(time.time())
        for job in ["first", "second", "trial"]:
            db.execute(
                """INSERT INTO automations(instance_id,user_id,serial_number,server_name,
                   data,status,automation_type,plan_fingerprint,plan_json,plan_expires_at)
                   VALUES (?,'alice',?,?,'target','draft','server_upgrade',?,'{}',?)""",
                (job, job, job, job + "-review", now + 600),
            )
    reply = client.post(
        "/campaigns/",
        data={
            "name": "Night shift",
            "jira": "chg-12",
            "starts": now - 1,
            "ends": now + 1800,
            "size": 2,
            "jobs": ["first", "second", "trial"],
            "trial": "trial",
        },
    )
    assert reply.status_code == 303
    with app.app_context():
        key = get_db().execute("SELECT id FROM upgrade_campaigns").fetchone()[0]
    return f"/campaigns/{key}"


def approve(client, url, jobs):
    data = {job: job + "-review" for job in jobs}
    return client.post(url + "/approve", data={"jobs": jobs, **data})


def test_trial_required_before_wave_and_issue_blocks_dispatch(app, client, campaign):
    page = client.get("/campaigns/")
    assert page.status_code == 200 and "CHG-12" in page.text
    bypass = client.post(
        "/api/automations/start-automation",
        json={
            "instance_id": "first",
            "automation_type": "server_upgrade",
            "fingerprint": "first-review",
        },
    )
    assert bypass.status_code == 409
    assert approve(client, campaign, ["first", "second"]).status_code == 409
    assert approve(client, campaign, ["trial"]).status_code == 303
    assert approve(client, campaign, ["trial"]).status_code == 409
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE automations SET status='completed' WHERE instance_id='trial'"
        )
        db.execute(
            "INSERT INTO issues(serial_number,priority,status) VALUES('second','high','open')"
        )
    assert approve(client, campaign, ["first", "second"]).status_code == 409
    with app.app_context(), get_db() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM automations WHERE status='queued'"
            ).fetchone()[0]
            == 0
        )
        db.execute("UPDATE issues SET status='resolved'")
    assert approve(client, campaign, ["first", "second"]).status_code == 303
    with app.app_context():
        db = get_db()
        with db:
            db.execute("UPDATE issues SET status='open',serial_number='first'")
        assert app.automationManager.run_next()
        assert app.automationManager.run_next()
        assert not app.automationManager.run_next()
        assert (
            db.execute(
                "SELECT count(*) FROM automations WHERE status='review_required'"
            ).fetchone()[0]
            == 2
        )


def test_cancel_scoped_and_window_rechecked(app, client, campaign):
    client.environ_base["REMOTE_USER"] = "bob"
    assert client.post(campaign + "/cancel").status_code == 404
    assert "Night shift" not in client.get("/campaigns/").text
    client.environ_base["REMOTE_USER"] = "alice"
    assert approve(client, campaign, ["trial"]).status_code == 303
    with app.app_context():
        db = get_db()
        with db:
            db.execute("UPDATE upgrade_campaigns SET ends=1")
        assert app.automationManager.run_next()
        assert (
            db.execute(
                "SELECT status FROM automations WHERE instance_id='trial'"
            ).fetchone()[0]
            == "review_required"
        )
    assert client.post(campaign + "/cancel").status_code == 303
    assert approve(client, campaign, ["trial"]).status_code == 409


def test_retirement_protects_both_entry_points(app, client, campaign):
    with app.app_context(), get_db() as db:
        key = observe(db, "trial", "inventory")
        db.execute(
            "INSERT INTO asset_lifecycle(asset_id,revision,state,note,actor) VALUES(?,1,'retired','done','alice')",
            (key,),
        )
    assert approve(client, campaign, ["trial"]).status_code == 409
    with app.app_context(), get_db() as db:
        db.execute("DELETE FROM campaign_jobs WHERE instance_id='trial'")
    assert (
        client.post(
            "/api/automations/start-automation",
            json={
                "instance_id": "trial",
                "automation_type": "server_upgrade",
                "fingerprint": "trial-review",
            },
        ).status_code
        == 409
    )


def test_directory_and_comparison(app, client):
    with app.app_context(), get_db() as db:
        for serial in ("AAA", "BBB"):
            observe(db, serial, "ucs", hostname=serial + "-node", model="M")
    response = client.get("/assets/?compare=AAA&compare=BBB")
    assert (
        response.status_code == 200
        and "AAA-node" in response.text
        and "BBB-node" in response.text
    )
    assert 'class="different"' in response.text
    assert client.get("/assets/?q=aaa").text.count("BBB-node") == 0


def test_review_displays_plan_and_only_links_to_configured_jira(app, client, campaign):
    with app.app_context(), get_db() as db:
        db.execute(
            """UPDATE automations SET plan_json='{"source_version":"1.1",
                "steps":[{"package":"ServerPkg","version":"2.0"}],
                "outage":"Manual reboot"}' WHERE instance_id='trial'"""
        )
    app.config["JIRA_SERVER"] = "https://jira.example.org/company/"
    page = client.get("/campaigns/")
    assert page.status_code == 200
    assert 'href="https://jira.example.org/company/browse/CHG-12"' in page.text
    assert "<bdi>ServerPkg</bdi>" in page.text
    assert "<bdi>Manual reboot</bdi>" in page.text
    app.config["JIRA_SERVER"] = "https://user:unsafe@jira.example.org"
    page = client.get("/campaigns/")
    assert "CHG-12" in page.text and "/browse/CHG-12" not in page.text
    assert "unsafe" not in page.text
