"""Exercise the actual campaign queue and SQLite transactions without hardware."""

import json
import threading
import time

import pytest
from flask import current_app

from omegaApp import automation_manager
from omegaApp.asset_registry import observe
from omegaApp.automation_journal import record_event
from omegaApp.db import get_db
from omegaApp.modules.firmware import approval_fingerprint
from omegaApp.modules.upgrade_domains import approval_evidence


def queue_wave(app, *, mode="parallel", count=2, limit=2, overlap=None):
    """A completed trial followed by an approved wave of independent Dell jobs."""
    now = int(time.time())
    expires = now + 1800
    domains = {}
    app.config.update(
        DELL_WRITE_ENABLED=True,
        UPGRADE_DOMAINS=domains,
        UPGRADE_MAX_PARALLEL=20,
        UPGRADE_JIRA_APPROVED_STATUSES=[],
        UPGRADE_VMWARE_MIN_REMAINING=0,
    )
    with get_db() as db:
        db.execute(
            """INSERT INTO upgrade_campaigns
               (id, owner, name, starts, ends, wave_size, mode, parallel_limit)
               VALUES ('batch','alice','Maintenance',?,?,?,?,?)""",
            (now - 120, expires, count, mode, limit),
        )
        for position in range(count + 1):
            key = f"job-{position}"
            serial = f"TAG{position}"
            rack = f"R{position}"
            controller = f"idrac{position}"
            domains[serial] = [f"cluster:{position}", f"power:{position}"]
            if position == 2:
                if overlap == "rack":
                    rack = " r1 "
                elif overlap == "controller":
                    controller = "IDRAC1"
                elif overlap == "feed":
                    domains[serial][1] = "POWER:1"
                elif overlap == "missing mapping":
                    del domains[serial]
                elif overlap == "missing rack":
                    rack = None
            observe(db, serial, "inventory", location={"rack": rack})
            plan = {"provider": "dell", "serial": serial, "server_dn": controller}
            db.execute(
                """INSERT INTO automations
                   (instance_id,user_id,approved_by,serial_number,server_name,
                    automation_type,status,plan_json,plan_expires_at,plan_fingerprint)
                   VALUES (?,'alice','alice',?,?,'dell_upgrade',?,?,?,?)""",
                (
                    key,
                    serial,
                    controller,
                    "queued" if position else "completed",
                    json.dumps(plan),
                    expires,
                    approval_fingerprint(key, plan, expires),
                ),
            )
            db.execute(
                """INSERT INTO campaign_jobs
                   (campaign_id,instance_id,position,wave_no,finished_at)
                   VALUES ('batch',?,?,?,?)""",
                (key, position, int(position > 0), None if position else now - 60),
            )

        group = db.execute("SELECT * FROM upgrade_campaigns").fetchone()
        for row in db.execute(
            "SELECT a.*, j.wave_no FROM automations a JOIN campaign_jobs j USING(instance_id)"
        ).fetchall():
            db.execute(
                "UPDATE campaign_jobs SET approved_evidence=? WHERE instance_id=?",
                (approval_evidence(db, group, row), row["instance_id"]),
            )


def simulate_hardware(app, *, paired=False, failure=None):
    """Require both jobs to be inside run() before either can report completion."""
    barrier = threading.Barrier(2, timeout=5) if paired else None
    calls = []

    class SimulatedUpgrade:
        def __init__(self, job):
            self.job = job

        async def run(self, job):
            assert self.job == job
            assert current_app._get_current_object() is app
            db = get_db()
            calls.append((job, db, threading.get_ident()))
            if barrier and job in {"job-1", "job-2"}:
                barrier.wait()
            if job == "job-1" and failure == "crash":
                raise RuntimeError("Unexpected adapter interruption")
            status = failure if job == "job-1" and failure else "completed"
            with db:
                updated = db.execute(
                    """UPDATE automations SET status=?
                       WHERE instance_id=? AND status='running' AND attempt=1""",
                    (status, job),
                )
                assert updated.rowcount == 1
                record_event(db, job, status, "Simulated firmware result")

    app.automationManager.register_automation("dell_upgrade", SimulatedUpgrade)
    return calls


def statuses():
    return dict(get_db().execute("SELECT instance_id,status FROM automations"))


@pytest.mark.parametrize("mode", ["parallel", "auto"])
def test_independent_jobs_overlap_in_separate_contexts_and_respect_cap(app, mode):
    with app.app_context():
        queue_wave(app, mode=mode, count=3, limit=2)
        calls = simulate_hardware(app, paired=True)
        assert automation_manager.run_batch(app.automationManager) == 2
        assert {job for job, _, _ in calls} == {"job-1", "job-2"}
        assert len({connection for _, connection, _ in calls}) == 2
        assert len({thread for _, _, thread in calls}) == 2
        assert statuses() == {
            "job-0": "completed",
            "job-1": "completed",
            "job-2": "completed",
            "job-3": "queued",
        }
        assert automation_manager.run_batch(app.automationManager) == 1
        assert automation_manager.run_batch(app.automationManager) == 0
        assert statuses()["job-3"] == "completed"
        assert len(calls) == 3


@pytest.mark.parametrize(
    "overlap", ["rack", "controller", "feed", "missing mapping", "missing rack"]
)
def test_shared_or_unverified_resources_force_serial_execution(app, overlap):
    with app.app_context():
        queue_wave(app, overlap=overlap)
        calls = simulate_hardware(app)
        assert automation_manager.run_batch(app.automationManager) == 1
        assert [job for job, _, _ in calls] == ["job-1"]
        assert statuses()["job-2"] == "queued"
        assert automation_manager.run_batch(app.automationManager) == 1
        assert [job for job, _, _ in calls] == ["job-1", "job-2"]
        assert set(statuses().values()) == {"completed"}


@pytest.mark.parametrize(
    ("failure", "expected"), [("failed", "failed"), ("crash", "recovery_required")]
)
def test_failure_stops_further_dispatch_without_replaying_active_peers(
    app, failure, expected
):
    with app.app_context():
        queue_wave(app, count=3)
        calls = simulate_hardware(app, paired=True, failure=failure)
        assert automation_manager.run_batch(app.automationManager) == 2
        assert statuses()["job-1"] == expected
        assert statuses()["job-2"] == "completed"
        for _ in range(2):
            automation_manager.run_batch(app.automationManager)
        assert sorted(job for job, _, _ in calls) == ["job-1", "job-2"]
        assert (
            get_db()
            .execute("SELECT attempt FROM automations WHERE instance_id='job-3'")
            .fetchone()[0]
            == 0
        )
        assert (
            get_db()
            .execute(
                "SELECT 1 FROM automation_events WHERE instance_id='job-1' AND phase=?",
                (expected,),
            )
            .fetchone()
        )


def test_lowered_site_cap_requires_review_of_existing_approval(app):
    with app.app_context():
        queue_wave(app, count=2, limit=2)
        calls = simulate_hardware(app)
        app.config["UPGRADE_MAX_PARALLEL"] = 1
        for _ in range(2):
            automation_manager.run_batch(app.automationManager)
        assert not calls
        assert statuses()["job-1"] == "review_required"
        assert statuses()["job-2"] == "review_required"


def test_once_runs_only_one_job_and_recovers_interrupted_peer(app):
    with app.app_context():
        queue_wave(app, count=3)
        calls = simulate_hardware(app)
    runner = app.test_cli_runner()
    result = runner.invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    assert [job for job, _, _ in calls] == ["job-1"]
    with app.app_context(), get_db() as db:
        db.execute(
            "UPDATE automations SET status='running',attempt=1 WHERE instance_id='job-2'"
        )
    result = runner.invoke(args=["automation-worker", "--once"])
    assert result.exit_code == 0, result.exception
    with app.app_context():
        assert statuses()["job-2"] == "recovery_required"
        assert [job for job, _, _ in calls] == ["job-1"]


def test_auto_selects_a_later_independent_peer_without_running_conflicting_job(app):
    with app.app_context():
        queue_wave(app, mode="auto", count=3, overlap="rack")
        calls = simulate_hardware(app)
        assert automation_manager.run_batch(app.automationManager) == 2
        assert sorted(job for job, _, _ in calls) == ["job-1", "job-3"]
        assert statuses()["job-2"] == "queued"
        assert automation_manager.run_batch(app.automationManager) == 1
        assert set(statuses().values()) == {"completed"}


def test_changed_rack_during_preflight_invalidates_entire_selection(app, monkeypatch):
    from omegaApp.modules import upgrade_dispatch

    def move_peer(job, group):
        if job["instance_id"] == "job-2":
            with app.app_context(), get_db() as db:
                observe(db, "TAG2", "inventory", location={"rack": "R1"})
        return frozenset()

    with app.app_context():
        queue_wave(app)
        calls = simulate_hardware(app)
        monkeypatch.setattr(upgrade_dispatch, "preflight", move_peer)
        assert automation_manager.run_batch(app.automationManager) == 1
        assert not calls
        assert statuses()["job-2"] == "review_required"
        assert automation_manager.run_batch(app.automationManager) == 1
        assert statuses()["job-1"] == "review_required"
        assert not calls


@pytest.mark.parametrize("result", ["overlap", "unavailable", "cancel"])
def test_live_constraints_checked_before_atomic_claim(app, monkeypatch, result):
    from omegaApp.modules import upgrade_dispatch
    from omegaApp.modules.firmware import ReviewRequired

    def check(job, group):
        assert not get_db().in_transaction
        if job["instance_id"] == "job-2":
            if result == "unavailable":
                raise ReviewRequired("Unconfirmed change request")
            if result == "cancel":
                with app.app_context(), get_db() as db:
                    db.execute("UPDATE upgrade_campaigns SET canceled=1")
        return frozenset({"cluster:live"})

    with app.app_context():
        queue_wave(app)
        calls = simulate_hardware(app)
        monkeypatch.setattr(upgrade_dispatch, "preflight", check)
        automation_manager.run_batch(app.automationManager)
        if result == "overlap":
            assert [job for job, _, _ in calls] == ["job-1"]
            assert statuses()["job-2"] == "queued"
        else:
            assert not calls
            automation_manager.run_batch(app.automationManager)
            assert not calls
            assert statuses()["job-1"] == "review_required"
