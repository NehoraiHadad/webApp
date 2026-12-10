from uuid import uuid4
from werkzeug.exceptions import abort
from flask import Blueprint, request, jsonify, g, render_template, current_app
from ..db import get_db
from datetime import datetime
import sqlite3
from .jira_integration import JiraIntegration
from ..logger_manager import LoggerManager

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


@bp.route("/")
def index():
    return render_template("issues/index.html")


@bp.route("/create", methods=["POST"])
def create_issue():
    data = request.get_json()
    required_fields = ["server_name", "location", "description"]

    if not isinstance(data, dict) or not all(
        isinstance(data.get(field), str) and data[field].strip()
        for field in required_fields
    ):
        return jsonify({"error": "Missing required fields"}), 400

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
        db.commit()
        return jsonify({"success": True, "id": cursor.lastrowid}), 201
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/list", methods=["GET"])
def list_issues():
    status = request.args.get("status", "open")
    query = "SELECT * FROM issues"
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
    if not updates:
        return jsonify({"error": "No valid fields to update"}), 400

    # Add timestamps
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    updates["updated_at"] = current_time

    # If status is changing to resolved, add resolved_at timestamp
    if data.get("status") == "resolved":
        # First check if it was already resolved
        db = get_db()
        current_status = db.execute(
            "SELECT status FROM issues WHERE id = ?", (issue_id,)
        ).fetchone()

        if current_status and current_status["status"] != "resolved":
            updates["resolved_at"] = current_time
    # If status is changing from resolved to something else, clear resolved_at
    elif data.get("status") and data.get("status") != "resolved":
        updates["resolved_at"] = None

    try:
        db = get_db()
        set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
        query = f"UPDATE issues SET {set_clause} WHERE id = ?"
        cursor = db.execute(query, (*updates.values(), issue_id))
        if not cursor.rowcount:
            return jsonify(error="Issue not found"), 404
        db.commit()
        return jsonify({"success": True}), 200
    except Exception as e:
        logger.error(f"Failed to update issue: {str(e)}")
        return jsonify({"error": str(e)}), 500


@bp.route("/<int:issue_id>", methods=["GET"])
def get_issue(issue_id):
    try:
        db = get_db()
        issue = db.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
        if issue is None:
            return jsonify({"error": "Issue not found"}), 404
        return jsonify(dict(issue)), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/<int:issue_id>/create-jira", methods=["POST"])
def create_jira_ticket(issue_id):
    """Create a JIRA ticket for an existing issue"""
    db = get_db()
    issue = db.execute("SELECT * FROM issues WHERE id=?", (issue_id,)).fetchone()
    if not issue:
        abort(404)
    if issue["jira_task_id"]:
        return jsonify(
            success=True, jira_key=issue["jira_task_id"], jira_url=issue["jira_url"]
        )
    data = request.get_json(silent=True) or {}
    project = data.get("project_key") or current_app.config.get("JIRA_DEFAULT_PROJECT")
    if not project:
        abort(400, "JIRA project not configured")
    jira = JiraIntegration()
    if not jira.jira:
        abort(503, "Jira unavailable")
    token = "omega-" + uuid4().hex
    with db:
        claim = db.execute(
            """INSERT OR IGNORE INTO jira_creations(issue_id,project,token)
                              VALUES (?,?,?)""",
            (issue_id, project, token),
        )
    if claim.rowcount:
        result = jira.create_issue(
            f"Server Issue: {issue['server_name']} - {issue['location']}",
            issue["description"],
            project,
            hardware_type=data.get("hardware_type"),
            label=token,
        )
        if not result["success"]:
            abort(502, "Jira creation outcome unknown; retry to reconcile")
        key, url = result["issue_key"], result["url"]
    else:
        token = db.execute(
            "SELECT token FROM jira_creations WHERE issue_id=?", (issue_id,)
        ).fetchone()[0]
        matches = jira.jira.search_issues(f'labels = "{token}"', maxResults=2)
        if len(matches) != 1:
            abort(409, "Previous creation requires reconciliation in Jira")
        key, url = matches[0].key, matches[0].permalink()
    with db:
        db.execute(
            "UPDATE issues SET jira_task_id=?, jira_url=? WHERE id=?",
            (key, url, issue_id),
        )
    return jsonify(success=True, jira_key=key, jira_url=url)


@bp.post("/sync-jira")
def sync_jira_issues():
    project = current_app.config.get("JIRA_DEFAULT_PROJECT")
    if not project:
        abort(400, "Jira project not configured")
    result = JiraIntegration().search_team_issues(
        project, "AND type = Incident ORDER BY key"
    )
    if not result["success"]:
        abort(502, "Jira synchronization failed")
    db = get_db()
    synced = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        for entry in result["issues"]:
            key = entry["key"]
            status = {"done": "resolved", "indeterminate": "in_progress"}.get(
                entry["category"], "open"
            )
            priority = (entry["priority"] or "medium").lower()
            existing = db.execute(
                "SELECT id FROM issues WHERE jira_task_id=?", (key,)
            ).fetchone()
            if existing:
                db.execute(
                    """UPDATE issues SET status=?, priority=?, updated_at=CURRENT_TIMESTAMP
                    WHERE id=?""",
                    (status, priority, existing["id"]),
                )
                local_id = existing["id"]
            else:
                local_id = db.execute(
                    """INSERT INTO issues(server_name,location,description,priority,
                    status,jira_task_id,jira_url,created_by) VALUES (?,'JIRA',?,?,?,?,?,'JIRA_SYNC')""",
                    (key, entry["summary"], priority, status, key, entry["url"]),
                ).lastrowid
            synced.append({"id": local_id, "jira_key": key})
    return jsonify(success=True, synced_issues=synced)


@bp.route("/user/info", methods=["GET"])
def get_user_info():
    """Get current user information including projects and groups"""
    try:
        jira = JiraIntegration()
        if not jira.jira:
            return jsonify(
                success=True, user={"displayName": g.username}, projects=[], groups=[]
            )

        # Get user basic info
        user_info = jira.get_current_user()
        if not user_info["success"]:
            return jsonify({"error": user_info["error"]}), 500

        # Get user's projects
        projects = jira.get_user_projects()
        if not projects["success"]:
            return jsonify({"error": projects["error"]}), 500

        # Get user's groups
        groups = jira.get_user_groups()
        if not groups["success"]:
            return jsonify({"error": groups["error"]}), 500

        return jsonify(
            {
                "success": True,
                "user": user_info["user"],
                "projects": projects["projects"],
                "groups": groups["groups"],
            }
        )

    except Exception as e:
        logger.error(f"Failed to get user info: {str(e)}")
        return jsonify({"error": str(e)}), 500


@bp.route("/user/permissions", methods=["GET"])
def get_user_permissions():
    """Get permissions for the current user"""
    try:
        project_key = request.args.get("project_key")
        jira = JiraIntegration()

        permissions = jira.get_user_permissions(project_key)
        if not permissions["success"]:
            return jsonify({"error": permissions["error"]}), 500

        return jsonify(permissions)

    except Exception as e:
        logger.error(f"Failed to get user permissions: {str(e)}")
        return jsonify({"error": str(e)}), 500
