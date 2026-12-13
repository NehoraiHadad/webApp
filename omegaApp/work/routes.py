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
from . import verification
from .checks import choices
from .engine import lock
from .merge import conflicts
from .planning import (
    DECOMMISSION,
    MAX_STEPS,
    build_plan,
    can_decommission,
    plannable,
    requirements,
    shared_templates,
)
from .store import change, event, get, insert, request_sync

work = Blueprint("work", __name__, url_prefix="/work")


def configured():
    config = current_app.config
    return bool(config["WORK_DCIM"] and config["WORK_JIRA"])


def can_manage():
    return (
        allowed("work.manage")
        and configured()
        and current_app.config["WORK_SYNC_ENABLED"]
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
    checks = {r["item_id"]: dict(r) for r in db.execute("SELECT * FROM work_checks")}
    earlier = {}
    manage = can_manage()
    for row in db.execute(
        "SELECT * FROM work_items ORDER BY parent_id IS NOT NULL,CASE WHEN parent_id IS NULL THEN updated_at END DESC,id"
    ):
        item = dict(row)
        key = item["jira_key"]
        check = checks.get(item["id"])
        if check:
            check["subject"] = json.loads(check["binding"])
            check["evidence"] = db.execute(
                "SELECT * FROM work_evidence WHERE item_id=? ORDER BY id DESC LIMIT 10",
                (item["id"],),
            ).fetchall()
        item.update(
            check=check,
            can_verify=manage and verification.actionable(item, check),
            display_user=users.get(item["assignee"], item["assignee"]),
            conflict_fields=conflicts(item),
            mine=bool(identity and item["assignee"] == identity),
            jira_url=f"{base}/browse/{key}" if key and base else None,
            can_plan=manage and plannable(item),
            jira_view=json.loads(item["jira_snapshot"] or "null"),
            dcim_view=json.loads(item["dcim_snapshot"] or "null"),
            children=[],
            events=db.execute(
                "SELECT * FROM work_events WHERE item_id=? ORDER BY id DESC LIMIT 10",
                (item["id"],),
            ).fetchall(),
        )
        earlier[item["id"]] = item["title"]
        if item["parent_id"] is None:
            groups[item["id"]] = item
        else:
            groups[item["parent_id"]]["children"].append(item)
    for item in groups.values():
        item["can_decommission"] = item["can_plan"] and can_decommission(db, item)
    return render_template(
        "work_orders.html",
        groups=list(groups.values()),
        templates=config["WORK_TEMPLATES"],
        shared=shared_templates(db) if manage else {},
        native=bool(config["WORK_DCIM"].get("orders")),
        mirror=bool(config["WORK_DCIM"].get("property")),
        check_options=choices(),
        check_states=verification.STATES,
        titles=earlier,
        decommission=DECOMMISSION,
        max_steps=MAX_STEPS,
        people={uid: users.get(uid, uid) for uid in config["WORK_ASSIGNEES"]},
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
        steps, origin = build_plan(db, row, request.form)
        kinds, sequence = requirements(db, request.form, steps, g.username)
        previous = None
        for (title, assignee), kind in zip(steps, kinds, strict=True):
            key = insert(
                db,
                title=title,
                serial=row["serial"],
                parent_id=item_id,
                assignee=assignee,
                state="planned",
                plan_origin=origin,
            )
            event(db, key, "תוכננה תת־משימה", g.username)
            if kind:
                verification.attach(
                    db, get(db, key), kind, g.username, previous if sequence else None
                )
            previous = key
        change(
            db,
            item_id,
            actor=g.username,
            message=f"מספר שלבים שאושרו לסנכרון · {len(steps)}",
            state="pending",
        )
        request_sync(db, g.username)
    return redirect(url_for(".index"), 303)


@work.post("/<int:item_id>/verify")
def verify(item_id):
    with edit() as db:
        row = locked(db, item_id)
        verification.submit(db, row, request.form, g.username)
    return redirect(url_for(".index", _anchor=f"task-{item_id}"), 303)
