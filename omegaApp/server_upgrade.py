import json

from flask import current_app

from .asset_registry import observe
from .automation_journal import record_event
from .db import get_db
from .firmware_sync import enqueue_sync, process_sync
from .modules import dell_update
from .modules.firmware import (
    RecoveryRequired,
    ReviewRequired,
    StopRequested,
    provider_for,
)
from .modules.update_firmware_server import UCSFirmwareUpgrader


def firmware_updates(row, provider):
    if provider == "dell":
        return dell_update.upgrade_firmware(row)
    config = current_app.config
    upgrader = UCSFirmwareUpgrader(
        config["IP_CENTRAL"],
        config["USER_NAME_CENTRAL"],
        config["PASSWORD_CENTRAL"],
    )
    return upgrader.upgrade_firmware(row)


class ServerUpgrade:
    def __init__(self, instance_id):
        self.instance_id = instance_id

    async def run(self, instance_id):
        db = get_db()
        row = db.execute(
            "SELECT * FROM automations WHERE instance_id=?", (instance_id,)
        ).fetchone()
        provider = provider_for(row["automation_type"])
        try:
            async for update in firmware_updates(row, provider):
                with db:
                    db.execute(
                        """UPDATE automations SET progress=COALESCE(?,progress),
                                  message=COALESCE(?,message) WHERE instance_id=?""",
                        (update.get("progress"), update.get("message"), instance_id),
                    )
            verified = db.execute(
                """SELECT 1 FROM automation_events
                WHERE instance_id=? AND attempt=? AND phase='verified' LIMIT 1""",
                (instance_id, row["attempt"]),
            ).fetchone()
            if not verified:
                raise RecoveryRequired("Missing final hardware verification")
            status, message = "completed", "Firmware and hardware verified"
        except ReviewRequired as exc:
            status, message = "review_required", str(exc)
        except StopRequested:
            status, message = (
                "stopped",
                "Stopped before dispatching the next firmware change",
            )
        except RecoveryRequired as exc:
            status, message = "recovery_required", str(exc)
        except Exception:  # noqa: BLE001 - classify unknown SDK errors by dispatch phase
            current_app.logger.warning(
                "%s session failed for job %s", provider, instance_id
            )
            attempted_write = db.execute(
                """SELECT 1 FROM automation_events WHERE instance_id=? AND attempt=?
                AND phase GLOB '*_intent' LIMIT 1""",
                (instance_id, row["attempt"]),
            ).fetchone()
            if attempted_write:
                status, message = (
                    "recovery_required",
                    "Inspect hardware and pending changes after interrupted operation",
                )
            else:
                status, message = (
                    "review_required",
                    "Session failed before the approved plan could be verified",
                )
        with db:
            db.execute(
                """UPDATE automations SET status=?,message=?,error=?,
                          progress=CASE WHEN ?='completed' THEN 101 ELSE progress END WHERE instance_id=?""",
                (
                    status,
                    message,
                    message if status in {"failed", "recovery_required"} else "",
                    status,
                    instance_id,
                ),
            )
            record_event(db, instance_id, status, message)
            if status == "completed":
                plan = json.loads(row["plan_json"])
                observe(
                    db,
                    plan["serial"],
                    provider,
                    model=plan.get("model"),
                    ucs_dn=plan.get("server_dn") if provider == "ucs" else None,
                    dell_tag=plan["serial"] if provider == "dell" else None,
                )
                enqueue_sync(db, row)
            if status == "review_required":
                db.execute(
                    "UPDATE automations SET plan_fingerprint=NULL,approved_by=NULL WHERE instance_id=?",
                    (instance_id,),
                )
        if status == "completed":
            try:
                process_sync(instance_id)
            except Exception:  # noqa: BLE001 - delivery is retried by the outbox worker
                # A sync outage must never requeue a verified hardware change.
                current_app.logger.warning("DCIM sync interrupted for %s", instance_id)
