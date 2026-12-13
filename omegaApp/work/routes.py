"""Operator inbox and explicit approvals for paired Jira and ITA work items."""

import json
from contextlib import contextmanager

from filelock import Timeout
from flask import (
    Blueprint,
    abort,
    current_app,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import Conflict

from ..db import get_db
from ..modules.jira_rest import server_url
from ..security import allowed
from .engine import lock
from .merge import conflicts
from .store import active, change, event, get, insert, request_sync

work = Blueprint("work", __name__, url_prefix="/work")
STEPS = (
    "אימות המספר הסידורי, הבעלות ומיקום השרת בארון",
    "אישור חלון השינוי ובדיקת תלות בשירותים ובשרתי גיבוי",
    "אימות גיבוי, פינוי עומסי עבודה ואישור בעל השירות",
    "תיעוד החיבורים, הפאנלים ויציאות הרשת לפני הניתוק",
    "אישור כיבוי, ניתוק ופירוק פיזי בידי הצוות המורשה",
    "עדכון מצאי, פינוי המיקום והיציאות ותיעוד הטיפול במדיה",
    "בדיקת שירותים לאחר השינוי ואישור סופי ב־Jira וב־DCIM",
)


def configured():
    config = current_app.config
    return bool(config["WORK_DCIM"] and config["WORK_JIRA"])


def can_manage():
    return (
        allowed("work.manage")
        and configured()
        and current_app.config["WORK_SYNC_ENABLED"]
    )


def plannable(db, item):
    return bool(
        item["parent_id"] is None
        and item["state"] == "synced"
        and item["status"] != "done"
        and item["serial"]
        and item["jira_id"]
        and item["dcim_id"]
        and active(db, item["serial"])
        and not db.execute(
            "SELECT 1 FROM work_items WHERE parent_id=?", (item["id"],)
        ).fetchone()
    )


@work.get("/")
def index():
    db = get_db()
    config = current_app.config
    try:
        base = server_url(config)
    except ValueError:
        base = None
    identity = config["WORK_USERS"].get(g.username, g.username)
    users = {value: name for name, value in config["WORK_USERS"].items()}
    groups = {}
    for row in db.execute(
        "SELECT * FROM work_items ORDER BY parent_id IS NOT NULL,CASE WHEN parent_id IS NULL THEN updated_at END DESC,id"
    ):
        item = dict(row)
        key = item["jira_key"]
        item.update(
            display_user=users.get(item["assignee"], item["assignee"]),
            conflict_fields=conflicts(item),
            mine=bool(identity and item["assignee"] == identity),
            jira_url=f"{base}/browse/{key}" if key and base else None,
            can_plan=can_manage() and plannable(db, item),
            jira_view=json.loads(item["jira_snapshot"] or "null"),
            dcim_view=json.loads(item["dcim_snapshot"] or "null"),
            children=[],
            events=db.execute(
                "SELECT * FROM work_events WHERE item_id=? ORDER BY id DESC LIMIT 10",
                (item["id"],),
            ).fetchall(),
        )
        if item["parent_id"] is None:
            groups[item["id"]] = item
        else:
            groups[item["parent_id"]]["children"].append(item)
    return render_template(
        "work_orders.html",
        groups=list(groups.values()),
        steps=STEPS,
        requested=bool(db.execute("SELECT requested FROM work_control").fetchone()[0]),
        ready=configured(),
        enabled=config["WORK_SYNC_ENABLED"],
        can_sync=can_manage(),
        last_run=db.execute(
            "SELECT * FROM work_control WHERE finished_at IS NOT NULL"
        ).fetchone(),
    )


@work.before_request
def check_enabled():
    if request.method == "POST" and not can_manage():
        abort(403, "סנכרון משימות אינו מופעל או שאין הרשאה")


@contextmanager
def edit():
    try:
        with lock(), get_db() as db:
            yield db
    except Timeout as exc:
        raise Conflict("סנכרון מתבצע כעת. יש לרענן את המשימות לאחר סיומו") from exc


def locked(db, item_id):
    db.execute("BEGIN IMMEDIATE")
    row = get(db, item_id)
    if not row:
        abort(404)
    if row["revision"] != request.form.get("revision", type=int):
        raise Conflict("המשימה השתנתה. יש לרענן לפני האישור")
    return row


@work.post("/sync")
def sync():
    with get_db() as db:
        request_sync(db, g.username)
    return redirect(url_for(".index"), 303)


@work.post("/<int:item_id>/resolve")
def resolve(item_id):
    source = request.form.get("source")
    if source not in ("jira", "dcim"):
        abort(400)
    with edit() as db:
        row = locked(db, item_id)
        if row["state"] != "conflict" or row["intent"]:
            raise Conflict("נדרש עימות בין שתי גרסאות קיימות")
        change(
            db,
            item_id,
            actor=g.username,
            resolution=source,
            state="pending",
            message=f"נבחרה גרסת {source.upper()} לאימות חוזר",
        )
        request_sync(db, g.username)
    return redirect(url_for(".index"), 303)


@work.post("/<int:item_id>/plan")
def plan(item_id):
    if request.form.get("confirm") != "yes":
        abort(400, "נדרש אישור ליצירת תתי־משימות")
    with edit() as db:
        row = locked(db, item_id)
        if not plannable(db, row):
            raise Conflict("נדרשת משימה פתוחה ומסונכרנת לשרת פעיל ללא תתי־משימות")
        for number, step in enumerate(STEPS, 1):
            key = insert(
                db,
                title=f"{number}. {step} · {row['serial']}",
                serial=row["serial"],
                parent_id=item_id,
                assignee=row["assignee"],
                state="planned",
                plan_origin=row["baseline"],
            )
            event(db, key, "תוכננה תת־משימה לפירוק שרת", g.username)
        change(
            db,
            item_id,
            actor=g.username,
            message="אושרה תוכנית פירוק. ממתינים לאימות מול שתי המערכות",
            state="pending",
        )
        request_sync(db, g.username)
    return redirect(url_for(".index"), 303)
