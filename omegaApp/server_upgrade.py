from flask import current_app

from .automation_journal import record_event
from .db import get_db
from .modules.ucs_plan import ReviewRequired
from .modules.update_firmware_server import (
    RecoveryRequired,
    StopRequested,
    UCSFirmwareUpgrader,
)


class ServerUpgrade:
    def __init__(self, instance_id):
        self.instance_id = instance_id

    async def run(self, instance_id):
        db = get_db()
        row = db.execute(
            "SELECT * FROM automations WHERE instance_id=?", (instance_id,)
        ).fetchone()
        config = current_app.config
        try:
            upgrader = UCSFirmwareUpgrader(
                config["IP_CENTRAL"],
                config["USER_NAME_CENTRAL"],
                config["PASSWORD_CENTRAL"],
            )
            async for update in upgrader.upgrade_firmware(row):
                with db:
                    db.execute(
                        """UPDATE automations SET progress=COALESCE(?,progress),
                                  message=COALESCE(?,message) WHERE instance_id=?""",
                        (update.get("progress"), update.get("message"), instance_id),
                    )
            status, message = "completed", "Firmware and template verified"
        except ReviewRequired as exc:
            status, message = "review_required", str(exc)
        except StopRequested:
            status, message = (
                "stopped",
                "Stopped before dispatching the next firmware change",
            )
        except RecoveryRequired as exc:
            status, message = "recovery_required", str(exc)
        except Exception:
            current_app.logger.warning("UCS session failed for job %s", instance_id)
            attempted_write = db.execute(
                """SELECT 1 FROM automation_events WHERE instance_id=? AND attempt=?
                AND phase GLOB '*_intent' LIMIT 1""",
                (instance_id, row["attempt"]),
            ).fetchone()
            if attempted_write:
                status, message = (
                    "recovery_required",
                    "Inspect hardware and profile after interrupted UCS operation",
                )
            else:
                status, message = (
                    "review_required",
                    "UCS session failed before the approved plan could be verified",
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
            if status == "review_required":
                db.execute(
                    "UPDATE automations SET plan_fingerprint=NULL,approved_by=NULL WHERE instance_id=?",
                    (instance_id,),
                )
