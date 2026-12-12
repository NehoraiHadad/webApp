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
from ..modules.firmware import fingerprint, provider_for
from ..modules.jira_rest import server_url
from ..modules.upgrade_domains import approval_evidence, domains
from ..security import (
    allowed,
    integration_write_allowed,
    permissions_for,
    require_integration_write,
)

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
        """SELECT a.*, j.wave_no, j.finished_at FROM automations a JOIN campaign_jobs j USING(instance_id)
           WHERE j.campaign_id=? ORDER BY j.position""",
        (key,),
    ).fetchall()


def next_wave(rows):
    """A partial retry retains the original wave boundary."""
    unfinished = [row for row in rows if row["status"] != "completed"]
    return [row for row in unfinished if row["wave_no"] == unfinished[0]["wave_no"]]


def cooldown_end(group, rows, wave):
    if not group["cooldown"] or not wave or not wave[0]["wave_no"]:
        return 0
    previous = [
        row["finished_at"] for row in rows if row["wave_no"] == wave[0]["wave_no"] - 1
    ]
    if not previous or not all(previous):
        # A missing completion checkpoint cannot prove the cooling period elapsed.
        return group["ends"]
    return max(previous) + group["cooldown"] * 60


def max_parallel():
    return min(20, current_app.config.get("UPGRADE_MAX_PARALLEL", 20))


def owner_authorized(group):
    account = current_app.config["ACCOUNTS"].get(group["owner"])
    if not account:
        return False
    permissions = permissions_for(account)
    return "automation.execute" in permissions and (
        group["mode"] == "serial" or "automation.parallel" in permissions
    )


def reviewer():
    return g.role == "admin" and allowed("automation.parallel_approve")


def needs_review(group, wave):
    return bool(wave and wave[0]["wave_no"] and group["parallel_limit"] > 5)


def wave_token(db, group, wave):
    """Tie a second signature to the exact request, including dependency evidence."""
    return fingerprint([approval_evidence(db, group, row) for row in wave])


def ready_for_approval(group, rows, wave, now):
    return (
        bool(wave)
        and not group["canceled"]
        and group["starts"] <= now < group["ends"]
        and group["parallel_limit"] <= max_parallel()
        and owner_authorized(group)
        and cooldown_end(group, rows, wave) <= now
        and not any(
            row["status"] in {"queued", "running", "stopping", "recovery_required"}
            for row in rows
        )
        and all(
            row["user_id"] == group["owner"]
            and row["status"] == "draft"
            and row["plan_fingerprint"]
            and row["plan_json"]
            and (row["plan_expires_at"] or 0) > now
            and integration_write_allowed(provider_for(row["automation_type"]))
            for row in wave
        )
    )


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
        """SELECT * FROM upgrade_campaigns WHERE owner=?
           OR (? AND pending_token IS NOT NULL AND canceled=0)
           ORDER BY rowid DESC""",
        (g.username, reviewer()),
    ):
        rows = members(db, item["id"])
        wave = next_wave(rows)
        ready = ready_for_approval(item, rows, wave, now)
        review = item["owner"] != g.username
        token = (
            wave_token(db, item, wave) if ready and needs_review(item, wave) else None
        )
        pending = bool(token and token == item["pending_token"])
        if review and not pending:
            continue
        jobs = []
        for row in rows:
            item_domains = domains(db, row)
            jobs.append(
                dict(
                    row,
                    plan=json.loads(row["plan_json"] or "null"),
                    domains=sorted(item_domains) if item_domains else None,
                )
            )
        until = cooldown_end(item, rows, wave)
        groups.append(
            dict(
                item,
                rows=jobs,
                wave=wave,
                ready=ready,
                review=review,
                pending=pending,
                token=token,
                wait_until=until if until > now else 0,
            )
        )
    return render_template(
        "campaigns.html",
        drafts=drafts,
        groups=groups,
        jira_base=jira_base,
        max_parallel=max_parallel(),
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
    mode = request.form.get("mode", "serial")
    cooldown = 0
    reason = request.form.get("reason", "").strip()
    limit = 1
    if mode not in {"serial", "parallel", "auto"} or len(reason) > 300:
        abort(400, "הגדרות ביצוע לא תקינות")
    if "cooldown" in request.form:
        cooldown = request.form.get("cooldown", type=int)
        if cooldown is None or not 0 <= cooldown <= 1440:
            abort(400, "יש לבחור זמן המתנה בין 0 ל־1,440 דקות")
    if mode != "serial":
        if not allowed("automation.parallel"):
            abort(403)
        limit = request.form.get("parallel_limit", type=int)
        if not limit or not 2 <= limit <= max_parallel() or len(reason) < 5:
            abort(400, "יש לבחור מגבלת מקביליות תקינה ולנמק את הביצוע המקביל")
    selected.remove(trial)
    db = get_db()
    key = str(uuid4())
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO upgrade_campaigns(id,owner,name,starts,ends,jira_key,wave_size,mode,parallel_limit,cooldown,reason)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                g.username,
                name,
                starts,
                ends,
                jira,
                size,
                mode,
                limit,
                cooldown,
                reason,
            ),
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
            db.execute(
                """INSERT INTO campaign_jobs(campaign_id,instance_id,position,wave_no)
                   VALUES (?,?,?,?)""",
                (
                    key,
                    job,
                    position,
                    0 if position == 0 else 1 + (position - 1) // size,
                ),
            )
            record_event(db, job, "campaign", name, g.username)
    return redirect(url_for(".index"), code=303)


def approval_wave(db, group, *, manager):
    """Validate every member under the write lock before changing any state."""
    from ..automation_manager import validate_start

    rows = members(db, group["id"])
    wave = next_wave(rows)
    if not owner_authorized(group):
        abort(403, "נדרשת הרשאה מתאימה להפעלת הקמפיין")
    if group["mode"] != "serial" and request.form.getlist("confirm") != ["yes"]:
        abort(400, "יש לאשר את מגבלות הביצוע ואת התוכניות שנבדקו")
    if not manager and request.form.getlist("jobs") != [r["instance_id"] for r in wave]:
        raise Conflict("סדר המשימות השתנה. יש לרענן את הקמפיין")
    for row in wave:
        require_integration_write(provider_for(row["automation_type"]))
    if not ready_for_approval(group, rows, wave, int(time.time())):
        raise Conflict("יש לבדוק את חלון התחזוקה, זמן ההמתנה ותוקף התוכניות")
    token = wave_token(db, group, wave) if needs_review(group, wave) else None
    if manager and (
        not token
        or token != group["pending_token"]
        or request.form.getlist("token") != [token]
    ):
        raise Conflict("התוכניות השתנו או שהאישור כבר נוצל. יש לבקש אישור חדש")
    for row in wave:
        supplied = (
            row["plan_fingerprint"] if manager else request.form.get(row["instance_id"])
        )
        # During endorsement, execution authority comes from the original owner.
        validate_start(db, row, row["automation_type"], supplied, can_execute=True)
        problem = incident_block(db, row["serial_number"])
        if problem:
            raise Conflict(problem)
    return wave, token


def journal_wave(db, group, wave, phase):
    detail = f"{group['name']} · {group['mode']} · {group['parallel_limit']} · {group['reason']}"
    for row in wave:
        record_event(db, row["instance_id"], phase, detail, g.username)


def queue_wave(db, group, wave, token=None):
    db.execute(
        """UPDATE upgrade_campaigns SET pending_token=NULL, endorsed_token=?, endorsed_by=?
           WHERE id=?""",
        (token, g.username if token else None, group["id"]),
    )
    if token:
        journal_wave(db, group, wave, "campaign_endorsed")
    for row in wave:
        if group["mode"] != "serial":
            db.execute(
                "UPDATE campaign_jobs SET approved_evidence=? WHERE instance_id=?",
                (approval_evidence(db, group, row), row["instance_id"]),
            )
        db.execute(
            """UPDATE automations SET status='queued',message='queued',approved_by=?
               WHERE instance_id=?""",
            (group["owner"], row["instance_id"]),
        )
    journal_wave(db, group, wave, "queued")


@campaigns.post("/<key>/approve")
def approve(key):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        group = owned(db, key)
        wave, token = approval_wave(db, group, manager=False)
        if token:
            if token == group["pending_token"]:
                raise Conflict("הבקשה כבר ממתינה לאישור מנהל נוסף")
            db.execute(
                """UPDATE upgrade_campaigns SET pending_token=?, endorsed_token=NULL,
                   endorsed_by=NULL WHERE id=?""",
                (token, key),
            )
            journal_wave(db, group, wave, "campaign_requested")
        else:
            queue_wave(db, group, wave)
    return redirect(url_for(".index"), code=303)


@campaigns.post("/<key>/endorse")
def endorse(key):
    if not reviewer():
        abort(403)
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        group = db.execute(
            "SELECT * FROM upgrade_campaigns WHERE id=?", (key,)
        ).fetchone()
        if not group:
            abort(404)
        if group["owner"] == g.username:
            abort(403, "אישור נוסף חייב להינתן על ידי מנהל אחר")
        if not group["pending_token"]:
            raise Conflict("אין בקשה ממתינה לאישור")
        wave, token = approval_wave(db, group, manager=True)
        queue_wave(db, group, wave, token)
    return redirect(url_for(".index"), code=303)


@campaigns.post("/<key>/cancel")
def cancel(key):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        owned(db, key)
        db.execute(
            "UPDATE upgrade_campaigns SET canceled=1,pending_token=NULL WHERE id=?",
            (key,),
        )
        for row in members(db, key):
            if row["status"] in {"draft", "review_required", "queued"}:
                job = row["instance_id"]
                db.execute(
                    "UPDATE automations SET status='stopped', message='Campaign canceled' WHERE instance_id=?",
                    (job,),
                )
                record_event(db, job, "stopped", "Campaign canceled", g.username)
    return redirect(url_for(".index"), code=303)
