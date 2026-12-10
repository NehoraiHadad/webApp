"""Persist worker checkpoints and their corresponding audit entries."""

import time

from .db import get_db


def record_event(db, job, phase, message, actor=None):
    now = int(time.time())
    db.execute(
        """INSERT INTO automation_events(instance_id,attempt,phase,message,actor,created_at)
        SELECT instance_id,attempt,?,?,?,? FROM automations WHERE instance_id=?""",
        (phase, message, actor, now, job),
    )
    db.execute(
        "UPDATE automations SET phase=?,heartbeat_at=? WHERE instance_id=?",
        (phase, now, job),
    )


def heartbeat(job):
    with get_db() as db:
        db.execute(
            "UPDATE automations SET heartbeat_at=? WHERE instance_id=?",
            (int(time.time()), job),
        )
