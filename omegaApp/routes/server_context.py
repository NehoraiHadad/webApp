"""Read local issue and firmware history for a single physical serial number."""

import re

from flask import Blueprint, abort, g, jsonify, request

from ..db import get_db
from ..modules.firmware import provider_for
from ..security import allowed

server_context = Blueprint("server_context", __name__)
PLACEHOLDERS = {
    "unknown",
    "na",
    "n/a",
    "none",
    "null",
    "undefined",
    "not available",
    "not specified",
    "system serial number",
    "to be filled by o.e.m.",
}


def serial_from_request():
    values = request.args.getlist("serial")
    serial = values[0].strip() if len(values) == 1 else ""
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/ -]{0,159}", serial)
        or serial.lower() in PLACEHOLDERS
        or not serial.strip("0")
    ):
        abort(400, "נדרש מספר סידורי תקין של שרת אחד")
    return serial


def recent_upgrades(db, serial):
    rows = db.execute(
        """SELECT a.instance_id, a.automation_type, a.server_name, a.status,
                  a.data AS package, a.created_at, f.status AS dcim_status
           FROM automations a LEFT JOIN firmware_sync f USING(instance_id)
           WHERE a.user_id=? AND trim(a.serial_number)=? COLLATE NOCASE
             AND a.automation_type IN ('server_upgrade', 'dell_upgrade')
           ORDER BY a.created_at DESC, a.rowid DESC LIMIT 5""",
        (g.username, serial),
    )
    upgrades = []
    for row in rows:
        item = dict(row)
        item["provider"] = provider_for(item.pop("automation_type"))
        upgrades.append(item)
    return upgrades


@server_context.get("/api/server-context")
def context():
    if not allowed("app.read") or not allowed("automation.read"):
        abort(403)
    serial = serial_from_request()
    db = get_db()
    rows = db.execute(
        """SELECT id, server_name, status, priority, substr(description,1,180) AS description,
                  jira_task_id AS jira_key, CAST(created_at AS TEXT) AS created_at,
                  COUNT(*) OVER () AS total
           FROM issues WHERE trim(serial_number)=? COLLATE NOCASE
             AND status IN ('open','in_progress')
           ORDER BY created_at DESC, id DESC LIMIT 5""",
        (serial,),
    )
    issues = [dict(row) for row in rows]
    count = issues[0]["total"] if issues else 0
    for issue in issues:
        del issue["total"]
    return jsonify(
        serial=serial,
        open_issue_count=count,
        issues=issues,
        upgrades=recent_upgrades(db, serial),
    )
