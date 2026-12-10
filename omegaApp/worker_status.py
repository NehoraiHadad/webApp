"""Publish a bounded heartbeat for managed worker processes."""

import time

from flask import g

from .db import get_db


def heartbeat(worker, minimum_seconds=10):
    now = time.monotonic()
    times = g.setdefault("worker_heartbeats", {})
    if worker in times and now - times[worker] < minimum_seconds:
        return
    db = get_db()
    with db:
        db.execute(
            """INSERT INTO worker_heartbeats(worker,last_seen_at) VALUES (?,?)
               ON CONFLICT(worker) DO UPDATE SET last_seen_at=excluded.last_seen_at""",
            (worker, int(time.time())),
        )
    times[worker] = now
