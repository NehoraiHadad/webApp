"""Atomic port reservations and retryable DCIM delivery."""

import hashlib
import json
import requests
from flask import current_app
from filelock import FileLock, Timeout
from uuid import UUID

import click
from flask.cli import with_appcontext
from werkzeug.exceptions import BadRequest, Conflict, NotFound
from .auth import transport
from .db import get_db


def port_counts(value, destinations):
    names = [s.strip() for s in (destinations or "").split(",") if s.strip()]
    text = str(value or "0").strip()
    if ":" not in text:
        return {name: int(text) for name in names}
    counts = {}
    for pair in text.split(","):
        name, count = pair.rsplit(":", 1)
        counts[name.strip()] = int(count)
    return counts


def reserve(owner, request_id, steps, count):
    try:
        UUID(request_id)
    except (TypeError, ValueError, AttributeError):
        raise BadRequest("Invalid reservation identifier")
    if (
        type(count) is not int
        or count < 1
        or not isinstance(steps, list)
        or not 1 <= len(steps) <= 10
    ):
        raise BadRequest("Invalid reservation")
    if any(
        not isinstance(s, dict)
        or not all(
            isinstance(s.get(k), str) and s[k] for k in ("panelId", "destination")
        )
        for s in steps
    ):
        raise BadRequest("Invalid panel or destination")
    keys = sorted({(s["panelId"], s["destination"]) for s in steps})
    payload = json.dumps([keys, count])
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT owner,payload FROM reservations WHERE request_id=?", (request_id,)
        ).fetchone()
        if old:
            if tuple(old) != (owner, payload):
                raise Conflict("Reservation identifier already used")
            return
        for panel_id, destination in keys:
            row = db.execute(
                "SELECT * FROM panels WHERE dcim_id=?", (panel_id,)
            ).fetchone()
            if row is None:
                raise NotFound("Panel no longer exists")
            counts = port_counts(row["how_many_ports_remain"], row["destination"])
            if (
                str(row["status"]).lower() not in {"1", "true"}
                or counts.get(destination, 0) < count
            ):
                raise Conflict("המסלול השתנה או שאין מספיק פורטים פנויים")
            counts[destination] -= count
            value = ", ".join(f"{key}: {amount}" for key, amount in counts.items())
            db.execute(
                "UPDATE panels SET how_many_ports_remain=?,date_updated=CURRENT_TIMESTAMP WHERE dcim_id=?",
                (value, panel_id),
            )
            queue_changes(db, panel_id, {"how_many_ports_remain": value})
        db.execute(
            "INSERT INTO reservations VALUES (?,?,?)", (request_id, owner, payload)
        )


def queue_changes(db, panel_id, changes):
    previous = db.execute(
        "SELECT changes FROM panel_sync WHERE panel_id=?", (panel_id,)
    ).fetchone()
    merged = json.loads(previous[0]) if previous else {}
    merged.update(changes)
    db.execute(
        "INSERT OR REPLACE INTO panel_sync(panel_id,changes) VALUES (?,?)",
        (panel_id, json.dumps(merged, sort_keys=True)),
    )


def patch_operations(changes):
    return [
        {
            "op": "add",
            "path": "/name" if field == "name" else "/customProperty/" + field,
            "value": str(value),
        }
        for field, value in changes.items()
    ]


def deliver(panel_id):
    db = get_db()
    # Serialize deliveries for this asset without holding a SQLite write transaction during I/O.
    slot = hashlib.sha256(panel_id.encode()).hexdigest()[:2]
    try:
        with FileLock(f"{current_app.config['DATABASE']}.panel-{slot}.lock", timeout=0):
            row = db.execute(
                "SELECT changes FROM panel_sync WHERE panel_id=?", (panel_id,)
            ).fetchone()
            if row:
                transport().asset(
                    panel_id, "PATCH", json=patch_operations(json.loads(row[0]))
                )
                with db:
                    db.execute(
                        "DELETE FROM panel_sync WHERE panel_id=? AND changes=?",
                        (panel_id, row[0]),
                    )
            return not db.execute(
                "SELECT 1 FROM panel_sync WHERE panel_id=?", (panel_id,)
            ).fetchone()
    except (ValueError, Timeout, requests.RequestException):
        return False


@click.command("sync-panel-ports")
@with_appcontext
def sync_ports():
    """Retry pending panel edits and port reservations."""
    pending = (
        get_db().execute("SELECT panel_id FROM panel_sync ORDER BY panel_id").fetchall()
    )
    remaining = [row[0] for row in pending if not deliver(row[0])]
    if remaining:
        raise click.ClickException(f"{len(remaining)} panel updates still pending")
