"""Closure requirements and their evidence, independent of the two remote workflows."""

import json
import time
from uuid import uuid4

from flask import current_app
from werkzeug.exceptions import BadRequest, Conflict

from .checks import choices, definition, evaluate
from .merge import SIDES, snapshot
from .model import WorkError
from .store import encode, event, get, request_sync

STATES = {
    "pending": "ממתין לאימות",
    "queued": "ממתין לבדיקה",
    "waiting": "ממתין לבדיקה חוזרת",
    "passed": "אומת",
    "failed": "האימות נכשל",
}


def lookup(db, item_id):
    return db.execute(
        "SELECT * FROM work_checks WHERE item_id=?", (item_id,)
    ).fetchone()


def binding(fields):
    return encode({k: fields[k] for k in ("title", "assignee", "serial")})


def attach(db, row, kind, actor, prerequisite=None):
    labels = choices()
    if kind not in labels or (kind == "inventory" and not row["serial"]):
        raise BadRequest("יש לבחור בדיקה זמינה שמתאימה למשימה")
    if lookup(db, row["id"]):
        raise Conflict("כבר הוגדר אימות למשימה")
    if prerequisite:
        previous = get(db, prerequisite)
        if (
            not previous
            or not row["parent_id"]
            or previous["parent_id"] != row["parent_id"]
            or prerequisite >= row["id"]
        ):
            raise BadRequest("נדרשת תת־משימה קודמת באותה הזמנה")
    db.execute(
        """INSERT INTO work_checks(item_id,kind,label,definition,prerequisite,state,
                    request_id,requested_at,binding,actor) VALUES(?,?,?,?,?,'pending',?,?,?,?)""",
        (
            row["id"],
            kind,
            labels[kind],
            definition(kind),
            prerequisite,
            uuid4().hex,
            int(time.time()),
            binding(row),
            actor,
        ),
    )
    touch(db, row["id"], "נדרש אימות לפני סגירה · " + labels[kind], actor)


def touch(db, item_id, message, actor):
    db.execute(
        "UPDATE work_items SET revision=revision+1,updated_at=unixepoch() WHERE id=?",
        (item_id,),
    )
    event(db, item_id, message, actor)


def record(db, check, state, message, actor="worker", observed=None, due=None):
    key = check["item_id"]
    db.execute(
        """UPDATE work_checks SET state=?,message=?,observed_at=?,due_at=?,actor=?
                  WHERE item_id=?""",
        (state, message, observed, due, actor, key),
    )
    db.execute(
        """INSERT INTO work_evidence(item_id,kind,request_id,actor,state,message,observed_at,binding,definition)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
        (
            key,
            check["kind"],
            check["request_id"],
            actor,
            state,
            message,
            observed,
            check["binding"],
            check["definition"],
        ),
    )
    touch(db, key, STATES[state] + " · " + message, actor)


def restart(db, check, fields, reason, actor="worker", state="pending"):
    db.execute(
        """UPDATE work_checks SET request_id=?,requested_at=?,binding=? WHERE item_id=?""",
        (uuid4().hex, int(time.time()), binding(fields), check["item_id"]),
    )
    record(db, lookup(db, check["item_id"]), state, reason, actor)


def actionable(row, check):
    # A closed record edited externally can require fresh evidence for the edit.
    return bool(
        row["state"] in ("synced", "blocked")
        and (
            row["status"] != "done"
            or (check and row["state"] == "blocked" and check["state"] != "passed")
        )
        and row["baseline"]
        and not row["intent"]
        and row["jira_id"]
        and row["dcim_id"]
    )


def submit(db, row, form, actor):
    key = row["id"]
    check = lookup(db, key)
    if not actionable(row, check):
        raise Conflict("נדרשת משימה מקושרת ללא פעולות כתיבה תלויות")
    action = form.get("action")
    if action == "attach" and row["state"] == "synced":
        raw = form.get("prerequisite", "")
        if raw and not (
            raw.isascii() and raw.isdigit() and len(raw) < 19 and int(raw) > 0
        ):
            raise BadRequest("שלב קודם אינו תקין")
        attach(db, row, form.get("kind"), actor, int(raw) if raw else None)
        return
    if not check or check["state"] in {"queued", "waiting"}:
        raise Conflict("לא ניתן לבקש כעת אימות למשימה זו")
    if check["kind"] == "manual" and action == "confirm":
        note = form.get("note", "").strip()
        if len(note) < 5 or len(note) > 300 or not note.isprintable():
            raise BadRequest("נדרש תיעוד באורך 5 עד 300 תווים")
        if check["prerequisite"]:
            previous = get(db, check["prerequisite"])
            if previous["state"] != "synced" or previous["status"] != "done":
                raise Conflict("יש לסיים תחילה את השלב הקודם")
        record(db, check, "passed", note, actor, int(time.time()))
    elif check["kind"] != "manual" and action == "run":
        if (
            check["kind"] not in choices()
            or definition(check["kind"]) != check["definition"]
        ):
            raise Conflict("הגדרת הבדיקה השתנתה. יש לבדוק את תצורת המערכת")
        restart(
            db, check, json.loads(check["binding"]), "התבקשה בדיקה", actor, "queued"
        )
    else:
        raise BadRequest("פעולת אימות אינה תואמת לבדיקה")
    request_sync(db, actor)


def complete(db, child, index):
    if child["state"] != "synced" or child["status"] != "done":
        return False
    check = lookup(db, child["id"])
    if check and check["state"] != "passed":
        return False
    for side in SIDES:
        task = index[side].get(child[side + "_id"])
        if (
            not task
            or task.status != "done"
            or (check and snapshot(task) != child[side + "_snapshot"])
        ):
            return False
    return True


def guard(db, row, fields, index):
    check = lookup(db, row["id"])
    if not check:
        return
    closing = fields["status"] == "done"
    same = binding(fields) == check["binding"]
    if same and closing and row["status"] == "done" and check["state"] == "passed":
        return
    if not same or (row["status"] == "done" and not closing):
        with db:
            restart(db, check, fields, "פרטי המשימה השתנו או שהמשימה נפתחה מחדש")
        check = lookup(db, row["id"])
    if check["prerequisite"] and not complete(
        db, get(db, check["prerequisite"]), index
    ):
        if check["state"] in ("passed", "waiting"):
            with db:
                restart(db, check, fields, "השלב הקודם טרם אומת")
        if closing or check["state"] == "queued":
            raise WorkError("נדרש סיום מאומת של השלב הקודם")
        return
    if not closing and check["state"] not in {"queued", "waiting"}:
        return
    kind = check["kind"]
    if definition(kind) != check["definition"]:
        raise WorkError("הגדרת האימות השתנתה. יש לבדוק את תצורת המערכת")
    rule = current_app.config["WORK_CHECKS"].get(kind, {})
    now = int(time.time())
    if check["state"] == "passed":
        if kind == "manual" or (
            kind != "inventory"
            and now - check["observed_at"] <= rule.get("max_age", 300)
        ):
            return
        if kind != "inventory":
            with db:
                restart(db, check, fields, "תוקף המדידה הסתיים")
            check = lookup(db, row["id"])
    if kind == "manual":
        raise WorkError("נדרש אישור ידני מתועד לפני העברת הסגירה")
    if check["state"] == "failed":
        raise WorkError("האימות נכשל. יש לבדוק את התוצאה ולבקש בדיקה חוזרת")
    if check["due_at"] and now < check["due_at"]:
        if closing:
            raise WorkError("ממתינים לאימות חוזר לפני סגירה")
        return
    try:
        passed, ref, observed = evaluate(db, check, {**dict(row), **fields})
        if check["due_at"] and (observed < check["due_at"] or ref == check["message"]):
            raise WorkError("נדרשת מדידה חדשה לאחר זמן ההמתנה")
    except WorkError as exc:
        with db:
            record(db, check, "failed", str(exc))
        raise
    delay = rule.get("repeat_after", 0)
    due = int(time.time()) + delay if passed and delay and not check["due_at"] else None
    state = "waiting" if due else ("passed" if passed else "failed")
    if not (kind == "inventory" and passed and check["state"] == "passed"):
        with db:
            record(db, check, state, ref, observed=observed, due=due)
    if closing and state != "passed":
        raise WorkError("טרם התקבל אימות מוצלח להעברת הסגירה")
