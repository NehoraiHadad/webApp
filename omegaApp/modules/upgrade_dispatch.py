"""Choose one compatible batch, then reserve it atomically on the coordinator."""

import time

from flask import current_app

from ..automation_journal import record_event
from ..db import get_db
from ..security import integration_write_allowed, permissions_for
from .change_policy import campaign_block, change_block
from .firmware import ReviewRequired, provider_for
from .upgrade_domains import approval_evidence, domains
from .upgrade_preflight import preflight


def _candidates(db):
    # No unrelated queue entry may join a batch. A recovery hold only excludes
    # the affected serial. The campaign guard also freezes its remaining wave.
    first = db.execute(
        """SELECT q.*, j.campaign_id, j.wave_no, j.approved_evidence FROM automations q
           LEFT JOIN campaign_jobs j USING(instance_id)
           WHERE q.status='queued' AND NOT EXISTS (
               SELECT 1 FROM automations a WHERE a.status='recovery_required'
               AND trim(a.serial_number)=trim(q.serial_number) COLLATE NOCASE)
           ORDER BY COALESCE((SELECT min(base.created_at) FROM campaign_jobs cj
               JOIN automations base USING(instance_id)
               WHERE cj.campaign_id=j.campaign_id),q.created_at),
               j.campaign_id,j.position,q.rowid LIMIT 1"""
    ).fetchone()
    if not first:
        return None, []
    if not first["campaign_id"]:
        return None, [first]
    group = db.execute(
        "SELECT * FROM upgrade_campaigns WHERE id=?", (first["campaign_id"],)
    ).fetchone()
    if group["mode"] == "serial" or first["wave_no"] == 0:
        return group, [first]
    rows = db.execute(
        """SELECT a.*, j.campaign_id, j.wave_no, j.approved_evidence FROM automations a
           JOIN campaign_jobs j USING(instance_id)
           WHERE j.campaign_id=? AND j.wave_no=? AND a.status='queued' ORDER BY j.position""",
        (group["id"], first["wave_no"]),
    ).fetchall()
    return group, rows


def _block(db, job, manager, group):
    provider = provider_for(job["automation_type"])
    accounts = current_app.config["ACCOUNTS"]
    owner = accounts.get(job["approved_by"])
    permissions = permissions_for(owner) if owner else set()
    if (
        job["automation_type"] not in manager.automation_types
        or not integration_write_allowed(provider)
        or job["approved_by"] != job["user_id"]
        or "automation.execute" not in permissions
        or not job["plan_json"]
        or not job["plan_fingerprint"]
        or (job["plan_expires_at"] or 0) <= time.time()
    ):
        return f"A fresh approved plan and {provider.upper()} write access are required"
    if group and group["mode"] != "serial":
        if (
            "automation.parallel" not in permissions
            or group["owner"] != job["approved_by"]
            or group["parallel_limit"] > current_app.config["UPGRADE_MAX_PARALLEL"]
            or group["pending_token"]
        ):
            return "נדרש אישור עדכני לביצוע מקבילי"
        if job["approved_evidence"] != approval_evidence(db, group, job):
            return "התוכנית או התלויות השתנו לאחר האישור"
        if job["wave_no"] > 0 and group["parallel_limit"] > 5:
            reviewer = accounts.get(group["endorsed_by"], {})
            if (
                not group["endorsed_token"]
                or group["endorsed_by"] == group["owner"]
                or reviewer.get("role") != "admin"
                or "automation.parallel_approve" not in permissions_for(reviewer)
            ):
                return "נדרש אישור מנהל נוסף"
    if db.execute(
        """SELECT 1 FROM automations WHERE status='recovery_required'
           AND trim(serial_number)=trim(?) COLLATE NOCASE""",
        (job["serial_number"],),
    ).fetchone():
        return "נדרש בירור מצב השרת לאחר פעולה קודמת"
    return change_block(db, job["serial_number"]) or campaign_block(
        db, job, time.time()
    )


def _select(db, manager, group, jobs, single):
    """Do live reads outside the SQLite write transaction."""
    parallel = group and group["mode"] != "serial"
    limit = group["parallel_limit"] if parallel and not single else 1
    selected = []
    occupied = set()
    started = time.monotonic()
    for job in jobs:
        local = domains(db, job) if parallel else None
        if selected and (not local or occupied.intersection(local)):
            if group["mode"] == "auto":
                continue
            break
        reason = _block(db, job, manager, group)
        if reason:
            return [], (job, reason)
        if parallel:
            try:
                live = preflight(job, group)
            except ReviewRequired as exc:
                return [], (job, str(exc))
            if time.monotonic() - started > 60:
                return [], (job, "בדיקת התלויות התארכה. יש לרענן את התוכנית")
            if occupied.intersection(live):
                if group["mode"] == "auto":
                    continue
                break
            occupied.update(live)
        selected.append((job, local))
        if not local or len(selected) >= limit:
            break
        occupied.update(local)
    return selected, None


def _hold(db, job, message):
    db.execute(
        """UPDATE automations SET status='review_required',message=?,
           plan_fingerprint=NULL,approved_by=NULL WHERE instance_id=? AND status='queued'""",
        (message, job["instance_id"]),
    )
    record_event(db, job["instance_id"], "review_required", message)


def claim(manager, *, single=False):
    """Return (reserved jobs, handled count). Never hold a lock during network I/O."""
    db = get_db()
    group, jobs = _candidates(db)
    if not jobs:
        return [], 0
    selected, failure = _select(db, manager, group, jobs, single)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM automations WHERE status IN ('running','stopping')"
        ).fetchone():
            return [], 0
        # Stop, new approval or changed membership during preflight invalidates
        # the entire selection. Replan from scratch on the next worker tick.
        if (group, jobs) != _candidates(db):
            return [], 0
        if failure:
            _hold(db, *failure)
            return [], 1
        for job, local in selected:
            reason = _block(db, job, manager, group)
            if reason:
                _hold(db, job, reason)
                return [], 1
        for job, local in selected:
            db.execute(
                """UPDATE automations SET status='running',attempt=attempt+1,
                   maintenance_ack_by=NULL WHERE instance_id=?""",
                (job["instance_id"],),
            )
            message = "Rechecking approved inventory"
            if group and group["mode"] != "serial":
                message += (
                    f" (batch size {len(selected)})"
                    if local
                    else " (isolated, dependency data incomplete)"
                )
            record_event(db, job["instance_id"], "validating", message)
    return [job for job, _ in selected], len(selected)
