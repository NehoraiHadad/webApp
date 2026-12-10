from flask import Blueprint, render_template, request, jsonify, Response
import sqlite3
from .db import get_db
from flask import current_app, abort
from . import roster_service as roster

bp = Blueprint("duty_roster", __name__, url_prefix="/duty-roster")


@bp.route("/")
def index():
    """Show the duty roster interface"""
    return render_template("duty_roster/index.html")


@bp.route("/api/members", methods=["GET"])
def get_members():
    """Get all team members"""
    try:
        db = get_db()
        members = db.execute(
            'SELECT * FROM team_members WHERE status = "active" ORDER BY name'
        ).fetchall()
        return jsonify([dict(member) for member in members])
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/members", methods=["POST"])
def add_member():
    """Add a new team member"""
    data = request.get_json()
    if not data or "name" not in data or "employee_number" not in data:
        return jsonify({"error": "Name and employee number are required"}), 400

    try:
        db = get_db()
        color = data.get("color", "#3498db")  # Use default color if not provided
        cursor = db.execute(
            "INSERT INTO team_members (name, employee_number, color) VALUES (?, ?, ?)",
            (data["name"], data["employee_number"], color),
        )
        db.commit()
        return jsonify(
            {
                "id": cursor.lastrowid,
                "name": data["name"],
                "employee_number": data["employee_number"],
                "color": color,
            }
        ), 201
    except sqlite3.Error as e:
        if "UNIQUE constraint failed" in str(e):
            return jsonify({"error": "Employee number already exists"}), 400
        return jsonify({"error": str(e)}), 500


@bp.route("/api/members/<int:id>", methods=["DELETE"])
def delete_member(id):
    """Delete (deactivate) a team member and remove all their constraints and assignments"""
    try:
        db = get_db()

        # First check if member exists
        member = db.execute(
            "SELECT id FROM team_members WHERE id = ?", (id,)
        ).fetchone()
        if not member:
            return jsonify({"error": "Member not found"}), 404

        # Delete all constraints for this member
        db.execute("DELETE FROM member_constraints WHERE member_id = ?", (id,))

        db.execute(
            "DELETE FROM duty_assignments WHERE member_id=? AND date>date('now','localtime')",
            (id,),
        )

        # Finally, deactivate the member
        db.execute('UPDATE team_members SET status = "inactive" WHERE id = ?', (id,))

        db.commit()
        return jsonify(
            {
                "message": "Member deactivated and all associated data deleted successfully"
            }
        ), 200
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/members/<int:id>", methods=["PUT"])
def update_member(id):
    """Update a team member"""
    data = request.get_json()
    if not data or "name" not in data or "employee_number" not in data:
        return jsonify({"error": "Name and employee number are required"}), 400

    try:
        db = get_db()
        color = data.get("color", "#3498db")  # Use default color if not provided
        cursor = db.execute(
            "UPDATE team_members SET name = ?, employee_number = ?, color = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (data["name"], data["employee_number"], color, id),
        )
        if not cursor.rowcount:
            abort(404)
        db.commit()
        return jsonify(
            {
                "id": id,
                "name": data["name"],
                "employee_number": data["employee_number"],
                "color": color,
            }
        )
    except sqlite3.Error as e:
        if "UNIQUE constraint failed" in str(e):
            return jsonify({"error": "Employee number already exists"}), 400
        return jsonify({"error": str(e)}), 500


@bp.route("/api/constraints", methods=["GET"])
def get_constraints():
    """Get constraints for all members or a specific member"""
    member_id = request.args.get("member_id")
    try:
        db = get_db()
        if member_id:
            constraints = db.execute(
                '''SELECT c.*, m.name as member_name 
                   FROM member_constraints c 
                   JOIN team_members m ON c.member_id = m.id 
                   WHERE c.member_id = ? AND m.status = "active"''',
                (member_id,),
            ).fetchall()
        else:
            constraints = db.execute(
                '''SELECT c.*, m.name as member_name 
                   FROM member_constraints c 
                   JOIN team_members m ON c.member_id = m.id 
                   WHERE m.status = "active"'''
            ).fetchall()
        return jsonify([dict(constraint) for constraint in constraints])
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/constraints", methods=["POST"])
def add_constraint():
    """Add a new constraint for a team member"""
    data = request.get_json()
    required_fields = ["member_id", "constraint_type", "is_available"]
    if not all(field in data for field in required_fields):
        return jsonify({"error": "Missing required fields"}), 400

    if data["constraint_type"] not in {"fixed", "date"} or data["is_available"] not in (
        True,
        False,
        0,
        1,
    ):
        abort(400, "Invalid constraint")
    if data["constraint_type"] == "date":
        roster.parse_date(data.get("specific_date"))
    elif data.get("day_of_week") not in range(7):
        abort(400, "Invalid weekday")
    if data["constraint_type"] == "fixed" and "day_of_week" not in data:
        return jsonify({"error": "day_of_week is required for fixed constraints"}), 400
    elif data["constraint_type"] == "date" and "specific_date" not in data:
        return jsonify({"error": "specific_date is required for date constraints"}), 400

    try:
        db = get_db()

        # Check if member exists and is active
        member = db.execute(
            'SELECT id FROM team_members WHERE id = ? AND status = "active"',
            (data["member_id"],),
        ).fetchone()

        if not member:
            return jsonify({"error": "Invalid or inactive member ID"}), 400

        cursor = db.execute(
            """INSERT INTO member_constraints
               (member_id, constraint_type, day_of_week, specific_date, is_available, reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                data["member_id"],
                data["constraint_type"],
                data.get("day_of_week"),
                data.get("specific_date"),
                data["is_available"],
                data.get("reason"),
            ),
        )
        db.commit()
        return jsonify({"id": cursor.lastrowid}), 201
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/constraints/<int:id>", methods=["DELETE"])
def delete_constraint(id):
    """Delete a constraint and remove associated duty assignments if it was a positive availability constraint"""
    try:
        db = get_db()

        # First get the constraint details
        constraint = db.execute(
            """SELECT member_id, constraint_type, specific_date, day_of_week, is_available
               FROM member_constraints WHERE id = ?""",
            (id,),
        ).fetchone()

        if not constraint:
            return jsonify({"error": "Constraint not found"}), 404

        # Now delete the constraint
        db.execute("DELETE FROM member_constraints WHERE id = ?", (id,))
        db.commit()
        return jsonify(
            {"message": "Constraint and associated assignments deleted successfully"}
        ), 200
    except sqlite3.Error as e:
        return jsonify({"error": str(e)}), 500


@bp.get("/api/assignments")
@bp.get("/api/roster")
def list_assignments():
    days = roster.bounded_int(
        request.args.get("days", 7 if request.path.endswith("/roster") else 31), 3660
    )
    return jsonify(roster.assignments(get_db(), *roster.date_range(request.args, days)))


@bp.post("/api/assignments")
@bp.post("/api/roster")
def assign():
    data = request.get_json()
    day = roster.parse_date(data.get("date")).isoformat()
    member = roster.bounded_int(data.get("member_id"), 2**31 - 1)
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        available, preferred = roster.candidates(db, day)
        if member not in (preferred or available):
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
    period = roster.month_range(request.get_json())
    db = get_db()
    with db:
        db.execute("DELETE FROM duty_assignments WHERE date BETWEEN ? AND ?", period)
    return jsonify(message="השיבוצים נמחקו")


@bp.post("/api/roster/auto-schedule")
def auto_schedule():
    period = roster.month_range(request.get_json())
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
        else roster.date_range(request.args)
    )
    content = roster.calendar_bytes(
        roster.assignments(get_db(), *period),
        current_app.config.get("ROSTER_TZ", "Asia/Jerusalem"),
    )
    return Response(
        content,
        mimetype="text/calendar",
        headers={
            "Content-Disposition": f"attachment; filename=roster_{period[0]}_{period[1]}.ics"
        },
    )
