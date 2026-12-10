"""Durable queue for explicitly approved automation jobs."""

import asyncio
import time
import uuid

import click
from filelock import FileLock
from flask import current_app, g
from flask.cli import with_appcontext
from werkzeug.exceptions import Conflict, NotFound

from .db import get_db


class AutomationManager:
    def __init__(self, app):
        self.automation_types = {}
        app.cli.add_command(worker)
        app.cli.add_command(resolve_job)

    def register_automation(self, name, implementation):
        self.automation_types[name] = implementation

    def prepare_automation(self, automation_type, params):
        if automation_type not in self.automation_types:
            raise ValueError("Unknown automation type")
        if not isinstance(params, dict):
            raise ValueError("Missing automation parameters")
        version = params.get("firmware_version") or params.get("data")
        fields = [params.get("server_name"), params.get("serial_number"), version]
        if not all(isinstance(v, str) and v.strip() for v in fields):
            raise ValueError(
                "Server name, serial number and firmware version are required"
            )
        direct = params.get("force_direct_upgrade", False)
        if not isinstance(direct, bool):
            raise ValueError("force_direct_upgrade must be boolean")
        job = str(uuid.uuid4())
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

    def change_state(self, job, operation, kind=None):
        db = get_db()
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM automations WHERE instance_id=? AND user_id=?",
                (job, g.username),
            ).fetchone()
            if row is None:
                raise NotFound("Automation not found")
            status = row["status"]
            if operation == "start":
                if row["automation_type"] != kind or status not in {"draft", "pending"}:
                    raise Conflict("Automation cannot be started in its current state")
                busy = db.execute(
                    """SELECT 1 FROM automations WHERE serial_number=?
                          AND status IN ('queued','running','stopping','recovery_required')""",
                    (row["serial_number"],),
                ).fetchone()
                if busy:
                    raise Conflict("Another job owns this server")
                new = "queued"
            elif status in {"draft", "pending", "queued"}:
                new = "stopped"
            elif status in {"running", "stopping"}:
                new = "stopping"
            else:
                raise Conflict("Automation is already finished")
            db.execute(
                "UPDATE automations SET status=?,message=? WHERE instance_id=?",
                (new, new, job),
            )
        return new

    def run_next(self):
        db = get_db()
        with db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute(
                "SELECT * FROM automations WHERE status='queued' ORDER BY created_at,rowid LIMIT 1"
            ).fetchone()
            if job is None:
                return False
            db.execute(
                "UPDATE automations SET status='running' WHERE instance_id=?",
                (job["instance_id"],),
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
        return True


@click.command("automation-worker")
@click.option("--once", is_flag=True, help="Process at most one queued job.")
@with_appcontext
def worker(once):
    """Process approved jobs. Only one worker owns this SQLite database."""
    with FileLock(current_app.config["DATABASE"] + ".worker.lock", timeout=0):
        db = get_db()
        with db:
            db.execute("""UPDATE automations SET status='recovery_required',
                message='Verify hardware state and original template before resuming'
                WHERE status IN ('running','stopping')""")
        while True:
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
