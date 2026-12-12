"""Local operations snapshot for the signed-in user."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import current_app, g

from .db import get_db
from .roster_service import assignments
from .security import allowed


def on_duty():
    """Use the shift's start date, including after midnight on a night shift."""
    config = current_app.config
    now = datetime.now(ZoneInfo(config["ROSTER_TZ"]))
    start, end = config["ROSTER_SHIFT_START"], config["ROSTER_SHIFT_END"]
    clock = now.strftime("%H:%M")
    overnight = end < start
    day = now.date() - timedelta(days=overnight and clock < end)
    active = (clock >= start or clock < end) if overnight else start <= clock < end
    key = day.isoformat()
    rows = assignments(get_db(), key, key)
    return {
        "date": key,
        "name": rows[0]["member_name"] if rows else None,
        "active": active,
        "start": start,
        "end": end,
        "conflict": bool(rows and rows[0]["has_conflict"]),
    }


def pending_work(limit=-1):
    db = get_db()
    issues = db.execute(
        """SELECT id, server_name, priority, status, description, jira_task_id, COUNT(*) OVER () AS total
           FROM issues WHERE status IN ('open', 'in_progress')
           ORDER BY priority='high' DESC, priority='medium' DESC, created_at DESC, id DESC
           LIMIT ?""",
        (limit,),
    ).fetchall()
    jobs = []
    if allowed("automation.read"):
        jobs = db.execute(
            """SELECT a.server_name, a.serial_number, a.status, s.status AS sync_status, COUNT(*) OVER () AS total
               FROM automations a LEFT JOIN firmware_sync s USING (instance_id)
               WHERE a.user_id=? AND a.isTracked=1 AND (
                   a.status IN ('queued','running','stopping','review_required','recovery_required','failed')
                   OR s.status IN ('pending','syncing','failed','conflict'))
               ORDER BY CASE WHEN a.status IN ('review_required','recovery_required','failed')
                              OR s.status IN ('failed','conflict') THEN 0 ELSE 1 END,
                        a.created_at DESC, a.instance_id
               LIMIT ?""",
            (g.username, limit),
        ).fetchall()
    return issues, jobs


def home_summary():
    issues, jobs = pending_work(limit=3)
    return {"duty": on_duty(), "issues": issues, "jobs": jobs}
