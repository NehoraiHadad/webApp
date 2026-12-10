import re
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    jsonify,
    render_template,
    request,
)

from . import roster_service as roster
from .db import get_db

bp = Blueprint("duty_roster", __name__, url_prefix="/duty-roster")


def request_fields():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Expected a JSON object")
    return data


def member_fields():
    data = request_fields()
    for field in ("name", "employee_number"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            abort(400, "Name and employee number are required")
        data[field] = data[field].strip()
    color = data.get("color", "#3498db")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        abort(400, "Expected a six-digit hex color")
    data["color"] = color
    return data


def roster_today():
    return datetime.now(
        ZoneInfo(current_app.config.get("ROSTER_TZ", "Asia/Jerusalem"))
    ).date()


@bp.route("/")
def index():
    """Show the duty roster interface"""
    return render_template("duty_roster/index.html")


@bp.get("/api/members")
def get_members():
    members = get_db().execute(
        "SELECT * FROM team_members WHERE status='active' ORDER BY name"
    )
    return jsonify([dict(row) for row in members])


@bp.post("/api/members", endpoint="add_member")
@bp.put("/api/members/<int:id>", endpoint="update_member")
def save_member(id=None):
    data = member_fields()
    values = (data["name"], data["employee_number"], data["color"])
    db = get_db()
    creating = id is None
    try:
        with db:
            if creating:
                id = db.execute(
                    "INSERT INTO team_members(name, employee_number, color) VALUES (?, ?, ?)",
                    values,
                ).lastrowid
            else:
                changed = db.execute(
                    """UPDATE team_members SET name=?, employee_number=?, color=?, updated_at=CURRENT_TIMESTAMP
                       WHERE id=?""",
                    (*values, id),
                ).rowcount
                if not changed:
                    abort(404, "חבר הצוות לא נמצא")
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            abort(400, "מספר העובד כבר קיים")
        raise
    return jsonify(
        id=id, name=values[0], employee_number=values[1], color=values[2]
    ), 201 if creating else 200


@bp.delete("/api/members/<int:id>")
def delete_member(id):
    db = get_db()
    with db:
        changed = db.execute(
            "UPDATE team_members SET status='inactive' WHERE id=?", (id,)
        ).rowcount
        if not changed:
            abort(404, "חבר הצוות לא נמצא")
        db.execute("DELETE FROM member_constraints WHERE member_id=?", (id,))
        db.execute(
            "DELETE FROM duty_assignments WHERE member_id=? AND date>?",
            (id, roster_today().isoformat()),
        )
    return jsonify(message="חבר הצוות הושבת והשיבוצים העתידיים שלו נמחקו")


@bp.get("/api/constraints")
def get_constraints():
    sql = """SELECT c.*, m.name AS member_name FROM member_constraints c
             JOIN team_members m ON m.id=c.member_id WHERE m.status='active'"""
    params = ()
    if "member_id" in request.args:
        sql += " AND c.member_id=?"
        params = (roster.bounded_int(request.args["member_id"], 2**31 - 1),)
    return jsonify([dict(row) for row in get_db().execute(sql, params)])


@bp.route("/api/constraints", methods=["POST"])
def add_constraint():
    """Add a new constraint for a team member"""
    data = request_fields()
    required_fields = ["member_id", "constraint_type", "is_available"]
    if not all(field in data for field in required_fields):
        abort(400, "חסרים שדות חובה")

    kind = data["constraint_type"]
    if (
        kind not in ("fixed", "date")
        or type(data["is_available"]) not in (bool, int)
        or data["is_available"] not in (0, 1)
    ):
        abort(400, "Invalid constraint")
    member_id = roster.bounded_int(data["member_id"], 2**31 - 1)
    weekday, specific_date = None, None
    if kind == "date":
        specific_date = roster.parse_date(data.get("specific_date")).isoformat()
    else:
        weekday = data.get("day_of_week")
        if type(weekday) is not int or weekday not in range(7):
            abort(400, "Invalid weekday")

    if data.get("reason") is not None and not isinstance(data["reason"], str):
        abort(400, "Expected a text reason")

    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")

        # Check if member exists and is active
        member = db.execute(
            'SELECT id FROM team_members WHERE id = ? AND status = "active"',
            (member_id,),
        ).fetchone()

        if not member:
            abort(400, "חבר הצוות אינו פעיל או אינו קיים")

        cursor = db.execute(
            """INSERT INTO member_constraints
               (member_id, constraint_type, day_of_week, specific_date, is_available, reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                member_id,
                kind,
                weekday,
                specific_date,
                data["is_available"],
                data.get("reason"),
            ),
        )
        conflicts = roster.constraint_conflicts(db, cursor.lastrowid)
    return jsonify(id=cursor.lastrowid, conflicts=conflicts), 201


@bp.delete("/api/constraints/<int:id>")
def delete_constraint(id):
    db = get_db()
    with db:
        removed = db.execute(
            "DELETE FROM member_constraints WHERE id=?", (id,)
        ).rowcount
        if not removed:
            abort(404, "האילוץ לא נמצא")
    return jsonify(message="האילוץ נמחק")


@bp.get("/api/assignments")
@bp.get("/api/roster")
def list_assignments():
    days = roster.bounded_int(
        request.args.get("days", 7 if request.path.endswith("/roster") else 31), 3660
    )
    return jsonify(
        roster.assignments(
            get_db(), *roster.date_range(request.args, days, today=roster_today())
        )
    )


@bp.post("/api/assignments")
@bp.post("/api/roster")
def assign():
    data = request_fields()
    day = roster.parse_date(data.get("date")).isoformat()
    member = roster.bounded_int(data.get("member_id"), 2**31 - 1)
    if not isinstance(data.get("notes", ""), str):
        abort(400, "Expected text notes")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        available, _ = roster.candidates(db, day)
        if member not in available:
            abort(409, "התורן אינו זמין בתאריך שנבחר")
        exists = db.execute(
            "SELECT id FROM duty_assignments WHERE date=?", (day,)
        ).fetchone()
        db.execute(
            """INSERT INTO duty_assignments(member_id,date,notes) VALUES (?,?,?)
            ON CONFLICT(date) DO UPDATE SET member_id=excluded.member_id, notes=excluded.notes,
            updated_at=CURRENT_TIMESTAMP""",
            (member, day, data.get("notes", "")),
        )
    return jsonify(message="השיבוץ נשמר"), 200 if exists else 201


@bp.delete("/api/assignments/<day>")
def delete_assignment(day):
    db = get_db()
    with db:
        db.execute(
            "DELETE FROM duty_assignments WHERE date=?",
            (roster.parse_date(day).isoformat(),),
        )
    return jsonify(message="השיבוץ נמחק")


@bp.post("/api/assignments/delete-range")
def delete_assignments_range():
    period = roster.month_range(request_fields())
    db = get_db()
    with db:
        db.execute("DELETE FROM duty_assignments WHERE date BETWEEN ? AND ?", period)
    return jsonify(message="השיבוצים נמחקו")


@bp.post("/api/roster/auto-schedule")
def auto_schedule():
    period = roster.month_range(request_fields())
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        result = roster.schedule(db, *period)
    return jsonify(message="השיבוץ הסתיים", assignments=result)


@bp.post("/api/constraints/cleanup")
def cleanup_inactive_constraints():
    db = get_db()
    with db:
        removed = db.execute("""DELETE FROM member_constraints WHERE member_id IN
            (SELECT id FROM team_members WHERE status='inactive')""").rowcount
    return jsonify(
        constraints_deleted=removed, assignments_deleted=0, workload_records_deleted=0
    )


@bp.get("/api/export/outlook")
@bp.get("/api/export/outlook/month")
def export_outlook():
    period = (
        roster.month_range(request.args)
        if request.path.endswith("/month")
        else roster.date_range(request.args, today=roster_today())
    )
    db = get_db()
    calendar_id = (
        current_app.config.get("ROSTER_CALENDAR_ID")
        or db.execute(
            "SELECT value FROM roster_settings WHERE key='calendar_id'"
        ).fetchone()[0]
    )
    content = roster.calendar_bytes(
        roster.assignments(db, *period),
        current_app.config.get("ROSTER_TZ", "Asia/Jerusalem"),
        calendar_id,
        current_app.config.get("ROSTER_SHIFT_START", "08:00"),
        current_app.config.get("ROSTER_SHIFT_END", "20:00"),
    )
    return Response(
        content,
        mimetype="text/calendar",
        headers={
            "Content-Disposition": f"attachment; filename=roster_{period[0]}_{period[1]}.ics"
        },
    )
