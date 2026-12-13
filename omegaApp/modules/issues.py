import sqlite3
import time
from datetime import datetime

import click
from flask import Blueprint, current_app, g, jsonify, render_template, request
from flask.cli import with_appcontext
from werkzeug.exceptions import abort

from ..db import get_db
from ..home_summary import on_duty
from ..logger_manager import LoggerManager
from ..security import allowed, integration_write_allowed, require_integration_write
from ..worker_status import heartbeat
from .jira_integration import JiraIntegration
from .jira_jobs import enqueue, run_job
from .jira_rest import JiraFailure
from .jira_sync import synchronize
from .jira_workflow import workflow

logger = LoggerManager().get_logger()


# Register a custom timestamp converter
def adapt_datetime(ts):
    return ts.strftime("%Y-%m-%d %H:%M:%S")


def convert_datetime(val):
    try:
        if isinstance(val, bytes):
            val = val.decode()
        # Attempt to parse ISO format first
        try:
            return datetime.fromisoformat(val)
        except ValueError:
            # Fallback to existing logic if ISO parsing fails
            if " " not in val:
                val += " 00:00:00"
            return datetime.strptime(val, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        logger.warning("Invalid issue timestamp")
        return None


sqlite3.register_adapter(datetime, adapt_datetime)
sqlite3.register_converter("timestamp", convert_datetime)

bp = Blueprint("issues", __name__, url_prefix="/issues")


@bp.errorhandler(JiraFailure)
def jira_error(exc):
    body = {"success": False, "code": exc.code, "error": str(exc), "message": str(exc)}
    if exc.uncertain:
        body["state"] = "unknown"
    if exc.retry_after:
        body["retry_after"] = exc.retry_after
    return (
        jsonify(body),
        exc.status,
        {"Retry-After": str(exc.retry_after)} if exc.retry_after else {},
    )


def default_project():
    return str(
        current_app.config.get("JIRA_DEFAULT_PROJECT")
        or current_app.config.get("JIRA_PROJECT_ID")
        or ""
    )


@bp.route("/")
def index():
    return render_template(
        "issues/index.html",
        duty=on_duty(),
        can_edit=allowed("issues.edit"),
        can_create_jira=allowed("jira.create") and integration_write_allowed("jira"),
        can_sync=allowed("jira.sync"),
        priority_owner=current_app.config.get("JIRA_PRIORITY_OWNER", "jira"),
    )


@bp.route("/create", methods=["POST"])
def create_issue():
    data = request.get_json()
    required_fields = ["server_name", "location", "description"]

    if not isinstance(data, dict) or not all(
        isinstance(data.get(field), str) and data[field].strip()
        for field in required_fields
    ):
        return jsonify({"error": "Missing required fields"}), 400

    queue = data.get("queue_jira", False)
    if not isinstance(queue, bool):
        abort(400, "queue_jira must be boolean")
    if queue:
        if not allowed("jira.create"):
            abort(403, "Jira creation permission required")
        require_integration_write("jira")
        if not default_project():
            abort(400, "Jira project not configured")
    if data.get("priority", "medium") not in ("low", "medium", "high"):
        abort(400, "Invalid issue priority")
    optional = (
        "template",
        "serial_number",
        "ticket_number",
        "network",
        "hardware_type",
    )
    if any(data.get(k) is not None and not isinstance(data[k], str) for k in optional):
        abort(400, "Invalid issue fields")
    try:
        db = get_db()
        cursor = db.execute(
            """INSERT INTO issues 
               (server_name, location, template, serial_number, ticket_number, 
                network, description, priority, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                data.get("server_name"),
                data.get("location"),
                data.get("template"),
                data.get("serial_number"),
                data.get("ticket_number"),
                data.get("network"),
                data.get("description"),
                data.get("priority", "medium"),
                g.username,
            ),
        )
        if queue:
            enqueue(db, cursor.lastrowid, default_project(), data.get("hardware_type"))
        db.commit()
        return jsonify(
            {
                "success": True,
                "id": cursor.lastrowid,
                "jira_state": "pending" if queue else None,
            }
        ), 201
    except sqlite3.Error:
        abort(500)


@bp.route("/list", methods=["GET"])
def list_issues():
    status = request.args.get("status", "open")
    query = """SELECT i.*,c.state AS jira_state,c.error_code AS jira_error_code FROM issues i
               LEFT JOIN jira_creations c ON c.issue_id=i.id"""
    params = ()
    if status != "all":
        query += " WHERE status = ?"
        params = (status,)
    rows = get_db().execute(query + " ORDER BY created_at DESC, id DESC", params)
    return jsonify(
        [
            {
                key: value.isoformat(sep=" ") if isinstance(value, datetime) else value
                for key, value in dict(row).items()
            }
            for row in rows
        ]
    )


@bp.route("/<int:issue_id>/update", methods=["PUT"])
def update_issue(issue_id):
    data = request.get_json()
    allowed_fields = [
        "status",
        "priority",
        "resolution_notes",
        "ticket_number",
        "description",
        "server_name",
        "location",
        "template",
        "network",
        "serial_number",
    ]

    if not isinstance(data, dict) or (
        "status" in data and data["status"] not in ("open", "in_progress", "resolved")
    ):
        abort(400, "Invalid issue update")
    updates = {k: v for k, v in data.items() if k in allowed_fields}
    if (
        any(v is not None and not isinstance(v, str) for v in updates.values())
        or any(
            k in updates and (not updates[k] or not updates[k].strip())
            for k in ("server_name", "location", "description")
        )
        or (
            "priority" in updates
            and updates["priority"] not in ("low", "medium", "high")
        )
    ):
        abort(400, "Invalid issue fields")
    if not updates:
        return jsonify({"error": "No valid fields to update"}), 400

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        "SELECT jira_task_id,status,priority,updated_at FROM issues WHERE id=?",
        (issue_id,),
    ).fetchone()
    if not row:
        abort(404, "Issue not found")
    if (
        "expected_updated_at" in data
        and (str(row["updated_at"]) if row["updated_at"] is not None else None)
        != data["expected_updated_at"]
    ):
        abort(409, "Issue changed since it was opened")
    if row["jira_task_id"]:
        owned = ["status"]
        if current_app.config.get("JIRA_PRIORITY_OWNER", "jira") == "jira":
            owned.append("priority")
        for field in owned:
            if field in updates and updates[field] != row[field]:
                abort(
                    409,
                    "Manage linked status through Jira transitions and priority in its configured owner",
                )
            updates.pop(field, None)
    if not updates:
        db.commit()
        return jsonify(success=True)
    current_time = datetime.now().isoformat(sep=" ", timespec="microseconds")
    updates["updated_at"] = current_time
    if "status" in updates and updates["status"] != row["status"]:
        updates["resolved_at"] = (
            current_time if updates["status"] == "resolved" else None
        )
    assignments = ", ".join(f"{key}=?" for key in updates)
    with db:
        db.execute(
            f"UPDATE issues SET {assignments} WHERE id=?", (*updates.values(), issue_id)
        )
    return jsonify(success=True)


@bp.route("/<int:issue_id>", methods=["GET"])
def get_issue(issue_id):
    try:
        db = get_db()
        issue = db.execute(
            """SELECT i.*,c.state AS jira_state,c.error_code AS jira_error_code,c.retry_at AS jira_retry_at
            FROM issues i LEFT JOIN jira_creations c ON c.issue_id=i.id WHERE i.id=?""",
            (issue_id,),
        ).fetchone()
        if issue is None:
            return jsonify({"error": "Issue not found"}), 404
        return jsonify(
            {
                **dict(issue),
                "version": str(issue["updated_at"])
                if issue["updated_at"] is not None
                else None,
                "can_transition": allowed("jira.transition")
                and integration_write_allowed("jira"),
            }
        ), 200
    except sqlite3.Error:
        abort(500)


@bp.route("/<int:issue_id>/create-jira", methods=["POST"])
def create_jira_ticket(issue_id):
    db = get_db()
    issue = db.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
    if not issue:
        abort(404)
    if issue["jira_task_id"]:
        return jsonify(
            success=True,
            state="linked",
            jira_key=issue["jira_task_id"],
            jira_url=issue["jira_url"],
        )
    require_integration_write("jira")
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or (
        data.get("hardware_type") is not None
        and not isinstance(data["hardware_type"], str)
    ):
        abort(400, "Invalid creation payload")
    project = data.get("project_key") or default_project()
    if not isinstance(project, str) or not project.strip():
        abort(400, "Jira project not configured")
    if (
        current_app.config.get("JIRA_DEPLOYMENT") in ("cloud", "data_center")
        and project != default_project()
    ):
        abort(400, "Jira adapter is configured for a different project")
    with db:
        enqueue(db, issue_id, project, data.get("hardware_type"))
    return jsonify(run_job(issue_id, JiraIntegration()))


@bp.cli.command("jira-check")
@click.option(
    "--hardware-type",
    help="Validate the configured Epic mapping for this hardware type.",
)
@with_appcontext
def jira_check(hardware_type):
    """Read tenant metadata and check whether the configured creation fields are available."""
    jira = JiraIntegration()
    if not jira.rest:
        raise click.ClickException(
            "An explicit configured Cloud or Data Center adapter is required"
        )
    try:
        path, payload = jira.rest.creation_payload(
            "Example", "Example", "omega-preflight", hardware_type
        )
    except JiraFailure as exc:
        raise click.ClickException(f"{exc.code}: {exc}") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise click.ClickException(
            "Invalid Jira metadata or field configuration"
        ) from exc
    keys = sorted(payload.get("fields", payload.get("requestFieldValues", {})))
    click.echo(f"{path}: {', '.join(keys)}")


@bp.cli.command("jira-worker")
@click.option("--limit", type=click.IntRange(1, 1000), default=20)
@click.option("--watch", is_flag=True, help="Poll until interrupted.")
@click.option(
    "--interval",
    type=click.IntRange(1, 3600),
    default=15,
    show_default=True,
    help="Seconds between polls in watch mode.",
)
@with_appcontext
def jira_worker(limit, watch, interval):
    """Dispatch pending and eligible rate-limited creations. Unknown outcomes await reconciliation."""
    if not integration_write_allowed("jira"):
        raise click.ClickException("Jira external writes disabled")
    while True:
        heartbeat("jira")
        pending = (
            get_db()
            .execute(
                """SELECT issue_id FROM jira_creations WHERE state='pending'
            OR (state='rejected' AND error_code='jira_rate_limited' AND retry_at<=?)
            ORDER BY issue_id LIMIT ?""",
                (int(time.time()), limit),
            )
            .fetchall()
        )
        failures = 0
        if pending:
            jira = JiraIntegration()
            for row in pending:
                try:
                    run_job(row["issue_id"], jira)
                except JiraFailure as exc:
                    failures += 1
                    click.echo(f"Issue {row['issue_id']}: {exc.code}", err=True)
        if not watch:
            if failures:
                raise click.ClickException(
                    f"{failures} Jira creations did not complete"
                )
            click.echo(f"Processed {len(pending)} queued creations")
            return
        time.sleep(interval)


@bp.get("/<int:issue_id>/jira-transitions")
def get_transitions(issue_id):
    result, status = workflow(JiraIntegration(), issue_id)
    return jsonify(result), status


@bp.post("/<int:issue_id>/jira-transitions")
def transition_issue(issue_id):
    require_integration_write("jira")
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Invalid transition")
    result, status = workflow(JiraIntegration(), issue_id, data)
    return jsonify(result), status


@bp.post("/sync-jira")
def sync_jira_issues():
    project = default_project()
    if not project:
        abort(400, "Jira project not configured")
    synced = synchronize(JiraIntegration(), project)
    if current_app.config["WORK_SYNC_ENABLED"] and allowed("work.manage"):
        from ..work.store import request_sync

        with get_db() as db:
            request_sync(db, g.username)
    return jsonify(success=True, synced_issues=synced)


@bp.get("/user/info")
def get_user_info():
    """The authenticated local actor owns reports; Jira metadata belongs to the integration."""
    jira = JiraIntegration()
    projects = jira.get_user_projects() if jira.jira else {}
    groups = jira.get_user_groups() if jira.jira else {}
    return jsonify(
        success=True,
        user={"displayName": g.username},
        projects=projects.get("projects", []),
        groups=groups.get("groups", []),
        metadata_available=bool(projects.get("success") and groups.get("success")),
    )


@bp.get("/user/permissions")
def get_user_permissions():
    permissions = JiraIntegration().get_user_permissions(
        request.args.get("project_key")
    )
    if not permissions["success"]:
        raise JiraFailure("jira_permissions", "Jira permissions unavailable")
    return jsonify(permissions)
