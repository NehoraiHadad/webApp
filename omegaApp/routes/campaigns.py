"""Sequence previously reviewed firmware drafts within an operator's window."""

import json
import re
import time
from uuid import uuid4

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

from ..automation_journal import record_event
from ..db import get_db
from ..modules.change_policy import incident_block
from ..modules.firmware import provider_for
from ..modules.jira_rest import server_url
from ..security import integration_write_allowed, require_integration_write

campaigns = Blueprint("campaigns", __name__, url_prefix="/campaigns")


def migrate(db, schema):
    db.execute("""CREATE TABLE IF NOT EXISTS upgrade_campaigns (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
        starts INTEGER NOT NULL, ends INTEGER NOT NULL, jira_key TEXT,
        wave_size INTEGER NOT NULL, canceled INTEGER NOT NULL DEFAULT 0
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS campaign_jobs (
        campaign_id TEXT NOT NULL REFERENCES upgrade_campaigns(id),
        instance_id TEXT PRIMARY KEY REFERENCES automations(instance_id),
        position INTEGER NOT NULL, UNIQUE(campaign_id,position)
    )""")


def members(db, key):
    return db.execute(
        """SELECT a.* FROM automations a JOIN campaign_jobs j USING(instance_id)
           WHERE j.campaign_id=? ORDER BY j.position""",
        (key,),
    ).fetchall()


def next_wave(rows, size):
    for index, row in enumerate(rows):
        if row["status"] != "completed":
            return rows[index : index + size] if index else rows[:1]
    return []


def owned(db, key):
    item = db.execute(
        "SELECT * FROM upgrade_campaigns WHERE id=? AND owner=?", (key, g.username)
    ).fetchone()
    if not item:
        abort(404)
    return item


@campaigns.get("/")
def index():
    db = get_db()
    drafts = db.execute(
        """SELECT * FROM automations a WHERE user_id=? AND status='draft' AND isTracked=1
           AND NOT EXISTS (SELECT 1 FROM campaign_jobs j WHERE j.instance_id=a.instance_id)
           ORDER BY created_at DESC, rowid DESC""",
        (g.username,),
    ).fetchall()
    try:
        jira_base = server_url(current_app.config)
    except ValueError:
        jira_base = None
    groups = []
    now = int(time.time())
    for item in db.execute(
        "SELECT * FROM upgrade_campaigns WHERE owner=? ORDER BY rowid DESC",
        (g.username,),
    ):
        rows = members(db, item["id"])
        wave = next_wave(rows, item["wave_size"])
        ready = item["starts"] <= now < item["ends"] and all(
            r["status"] == "draft"
            and r["plan_fingerprint"]
            and (r["plan_expires_at"] or 0) > now
            and integration_write_allowed(provider_for(r["automation_type"]))
            for r in wave
        )
        jobs = [dict(r, plan=json.loads(r["plan_json"] or "null")) for r in rows]
        groups.append(dict(item, rows=jobs, wave=wave, ready=ready))
    return render_template(
        "campaigns.html", drafts=drafts, groups=groups, jira_base=jira_base
    )


@campaigns.post("/")
def create():
    name = request.form.get("name", "").strip()
    jira = request.form.get("jira", "").strip().upper()
    starts = request.form.get("starts", type=int)
    ends = request.form.get("ends", type=int)
    size = request.form.get("size", type=int)
    selected = request.form.getlist("jobs")
    trial = request.form.get("trial")
    if not (
        1 <= len(name) <= 100
        and 2 <= len(selected) <= 100
        and len(set(selected)) == len(selected)
        and trial in selected
        and starts
        and ends
        and 0 < starts < ends <= starts + 86400
        and time.time() < ends <= time.time() + 366 * 86400
        and size
        and 1 <= size <= 20
        and (not jira or re.fullmatch(r"[A-Z][A-Z0-9_]{0,30}-[1-9][0-9]{0,12}", jira))
    ):
        abort(400, "יש לבחור לפחות שתי טיוטות, שרת ניסיון וחלון תקף עד 24 שעות")
    selected.remove(trial)
    db = get_db()
    key = str(uuid4())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO upgrade_campaigns(id,owner,name,starts,ends,jira_key,wave_size)
            VALUES(?,?,?,?,?,?,?)""",
            (key, g.username, name, starts, ends, jira, size),
        )
        seen = set()
        for position, job in enumerate([trial, *selected]):
            row = db.execute(
                """SELECT a.* FROM automations a LEFT JOIN campaign_jobs j USING(instance_id)
                WHERE a.instance_id=? AND user_id=? AND status='draft' AND isTracked=1
                AND j.instance_id IS NULL""",
                (job, g.username),
            ).fetchone()
            if not row or row["serial_number"].strip().casefold() in seen:
                raise Conflict("יש לבחור טיוטות זמינות של שרתים שונים")
            seen.add(row["serial_number"].strip().casefold())
            db.execute("INSERT INTO campaign_jobs VALUES (?,?,?)", (key, job, position))
            record_event(db, job, "campaign", name, g.username)
    return redirect(url_for(".index"), code=303)


@campaigns.post("/<key>/approve")
def approve(key):
    from ..automation_manager import validate_start

    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        group = owned(db, key)
        now = int(time.time())
        if group["canceled"] or not group["starts"] <= now < group["ends"]:
            raise Conflict("חלון התחזוקה סגור")
        rows = members(db, key)
        wave = next_wave(rows, group["wave_size"])
        if not wave or request.form.getlist("jobs") != [r["instance_id"] for r in wave]:
            raise Conflict("סדר המשימות השתנה. יש לרענן את הקמפיין")
        for row in wave:
            job = row["instance_id"]
            require_integration_write(provider_for(row["automation_type"]))
            validate_start(db, row, row["automation_type"], request.form.get(job))
            problem = incident_block(db, row["serial_number"])
            if problem:
                raise Conflict(problem)
            db.execute(
                "UPDATE automations SET status='queued',message='queued',approved_by=? WHERE instance_id=?",
                (g.username, job),
            )
            record_event(db, job, "queued", group["name"], g.username)
    return redirect(url_for(".index"), code=303)


@campaigns.post("/<key>/cancel")
def cancel(key):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        owned(db, key)
        db.execute("UPDATE upgrade_campaigns SET canceled=1 WHERE id=?", (key,))
        for row in members(db, key):
            if row["status"] in {"draft", "review_required", "queued"}:
                job = row["instance_id"]
                db.execute(
                    "UPDATE automations SET status='stopped', message='Campaign canceled' WHERE instance_id=?",
                    (job,),
                )
                record_event(db, job, "stopped", "Campaign canceled", g.username)
    return redirect(url_for(".index"), code=303)
