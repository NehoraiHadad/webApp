"""Durable delivery of verified firmware observations to IT Advisor.

Only the automation worker makes outbound calls. HTTP retries enqueue work for
that same worker, so firmware changes and DCIM publication cannot race.
"""

import json
import time

from flask import Blueprint, current_app, g, jsonify
from werkzeug.exceptions import Conflict, NotFound

from .asset_registry import observe
from .auth import transport
from .db import get_db
from .security import allowed, permissions_for, require_integration_write

firmware_sync = Blueprint("firmware_sync", __name__, url_prefix="/api/automations")
MESSAGES = {
    "disabled": "סנכרון גרסת הקושחה לא הופעל עבור משימה זו",
    "pending": "העדכון ממתין לסנכרון",
    "syncing": "מתבצע עדכון ב־DCIM",
    "synced": "גרסת הקושחה אומתה ב־DCIM",
    "failed": "העדכון לא אומת. יש לבדוק את החיבור וההגדרות",
    "conflict": "יש לבדוק את זהות הנכס, המיפוי והגרסה הרשומה לפני ניסיון נוסף",
    "superseded": "גרסה חדשה יותר אומתה עבור רכיב זה",
}
MAX_ATTEMPTS = 3


def property_for(component):
    config = current_app.config
    if not component:
        return config["DCIM_FIRMWARE_PROPERTY"]
    mapping = config["DCIM_DELL_FIRMWARE_PROPERTIES"]
    if isinstance(mapping, dict):
        return mapping.get(component)


def enabled(owner):
    account = current_app.config["ACCOUNTS"].get(owner)
    return (
        current_app.config["DCIM_WRITE_ENABLED"] is True
        and account is not None
        and "dcim.asset_write" in permissions_for(account)
    )


def audit(db, job, state, actor=None):
    # A delivery event is independent of the hardware worker's terminal phase.
    db.execute(
        """INSERT INTO automation_events(instance_id,attempt,phase,message,actor,created_at)
        SELECT instance_id,attempt,?,?,?,? FROM automations WHERE instance_id=?""",
        ("dcim_" + state, MESSAGES[state], actor, int(time.time()), job),
    )


def enqueue_sync(db, row):
    """Called in the completion transaction, after the final hardware readback."""
    plan = json.loads(row["plan_json"])
    component = plan["component"] if row["automation_type"] == "dell_upgrade" else ""
    serial = plan["serial"].strip()
    job = row["instance_id"]
    now = int(time.time())
    previous = db.execute(
        """UPDATE firmware_sync SET status='superseded', updated_at=?
           WHERE serial=? AND component=? AND instance_id<>?
             AND status IN ('pending','syncing','failed','conflict')
           RETURNING instance_id""",
        (now, serial, component, job),
    ).fetchall()
    for old in previous:
        audit(db, old["instance_id"], "superseded")
    name = property_for(component)
    if (
        not isinstance(name, str)
        or not name.strip()
        or not transport().base
        or not enabled(row["user_id"])
    ):
        return
    db.execute(
        """INSERT INTO firmware_sync
           (instance_id,serial,component,property_name,destination,source_version,version,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (
            job,
            serial,
            component,
            name,
            transport().base,
            plan["source_version"],
            plan["steps"][-1]["version"],
            now,
        ),
    )
    audit(db, job, "pending")


def sync_status(job):
    row = (
        get_db()
        .execute(
            "SELECT status,attempts,asset_id FROM firmware_sync WHERE instance_id=?",
            (job,),
        )
        .fetchone()
    )
    return describe_sync(**dict(row)) if row else describe_sync()


def describe_sync(status=None, attempts=None, asset_id=None):
    status = status or "disabled"
    return {
        "status": status,
        "message": MESSAGES[status],
        "asset_id": asset_id,
        "attempts": attempts or 0,
        "can_retry": status in {"failed", "conflict"}
        and allowed("dcim.asset_write")
        and current_app.config["DCIM_WRITE_ENABLED"] is True,
    }


@firmware_sync.post("/<job>/dcim/retry")
def retry(job):
    require_integration_write("dcim")
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        owner = db.execute(
            "SELECT user_id FROM automations WHERE instance_id=?", (job,)
        ).fetchone()
        if not owner or owner["user_id"] != g.username:
            raise NotFound("המשימה לא נמצאה")
        if not sync_status(job)["can_retry"]:
            raise Conflict("המשימה אינה זמינה לסנכרון חוזר")
        db.execute(
            """UPDATE firmware_sync SET status='pending',next_attempt=0,updated_at=?
               WHERE instance_id=?""",
            (int(time.time()), job),
        )
        audit(db, job, "pending", g.username)
    return jsonify(sync_status(job)), 202


def process_due_sync():
    """The exclusive worker can reclaim a delivery interrupted by its last exit."""
    if current_app.config["DCIM_WRITE_ENABLED"] is not True:
        return False
    row = (
        get_db()
        .execute(
            """SELECT instance_id FROM firmware_sync
           WHERE status IN ('pending','syncing') AND next_attempt<=?
           ORDER BY next_attempt,updated_at LIMIT 1""",
            (int(time.time()),),
        )
        .fetchone()
    )
    if row is None:
        return False
    process_sync(row["instance_id"])
    return True


def process_sync(job):
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT f.*,a.user_id FROM firmware_sync f JOIN automations a USING(instance_id)
               WHERE f.instance_id=? AND a.status='completed'
                 AND f.status IN ('pending','syncing') AND f.next_attempt<=?""",
            (job, int(time.time())),
        ).fetchone()
        if not row:
            return
        db.execute(
            """UPDATE firmware_sync SET status='syncing', attempts=attempts+1, updated_at=?
               WHERE instance_id=?""",
            (int(time.time()), job),
        )
        audit(db, job, "syncing")

    state, asset_id, next_attempt = deliver(row)
    with db:
        db.execute(
            """UPDATE firmware_sync SET status=?,asset_id=COALESCE(?,asset_id),next_attempt=?,updated_at=?
               WHERE instance_id=?""",
            (state, asset_id, next_attempt, int(time.time()), job),
        )
        if state == "synced":
            observe(db, row["serial"], "dcim", dcim_id=asset_id)
        audit(db, job, state)


def deliver(row):
    from .modules.ita_write import FirmwareConflict, sync_firmware

    if (
        not enabled(row["user_id"])
        or row["destination"] != transport().base
        or row["property_name"] != property_for(row["component"])
    ):
        return "conflict", None, 0

    def identity_conflict(db, asset_id):
        # Check both directions, including an ID previously pinned by a retry.
        return db.execute(
            """SELECT 1 FROM assets
               WHERE (serial=:serial AND (status!='active' OR dcim_id<>:id))
                  OR (dcim_id=:id AND serial<>:serial) LIMIT 1""",
            {"serial": row["serial"], "id": asset_id},
        ).fetchone()

    if identity_conflict(get_db(), row["asset_id"]):
        return "conflict", None, 0

    def bind_asset(asset_id):
        # Persist the verified ID before PATCH, including when its response is lost.
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if identity_conflict(db, asset_id):
                raise FirmwareConflict("DCIM ID disagrees with the hardware registry")
            db.execute(
                "UPDATE firmware_sync SET asset_id=? WHERE instance_id=?",
                (asset_id, row["instance_id"]),
            )

    try:
        asset = sync_firmware(
            row["serial"],
            row["version"],
            expected_version=row["source_version"],
            property_name=row["property_name"],
            asset_id=row["asset_id"],
            bind_asset=bind_asset,
        )
        return "synced", asset, 0
    except FirmwareConflict:
        return "conflict", None, 0
    except Exception as exc:
        current_app.logger.warning(
            "DCIM delivery failed for %s (%s)", row["instance_id"], type(exc).__name__
        )
        attempts = row["attempts"] + 1
        if attempts >= MAX_ATTEMPTS:
            return "failed", None, 0
        return "pending", None, int(time.time()) + 30 * 2 ** (attempts - 1)
