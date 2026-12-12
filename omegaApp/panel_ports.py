"""Atomic port reservations and retryable DCIM delivery."""

import hashlib
import json
import re
import time
from itertools import pairwise
from uuid import UUID

import click
import requests
from filelock import FileLock, Timeout
from flask import current_app
from flask.cli import with_appcontext
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.exceptions import BadRequest, Conflict, NotFound

from .auth import transport
from .db import get_db
from .modules.panel_networkX import neighbor_racks
from .security import integration_write_allowed
from .worker_status import heartbeat


def panel_destination(destination, name):
    """Some older IT Advisor sites encode the destination only in the name."""
    if destination:
        return destination
    parts = re.split(r"\s+to\s+", name or "", maxsplit=1, flags=re.IGNORECASE)
    return parts[1] if len(parts) > 1 else ""


def port_counts(value, destinations):
    names = [s.strip() for s in (destinations or "").split(",") if s.strip()]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate panel destinations")
    if not names:
        return {}
    text = str(value if value is not None else "").strip()
    if ":" not in text:
        if len(names) != 1 or not text.isdecimal():
            raise ValueError("Unknown allocation per destination")
        return {names[0]: int(text)}
    counts = {}
    for pair in text.split(","):
        name, count = (part.strip() for part in pair.rsplit(":", 1))
        if name not in names:
            continue  # Retired destination recorded in a legacy count field.
        if name in counts or not count.isdecimal():
            raise ValueError("Invalid destination count")
        counts[name] = int(count)
    if set(names) != counts.keys():
        raise ValueError("Incomplete destination counts")
    return counts


def port_measurement(row):
    try:
        counts = port_counts(row["how_many_ports_remain"], row["destination"])
    except (ValueError, TypeError, AttributeError):
        return {}, "invalid" if row["how_many_ports_remain"] else "missing"
    if not counts:
        return {}, "missing"
    cap = row["capacity"]
    if cap is not None and sum(counts.values()) > cap:
        return {}, "invalid"
    return counts, "measured" if cap is not None else "capacity_unknown"


def route_signature(steps):
    return [[s["panelId"], s["destination"], s.get("routeRevision")] for s in steps]


def route_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="omega-panel-route-v1")


def validate_continuity(chain):
    if len(chain) < 2:
        return
    rooms = {row["room"] for row, _ in chain}
    interfaces = {(row["interface"] or "").split("-")[0].upper() for row, _ in chain}
    if (
        len(rooms) != 1
        or not all(rooms)
        or len(interfaces) != 1
        or interfaces.isdisjoint({"MM", "SM", "RJ"})
    ):
        raise Conflict("Route panels have incompatible rooms or interfaces")
    colours = {"RED", "BLACK"}
    for row, _ in chain:
        if row["classification"]:
            colours.intersection_update(row["classification"].upper().split("+"))
    if not colours:
        raise Conflict("Route panels have incompatible classifications")
    for (_, dest), (next_row, _) in pairwise(chain):
        if next_row["rack"] not in dict(neighbor_racks(dest)):
            raise Conflict("Route panels are no longer connected")


def route_revision(row):
    fields = ("room", "rack", "U", "interface", "classification", "destination")
    return hashlib.sha256(json.dumps([row[k] for k in fields]).encode()).hexdigest()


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
    revisions = {
        step["panelId"]: step["routeRevision"]
        for step in steps
        if "routeRevision" in step
    }
    keys = [(s["panelId"], s["destination"]) for s in steps]
    if len({panel_id for panel_id, _ in keys}) != len(keys):
        raise BadRequest("A route cannot use the same physical panel twice")
    payload = json.dumps({"steps": keys, "count": count})
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT owner,payload FROM reservations WHERE request_id=?", (request_id,)
        ).fetchone()
        if old:
            legacy_payload = json.dumps([sorted(keys), count])
            if old["owner"] != owner or old["payload"] not in (payload, legacy_payload):
                raise Conflict("Reservation identifier already used")
            return
        if token := steps[0].get("routeToken"):
            if not isinstance(token, str):
                raise BadRequest("Invalid route token")
            try:
                verified = route_signer().loads(token, max_age=600)
            except BadSignature:
                raise Conflict("Route expired; search again")
            if verified != route_signature(steps):
                raise Conflict("Route no longer matches the search result")
        chain = []
        for panel_id, destination in keys:
            row = db.execute(
                """SELECT panels.*, panel_sync.state AS sync_state
                   FROM panels LEFT JOIN panel_sync ON panel_sync.panel_id=panels.dcim_id
                   WHERE panels.dcim_id=?""",
                (panel_id,),
            ).fetchone()
            if row is None:
                raise NotFound("Panel no longer exists")
            chain.append((row, destination))
            if panel_id in revisions and revisions[panel_id] != route_revision(row):
                raise Conflict("פרטי הפאנל השתנו. יש לחפש מסלול מחדש")
        validate_continuity(chain)
        for row, destination in chain:
            panel_id = row["dcim_id"]
            counts, _ = port_measurement(row)
            if (
                str(row["status"]).lower() not in {"1", "true"}
                or row["inventory_missing"]
                or row["sync_state"] in ("conflict", "terminal")
                or counts.get(destination, 0) < count
            ):
                raise Conflict("המסלול השתנה או שאין מספיק פורטים פנויים")
            counts[destination] -= count
            value = ", ".join(f"{key}: {amount}" for key, amount in counts.items())
            db.execute(
                "UPDATE panels SET how_many_ports_remain=?,date_updated=CURRENT_TIMESTAMP WHERE dcim_id=?",
                (value, panel_id),
            )
            queue_changes(db, panel_id, {"how_many_ports_remain": value}, row)
        db.execute(
            "INSERT INTO reservations VALUES (?,?,?)", (request_id, owner, payload)
        )


def queue_changes(db, panel_id, changes, original):
    previous = db.execute(
        "SELECT changes,expected FROM panel_sync WHERE panel_id=?", (panel_id,)
    ).fetchone()
    merged = json.loads(previous["changes"]) if previous else {}
    expected = json.loads(previous["expected"]) if previous else {}
    for field in changes:
        if field not in merged:
            expected.setdefault(field, original[field])
    if "how_many_ports_remain" in changes:
        expected.setdefault("destination", original["destination"])
    merged.update(changes)
    db.execute(
        """INSERT INTO panel_sync(panel_id,changes,expected,state) VALUES (?,?,?,?)
        ON CONFLICT(panel_id) DO UPDATE SET changes=excluded.changes,expected=excluded.expected""",
        (
            panel_id,
            json.dumps(merged, sort_keys=True),
            json.dumps(expected, sort_keys=True),
            "pending" if integration_write_allowed("dcim") else "paused",
        ),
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


class RemoteConflict(ValueError):
    """The remote field changed after the local edit."""


def comparable(field, value):
    text = str(value if value is not None else "").strip()
    if field == "status" and text.lower() in {"true", "false", "1", "0"}:
        return text.lower() in {"true", "1"}
    return text


def read_asset(panel_id):
    response = transport().asset(panel_id)
    remote = response.json()
    if not isinstance(remote, dict) or remote.get("id") != panel_id:
        raise ValueError("Invalid panel detail")
    if remote.get("type", "patch-panel") != "patch-panel":
        raise RemoteConflict()
    props = remote.get("customProperties", {})
    if not isinstance(props, dict) or not isinstance(remote.get("name") or "", str):
        raise ValueError("Invalid custom properties")
    fields = {
        name: value.get("value") if isinstance(value, dict) else value
        for name, value in props.items()
    }
    fields["name"] = remote.get("name")
    fields["destination"] = panel_destination(fields.get("destination"), fields["name"])
    return fields, response.headers.get("ETag")


def check_destination(fields, desired, expected):
    if (
        "how_many_ports_remain" in desired
        and "destination" not in desired
        and "destination" in expected
        and comparable("destination", fields["destination"])
        != comparable("destination", expected["destination"])
    ):
        raise RemoteConflict()


def sync_asset(panel_id, desired, expected):
    fields, etag = read_asset(panel_id)
    check_destination(fields, desired, expected)
    delta = {}
    for field, value in desired.items():
        current = fields.get(field)
        if comparable(field, current) == comparable(field, value):
            continue
        if field not in expected or comparable(field, current) != comparable(
            field, expected[field]
        ):
            raise RemoteConflict()
        delta[field] = value
    if delta:
        options = {"headers": {"If-Match": etag}} if etag else {}
        transport().asset(panel_id, "PATCH", json=patch_operations(delta), **options)
        observed, _ = read_asset(panel_id)
        check_destination(observed, desired, expected)
        if any(
            comparable(key, observed.get(key)) != comparable(key, value)
            for key, value in desired.items()
        ):
            raise ValueError("IT Advisor has not confirmed the panel edit")


def acknowledge(db, panel_id, sent):
    with db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute(
            "SELECT changes,expected FROM panel_sync WHERE panel_id=?", (panel_id,)
        ).fetchone()
        if latest is None:
            return True
        changes, expected = map(json.loads, latest)
        for field, value in sent.items():
            if changes.get(field) == value:
                changes.pop(field, None)
                expected.pop(field, None)
            elif field in changes:
                expected[field] = value
        if not changes:
            db.execute("DELETE FROM panel_sync WHERE panel_id=?", (panel_id,))
            return True
        if "how_many_ports_remain" in changes and "destination" in sent:
            expected["destination"] = sent["destination"]
        if "how_many_ports_remain" not in changes and "destination" not in changes:
            expected.pop("destination", None)
        db.execute(
            """UPDATE panel_sync SET changes=?,expected=?,state='pending',attempts=0,
                      next_attempt_at=0,last_error=NULL WHERE panel_id=?""",
            (
                json.dumps(changes, sort_keys=True),
                json.dumps(expected, sort_keys=True),
                panel_id,
            ),
        )
        return False


def deliver(panel_id, *, retry_blocked=False):
    db = get_db()
    slot = hashlib.sha256(panel_id.encode()).hexdigest()[:2]
    try:
        with FileLock(f"{current_app.config['DATABASE']}.panel-{slot}.lock", timeout=0):
            row = db.execute(
                """SELECT panel_sync.*,panels.inventory_missing
                   FROM panel_sync LEFT JOIN panels ON dcim_id=panel_id
                   WHERE panel_id=?""",
                (panel_id,),
            ).fetchone()
            if not row:
                return True
            if row["inventory_missing"] != 0:
                return False
            if row["state"] in ("conflict", "terminal") and not retry_blocked:
                return False
            state, reason = "paused", "writes_disabled"
            if integration_write_allowed("dcim"):
                desired = json.loads(row["changes"])
                try:
                    sync_asset(panel_id, desired, json.loads(row["expected"]))
                except RemoteConflict:
                    state, reason = "conflict", "remote_value_changed"
                except requests.HTTPError as error:
                    code = (
                        error.response.status_code if error.response is not None else 0
                    )
                    state = (
                        "conflict"
                        if code in (409, 412)
                        else "terminal"
                        if code in (400, 403, 404, 405, 422)
                        else "pending"
                    )
                    reason = f"http_{code}"
                except (ValueError, requests.RequestException):
                    state, reason = "pending", "connection_or_response_failed"
                else:
                    return acknowledge(db, panel_id, desired)
            delay = min(3600, 15 * 2 ** min(row["attempts"], 8))
            with db:
                db.execute(
                    """UPDATE panel_sync SET attempts=attempts+1,state=?,last_error=?,
                              next_attempt_at=? WHERE panel_id=? AND changes=?""",
                    (state, reason, int(time.time()) + delay, panel_id, row["changes"]),
                )
            return False
    except Timeout:
        return False


@click.command("sync-panel-ports")
@click.option(
    "--retry-panel",
    metavar="ID",
    help="Recheck one panel after resolving a conflict or rejection in IT Advisor.",
)
@click.option("--watch", is_flag=True, help="Continuously process due updates.")
@click.option("--interval", type=click.IntRange(1, 3600), default=30, show_default=True)
@with_appcontext
def sync_ports(watch, interval, retry_panel):
    """Deliver pending edits. Keep conflicts available for operator review."""
    db = get_db()
    if retry_panel:
        if not db.execute(
            "SELECT 1 FROM panel_sync WHERE panel_id=?", (retry_panel,)
        ).fetchone():
            raise click.ClickException("No queued update for this panel")
        if not deliver(retry_panel, retry_blocked=True):
            raise click.ClickException(
                "Panel update remains pending. Review synchronization status."
            )
        return
    while True:
        heartbeat("panel_sync")
        rows = db.execute(
            """SELECT panel_id FROM panel_sync WHERE state IN ('pending','paused')
                             AND next_attempt_at<=? ORDER BY next_attempt_at,panel_id""",
            (int(time.time()),),
        ).fetchall()
        for row in rows:
            deliver(row[0])
        if not watch:
            remaining = db.execute("SELECT count(*) FROM panel_sync").fetchone()[0]
            if remaining:
                raise click.ClickException(f"{remaining} panel updates still pending")
            return
        time.sleep(interval)
