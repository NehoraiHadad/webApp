import sqlite3

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    render_template,
    request,
    url_for,
)

from .asset_registry import refresh_inventory, search
from .db import get_db
from .home_summary import home_summary

bp = Blueprint("omega", __name__)


@bp.route("/")
def index():
    try:
        summary = home_summary()
    except sqlite3.Error:
        # Keep navigation available when the local database needs maintenance.
        current_app.logger.exception("Could not load the operations summary")
        summary = None
    return render_template("index.html", summary=summary)


@bp.get("/lookup")
def lookup():
    """Search the local registry and tickets without remote service calls."""
    query = request.args.get("q", "").strip()
    if not 2 <= len(query) <= 128:
        abort(400, "יש להזין בין 2 ל־128 תווים")
    db = get_db()
    refresh_inventory()
    assets = [
        {
            "name": asset.get("hostname") or asset["serial"],
            "serial": asset["serial"],
            "url": url_for("asset_detail.detail", key=asset["asset_id"]),
        }
        for asset in search(db, query, limit=6)
    ]
    issues = db.execute(
        """SELECT id, server_name, jira_task_id, status
           FROM issues
           WHERE instr(lower(server_name),lower(?1)) OR instr(lower(serial_number),lower(?1))
              OR instr(lower(jira_task_id),lower(?1)) OR instr(lower(description),lower(?1))
              OR '#' || id = ?1
           ORDER BY status='resolved', id DESC LIMIT 6""",
        (query,),
    )
    return jsonify(
        assets=assets,
        issues=[
            {
                "name": row["server_name"],
                "key": row["jira_task_id"] or f"#{row['id']}",
                "status": row["status"],
                "url": url_for("issues.index", issue=row["id"]),
            }
            for row in issues
        ],
    )
