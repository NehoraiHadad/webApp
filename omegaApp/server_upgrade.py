from flask import current_app

from .db import get_db
from .modules.update_firmware_server import (
    UCSFirmwareUpgrader,
    StopRequested,
    RecoveryRequired,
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
        except StopRequested:
            status, message = (
                "stopped",
                "Stopped before dispatching the next firmware change",
            )
        except RecoveryRequired as exc:
            status, message = "recovery_required", str(exc)
        except Exception as exc:
            status, message = "failed", str(exc)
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
