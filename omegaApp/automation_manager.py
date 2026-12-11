"""Durable queue for explicitly approved automation jobs."""

import asyncio
import getpass
import json
import time
import uuid

import click
from filelock import FileLock
from flask import current_app, g
from flask.cli import with_appcontext
from werkzeug.exceptions import Conflict, NotFound

from .automation_journal import record_event
from .db import get_db
from .worker_status import heartbeat
from .modules.ucs_plan import ReviewRequired, build_plan, fingerprint
from .modules.update_firmware_server import inventory_handle
from .security import allowed, integration_write_allowed, require_integration_write

EDITABLE = {"draft", "pending", "review_required"}


def owned_job(db, job):
    row = db.execute(
        "SELECT * FROM automations WHERE instance_id=? AND user_id=?", (job, g.username)
    ).fetchone()
    if row is None:
        raise NotFound("Automation not found")
    return row


def allowed_actions(row):
    actions = ["events"]
    if allowed("automation.prepare"):
        actions.append("untrack")
    if row["status"] in EDITABLE:
        if allowed("automation.prepare"):
            actions.append("preview")
        if (
            row["plan_fingerprint"]
            and (row["plan_expires_at"] or 0) > time.time()
            and allowed("automation.execute")
            and integration_write_allowed("ucs")
        ):
            actions.append("start")
    if row["status"] in EDITABLE | {"queued", "running"} and allowed(
        "automation.execute"
    ):
        actions.append("stop")
    if (
        row["status"] == "running"
        and row["phase"] == "awaiting_ack"
        and not row["maintenance_ack_by"]
        and allowed("automation.execute")
        and integration_write_allowed("ucs")
    ):
        actions.append("ack")
    return actions


def serialize_job(row):
    data = dict(row)
    data["plan"] = json.loads(data.pop("plan_json") or "null")
    if row["phase"] == "awaiting_ack":
        data["wait_event"] = (
            get_db()
            .execute(
                "SELECT MAX(id) FROM automation_events WHERE instance_id=? AND phase='awaiting_ack'",
                (row["instance_id"],),
            )
            .fetchone()[0]
        )
    data["write_enabled"] = integration_write_allowed("ucs")
    data["allowed_actions"] = allowed_actions(row)
    return data


class AutomationManager:
    def __init__(self, app):
        self.automation_types = {}
        app.cli.add_command(worker)
        app.cli.add_command(resolve_job)

    def register_automation(self, name, implementation):
        self.automation_types[name] = implementation

    def prepare_automation(self, automation_type, params, *, instance_id=None):
        if automation_type not in self.automation_types:
            raise ValueError("Unknown automation type")
        if not isinstance(params, dict):
            raise ValueError("Missing automation parameters")
        if (
            automation_type == "server_upgrade"
            and params.get("provider", "ucs") != "ucs"
        ):
            raise ValueError("This firmware workflow accepts only Cisco UCS servers")
        version = params.get("firmware_version") or params.get("data")
        fields = [params.get("server_name"), params.get("serial_number"), version]
        if not all(isinstance(v, str) and v.strip() for v in fields):
            raise ValueError(
                "Server name, serial number and firmware version are required"
            )
        fields = [value.strip() for value in fields]
        direct = params.get("force_direct_upgrade", False)
        if not isinstance(direct, bool):
            raise ValueError("force_direct_upgrade must be boolean")
        job = (
            str(uuid.UUID(instance_id))
            if instance_id is not None
            else str(uuid.uuid4())
        )
        db = get_db()
        with db:
            db.execute(
                """INSERT INTO automations
                (instance_id,user_id,server_name,serial_number,data,status,automation_type,
                 force_direct_upgrade,intermediate_version,tamplate,progress,message,created_at)
                VALUES (?,?,?,?,?,'draft',?,?,?,'',0,'Draft',CURRENT_TIMESTAMP)""",
                (
                    job,
                    g.username,
                    *fields,
                    automation_type,
                    direct,
                    params.get("intermediate_version"),
                ),
            )
        return dict(
            db.execute(
                "SELECT * FROM automations WHERE instance_id=?", (job,)
            ).fetchone()
        )

    def preview(self, job):
        db = get_db()
        row = owned_job(db, job)
        if row["status"] not in EDITABLE:
            raise Conflict("Only an unapproved job can be previewed")
        plan, status, message = None, "draft", "Review the observed upgrade plan"
        try:
            with inventory_handle() as handle:
                plan = build_plan(handle, row)
        except ReviewRequired as exc:
            plan, status, message = exc.observations, "review_required", str(exc)
        except Exception:
            current_app.logger.warning("UCS preview inventory unavailable for %s", job)
            status, message = (
                "review_required",
                "Unable to verify inventory with UCS Central",
            )
        expires = int(time.time()) + int(
            current_app.config.get("UCS_PLAN_TTL_SECONDS", 900)
        )
        with db:
            db.execute("BEGIN IMMEDIATE")
            if owned_job(db, job)["status"] not in EDITABLE:
                raise Conflict("Job changed during inventory lookup")
            db.execute(
                """UPDATE automations SET plan_json=?,plan_fingerprint=?,plan_expires_at=?,
                    status=?,message=?,approved_by=NULL WHERE instance_id=?""",
                (
                    json.dumps(plan) if plan else None,
                    fingerprint({"plan": plan, "job": job, "expires": expires})
                    if status == "draft" and plan
                    else None,
                    expires if status == "draft" and plan else None,
                    status,
                    message,
                    job,
                ),
            )
            record_event(db, job, "preview", message, g.username)
        return serialize_job(owned_job(db, job))

    def acknowledge(self, job, supplied, attempt, wait_event):
        db = get_db()
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_job(db, job)
            require_integration_write("ucs")
            latest = db.execute(
                "SELECT MAX(id) FROM automation_events WHERE instance_id=? AND phase='awaiting_ack'",
                (job,),
            ).fetchone()[0]
            if (
                "ack" not in allowed_actions(row)
                or supplied != row["plan_fingerprint"]
                or row["attempt"] != attempt
                or latest is None
                or wait_event != latest
            ):
                raise Conflict(
                    "This maintenance acknowledgement is no longer available"
                )
            db.execute(
                "UPDATE automations SET maintenance_ack_by=? WHERE instance_id=?",
                (g.username, job),
            )
            record_event(
                db,
                job,
                "acknowledged",
                "Operator approved the pending maintenance reboot",
                g.username,
            )

    def change_state(self, job, operation, kind=None, supplied=None):
        db = get_db()
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = owned_job(db, job)
            status = row["status"]
            if operation == "start":
                require_integration_write("ucs")
                if (
                    row["automation_type"] != kind
                    or "start" not in allowed_actions(row)
                    or supplied != row["plan_fingerprint"]
                ):
                    raise Conflict("Automation cannot be started in its current state")
                busy = db.execute(
                    """SELECT 1 FROM automations WHERE trim(serial_number)=trim(?) COLLATE NOCASE
                          AND status IN ('queued','running','stopping','recovery_required')""",
                    (row["serial_number"],),
                ).fetchone()
                if busy:
                    raise Conflict("Another job owns this server")
                db.execute(
                    "UPDATE automations SET approved_by=? WHERE instance_id=?",
                    (g.username, job),
                )
                new = "queued"
            elif status in EDITABLE | {"queued"}:
                new = "stopped"
            elif status in {"running", "stopping"}:
                new = "stopping"
            else:
                raise Conflict("Automation is already finished")
            db.execute(
                "UPDATE automations SET status=?,message=? WHERE instance_id=?",
                (new, new, job),
            )
            record_event(db, job, new, new, g.username)
        return new

    def run_next(self):
        db = get_db()
        with db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute(
                """SELECT queued.* FROM automations AS queued
                   WHERE queued.status='queued' AND NOT EXISTS (
                       SELECT 1 FROM automations AS active
                       WHERE active.status IN ('running','stopping','recovery_required')
                         AND trim(active.serial_number)=trim(queued.serial_number) COLLATE NOCASE
                   )
                   ORDER BY queued.created_at,queued.rowid LIMIT 1"""
            ).fetchone()
            if job is None:
                return False
            if (
                not integration_write_allowed("ucs")
                or not job["approved_by"]
                or not job["plan_json"]
                or not job["plan_fingerprint"]
                or (job["plan_expires_at"] or 0) <= time.time()
            ):
                message = "A fresh approved plan and UCS write access are required"
                db.execute(
                    "UPDATE automations SET status='review_required',message=?,plan_fingerprint=NULL WHERE instance_id=?",
                    (message, job["instance_id"]),
                )
                record_event(db, job["instance_id"], "review_required", message)
                return True
            db.execute(
                "UPDATE automations SET status='running',attempt=attempt+1,maintenance_ack_by=NULL WHERE instance_id=?",
                (job["instance_id"],),
            )
            record_event(
                db, job["instance_id"], "validating", "Rechecking approved inventory"
            )
        try:
            asyncio.run(
                self.automation_types[job["automation_type"]](job["instance_id"]).run(
                    job["instance_id"]
                )
            )
        except Exception:
            current_app.logger.exception(
                "Automation worker failed for %s", job["instance_id"]
            )
            with db:
                db.execute(
                    "UPDATE automations SET status='recovery_required' WHERE instance_id=?",
                    (job["instance_id"],),
                )
                record_event(
                    db,
                    job["instance_id"],
                    "recovery_required",
                    "Worker failed unexpectedly",
                )
        return True


@click.command("automation-worker")
@click.option("--once", is_flag=True, help="Process at most one queued job.")
@with_appcontext
def worker(once):
    """Process approved jobs. Only one worker owns this SQLite database."""
    with FileLock(current_app.config["DATABASE"] + ".worker.lock", timeout=0):
        db = get_db()
        with db:
            for row in db.execute(
                "SELECT instance_id FROM automations WHERE status IN ('running','stopping')"
            ).fetchall():
                record_event(
                    db,
                    row["instance_id"],
                    "recovery_required",
                    "Previous worker interrupted; inspect hardware and profile",
                )
            db.execute("""UPDATE automations SET status='recovery_required',
                message='Verify hardware state and original template before resuming'
                WHERE status IN ('running','stopping')""")
        while True:
            heartbeat("ucs")
            processed = current_app.automationManager.run_next()
            if once:
                return
            if not processed:
                time.sleep(1)


@click.command("resolve-automation")
@click.argument("instance_id")
@click.option(
    "--note",
    required=True,
    help="Record the outcome of hardware and template verification.",
)
@with_appcontext
def resolve_job(instance_id, note):
    """Close a manually reconciled job without dispatching it again."""
    if not note.strip():
        raise click.UsageError("A reconciliation note is required")
    db = get_db()
    with db:
        changed = db.execute(
            """UPDATE automations SET status='stopped', message=?
            WHERE instance_id=? AND status='recovery_required'""",
            (note, instance_id),
        )
        if not changed.rowcount:
            raise click.ClickException("No interrupted job with that identifier")
        record_event(db, instance_id, "reconciled", note.strip(), getpass.getuser())
