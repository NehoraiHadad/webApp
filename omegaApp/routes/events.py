"""Personal notifications and owner-scoped audit history."""

import json

from flask import Blueprint, abort, g, jsonify, render_template, request, url_for

from ..db import get_db
from ..modules.event_engine import RULES
from ..security import allowed

events = Blueprint("events", __name__, url_prefix="/events")
AREAS = {
    "campaigns": ("קבוצות שדרוג", "campaigns.index"),
    "handoff": ("העברת משמרת", "handoff.index"),
    "upgrades": ("שדרוגים", "automations.index"),
    "sync": ("סנכרון קושחה", "automations.index"),
    "issues": ("תקלות", "issues.index"),
    "panels": ("פאנלים", "panels.index"),
    "inventory": ("מלאי", "server_dashboard.index"),
    "assets": ("נכסים", "asset_detail.detail"),
}
PAGE_SIZE = 30
VISIBLE = "(e.owner IS NULL OR e.owner=:user)"
SUBSCRIBED = "e.rule IN (SELECT value FROM json_each(:rules))"
UNREAD = (
    SUBSCRIBED
    + """ AND NOT EXISTS (
    SELECT 1 FROM event_reads WHERE owner=:user AND event_id=e.id)"""
)


def preferences():
    row = (
        get_db()
        .execute(
            "SELECT rules,auto_issue FROM event_settings WHERE owner=?", (g.username,)
        )
        .fetchone()
    )
    return {
        "rules": json.loads(row["rules"]) if row else list(RULES),
        "auto_issue": bool(row and row["auto_issue"] and allowed("issues.edit")),
    }


def scope():
    return {"user": g.username, "rules": json.dumps(preferences()["rules"])}


def unread_count():
    return (
        get_db()
        .execute(
            f"SELECT count(*) FROM domain_events e WHERE {VISIBLE} AND {UNREAD}",
            scope(),
        )
        .fetchone()[0]
    )


@events.get("/")
def index():
    return render_template(
        "events.html", choices=RULES, areas=AREAS, settings=preferences()
    )


@events.get("/unread")
def unread():
    return jsonify(unread=unread_count())


@events.get("/feed")
def feed():
    params = scope()
    view = request.args.get("view", "audit")
    area = request.args.get("area", "")
    before = request.args.get("before", type=int)
    filters = [VISIBLE]
    if "before" in request.args:
        if not before or not 0 < before < 2**63:
            abort(400)
        filters.append("e.id < :before")
        params["before"] = before
    if area:
        if area not in AREAS:
            abort(400)
        filters.append("e.area=:area")
        params["area"] = area
    if view == "notifications":
        filters.append(SUBSCRIBED)
    elif view == "unread":
        filters.append(UNREAD)
    elif view != "audit":
        abort(400)
    rows = (
        get_db()
        .execute(
            f"""SELECT e.id,e.area,e.entity_id,e.subject,e.state,e.previous,e.rule,
                   e.actor,e.created_at,({UNREAD}) AS unread,i.issue_id
            FROM domain_events e LEFT JOIN event_incidents i
                ON e.area IN ('upgrades','sync') AND i.job=e.entity_id
            WHERE {" AND ".join(filters)} ORDER BY e.id DESC LIMIT :limit""",
            {**params, "limit": PAGE_SIZE + 1},
        )
        .fetchall()
    )
    items = []
    for row in rows[:PAGE_SIZE]:
        item = dict(row)
        endpoint = AREAS[row["area"]][1]
        options = {"issue": row["entity_id"]} if row["area"] == "issues" else {}
        if row["area"] == "assets":
            options = {"key": row["entity_id"]}
        if row["area"] == "handoff":
            options = {"date": row["entity_id"]}
        if row["area"] == "campaigns":
            options = {"_anchor": "campaign-" + row["entity_id"]}
        item["url"] = url_for(endpoint, **options)
        if row["issue_id"]:
            item["incident"] = url_for("issues.index", issue=row["issue_id"])
        items.append(item)
    return jsonify(items=items, unread=unread_count(), more=len(rows) > PAGE_SIZE)


@events.post("/rules")
def rules():
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400)
    selected, automatic = body.get("rules"), body.get("auto_issue", False)
    if (
        not isinstance(selected, list)
        or any(not isinstance(item, str) or item not in RULES for item in selected)
        or not isinstance(automatic, bool)
    ):
        abort(400)
    if automatic and not allowed("issues.edit"):
        abort(403)
    with get_db() as db:
        db.execute(
            """INSERT INTO event_settings(owner,rules,auto_issue) VALUES(?,?,?)
               ON CONFLICT(owner) DO UPDATE SET rules=excluded.rules,auto_issue=excluded.auto_issue""",
            (g.username, json.dumps(sorted(set(selected))), automatic),
        )
    return jsonify(**preferences(), unread=unread_count())


@events.post("/read")
def mark_read():
    body = request.get_json()
    ids = body.get("ids") if isinstance(body, dict) else None
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 300
        or any(type(i) is not int or not 0 < i < 2**63 for i in ids)
    ):
        abort(400)
    with get_db() as db:
        db.execute(
            f"""INSERT OR IGNORE INTO event_reads(owner,event_id)
                SELECT :user,e.id FROM domain_events e
                WHERE {VISIBLE} AND {SUBSCRIBED}
                  AND e.id IN (SELECT value FROM json_each(:ids))""",
            {**scope(), "ids": json.dumps(ids)},
        )
    return jsonify(unread=unread_count())
