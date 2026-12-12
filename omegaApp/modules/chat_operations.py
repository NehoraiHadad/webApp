"""Minimal local answers to operational questions, formatted outside the model."""

from ..asset_registry import refresh_inventory, valid_serial
from ..db import get_db
from ..home_summary import on_duty, pending_work


def shift_context():
    duty = on_duty()
    issues, jobs = pending_work(limit=1)
    open_count = issues[0]["total"] if issues else 0
    my_count = jobs[0]["total"] if jobs else 0
    shift = "משמרת פעילה" if duty["active"] else "מחוץ לשעות המשמרת"
    member = duty["name"] or "אין שיבוץ"
    if duty["conflict"]:
        member += " (קיים אילוץ)"
    return {
        "status": "success",
        "data": {**duty, "open_issues": open_count, "my_pending_jobs": my_count},
        "response": (
            f"{shift} · {duty['date']} · {duty['start']}–{duty['end']}\n"
            f"תורנות · {member}\nתקלות פתוחות · {open_count}\n"
            f"שדרוגים שלי במעקב פעיל · {my_count}"
        ),
    }


def asset_state(serial):
    if not valid_serial(serial):
        return {"status": "invalid", "response": "יש להזין מספר סידורי תקין"}
    refresh_inventory()
    row = (
        get_db()
        .execute(
            """SELECT a.serial,a.hostname,a.model,a.status,l.state
           FROM assets a LEFT JOIN asset_lifecycle l USING(asset_id)
           WHERE a.serial=? ORDER BY l.revision DESC LIMIT 1""",
            (serial.strip(),),
        )
        .fetchone()
    )
    if not row:
        return {"status": "not_found", "response": "השרת לא נמצא במרשם הנכסים"}
    states = {
        "onboarding": "בקליטה",
        "active": "בשירות",
        "maintenance": "בתחזוקה",
        "retired": "יצא משירות",
    }
    inventory = {"active": "פעיל", "missing": "חסר במלאי", "conflict": "זיהוי סותר"}
    identity = " · ".join(
        value for value in (row["serial"], row["hostname"], row["model"]) if value
    )
    return {
        "status": "success",
        "data": dict(row),
        "response": (
            f"{identity}\nמצב במלאי · {inventory[row['status']]}\n"
            f"מחזור חיים · {states.get(row['state'], 'טרם הוגדר')}"
        ),
    }


def open_issues(serial=None):
    if serial is not None and not valid_serial(serial):
        return {"status": "invalid", "response": "יש להזין מספר סידורי תקין"}
    key = serial.strip() if serial else None
    rows = (
        get_db()
        .execute(
            """SELECT id, server_name, priority, status, jira_task_id AS jira_key,
                  count(*) OVER () AS total
           FROM issues WHERE status IN ('open','in_progress')
             AND (? IS NULL OR trim(serial_number)=? COLLATE NOCASE)
           ORDER BY priority='high' DESC, priority='medium' DESC, created_at DESC, id DESC
           LIMIT 10""",
            (key, key),
        )
        .fetchall()
    )
    if not rows:
        return {
            "status": "success",
            "data": [],
            "response": "אין תקלות פתוחות בחיפוש זה",
        }
    total = rows[0]["total"]
    lines = [f"תקלות פתוחות · {total}"]
    if total > len(rows):
        lines.append("מוצגות עשר התקלות הראשונות לפי עדיפות")
    priorities = {"high": "גבוהה", "medium": "בינונית", "low": "נמוכה"}
    for row in rows:
        label = row["jira_key"] or f"#{row['id']}"
        state = "בטיפול" if row["status"] == "in_progress" else "פתוחה"
        priority = priorities.get(row["priority"], "לא נקבעה")
        lines.append(f"{label} · {row['server_name']} · {state} · עדיפות {priority}")
    return {
        "status": "success",
        "data": [dict(row) for row in rows],
        "response": "\n".join(lines),
    }
