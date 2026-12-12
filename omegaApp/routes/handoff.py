"""Shift notes and a live, user-scoped work queue for the handoff report."""

import csv
from datetime import date, datetime, timedelta
from io import StringIO
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    g,
    jsonify,
    render_template,
    request,
)

from ..db import get_db
from ..home_summary import on_duty, pending_work
from ..roster_service import assignments, parse_date

handoff = Blueprint("handoff", __name__, url_prefix="/handoff")

ISSUE_STATUS = {"open": "פתוחה", "in_progress": "בטיפול"}
PRIORITY = {"high": "גבוהה", "medium": "בינונית", "low": "נמוכה"}
JOB_STATUS = {
    "queued": "בתור",
    "running": "בביצוע",
    "stopping": "בעצירה",
    "review_required": "נדרשת בדיקה",
    "recovery_required": "נדרש בירור מול השרת",
    "failed": "שדרוג נכשל",
}
SYNC_STATUS = {
    "pending": "DCIM · ממתין לסנכרון",
    "syncing": "DCIM · בסנכרון",
    "failed": "DCIM · כשל בסנכרון",
    "conflict": "DCIM · סתירה ברשומה",
}


def migrate(db, _schema):
    db.execute("""
        CREATE TABLE IF NOT EXISTS shift_notes (
            id INTEGER PRIMARY KEY,
            shift_date TEXT NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at INTEGER NOT NULL DEFAULT (unixepoch()),
            request_key TEXT NOT NULL,
            UNIQUE(author, request_key)
        )
    """)
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_shift_notes ON shift_notes(shift_date, id)"
    )


def shift_date(value):
    day = parse_date(value)
    if day == date.max:
        abort(400, "תאריך מחוץ לטווח")
    return day


@handoff.post("/notes")
def save_note():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "נדרש תוכן תקין")
    key = data.get("request_key")
    try:
        key = str(UUID(str(key)))
    except ValueError:
        abort(400, "מזהה בקשה לא תקין")
    day = shift_date(data.get("date")).isoformat()
    text = data.get("body")
    if (
        not isinstance(text, str)
        or not 1 <= len(text.strip()) <= 2000
        or "\x00" in text
    ):
        abort(400, "ההערה צריכה להכיל בין תו אחד ל־2,000 תווים")
    text = text.strip()
    with get_db() as db:
        result = db.execute(
            """INSERT INTO shift_notes(shift_date,author,body,request_key) VALUES(?,?,?,?)
               ON CONFLICT(author, request_key) DO NOTHING""",
            (day, g.username, text, key),
        )
        note = db.execute(
            "SELECT id,shift_date,body FROM shift_notes WHERE author=? AND request_key=?",
            (g.username, key),
        ).fetchone()
        if note["shift_date"] != day or note["body"] != text:
            abort(409, "המזהה שייך להערה אחרת. יש לרענן את הדף")
    return jsonify(id=note["id"]), 201 if result.rowcount else 200


def report():
    db = get_db()
    zone = ZoneInfo(current_app.config["ROSTER_TZ"])
    now = datetime.now(zone)
    day = shift_date(
        request.args["date"] if "date" in request.args else on_duty()["date"]
    )
    tomorrow = day + timedelta(days=1)
    shifts = {
        row["date"]: row
        for row in assignments(db, day.isoformat(), tomorrow.isoformat())
    }
    notes = [
        {
            "body": row["body"],
            "author": row["author"],
            "created": datetime.fromtimestamp(row["created_at"], zone).strftime(
                "%d/%m/%Y %H:%M"
            ),
        }
        for row in db.execute(
            "SELECT body,author,created_at FROM shift_notes WHERE shift_date=? ORDER BY id DESC",
            (day.isoformat(),),
        )
    ]
    issues, jobs = pending_work()
    return {
        "day": day.isoformat(),
        "generated": now.strftime("%d/%m/%Y %H:%M"),
        "timezone": zone.key,
        "shifts": [(d.isoformat(), shifts.get(d.isoformat())) for d in (day, tomorrow)],
        "notes": notes,
        "issues": issues,
        "jobs": jobs,
        "urgent": sum(issue["priority"] == "high" for issue in issues),
        "issue_status": ISSUE_STATUS,
        "priority": PRIORITY,
        "job_status": JOB_STATUS,
        "sync_status": SYNC_STATUS,
    }


@handoff.get("/")
def index():
    return render_template("handoff.html", request_key=str(uuid4()), **report())


def csv_rows(data):
    yield ["סוג", "תאריך משמרת", "זמן הפקת הדוח", "שם או מזהה", "מצב", "פירוט"]
    day = data["day"]
    generated = f"{data['generated']} {data['timezone']}"
    for shift_day, member in data["shifts"]:
        yield [
            "שיבוץ",
            shift_day,
            generated,
            member["member_name"] if member else "",
            "אין שיבוץ"
            if not member
            else ("התנגשות" if member["has_conflict"] else "משובץ"),
            member["notes"] if member else "",
        ]
    for note in data["notes"]:
        yield ["הערה", day, generated, note["author"], note["created"], note["body"]]
    for issue in data["issues"]:
        yield [
            "תקלה",
            day,
            generated,
            f"#{issue['id']} · {issue['server_name']}",
            ISSUE_STATUS[issue["status"]],
            issue["description"],
        ]
    for job in data["jobs"]:
        yield [
            "שדרוג שלי",
            day,
            generated,
            job["server_name"],
            SYNC_STATUS.get(job["sync_status"]) or JOB_STATUS.get(job["status"]),
            job["serial_number"],
        ]


def safe_cell(value):
    text = str(value or "")
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(
        ("\t", "\r", "\n")
    ):
        return "'" + text
    return text


@handoff.get("/export.csv")
def export_report():
    data = report()
    output = StringIO(newline="")
    writer = csv.writer(output)
    for row in csv_rows(data):
        writer.writerow([safe_cell(value) for value in row])
    return Response(
        output.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="handoff-{data["day"]}.csv"'
        },
    )
