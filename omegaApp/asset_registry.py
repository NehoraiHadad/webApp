"""Persistent hardware identity. Only a validated serial can create an asset."""

import json
import re
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

from flask import Blueprint, abort, jsonify, request

from .db import get_db

asset_registry = Blueprint("asset_registry", __name__)
PLACEHOLDERS = {
    "unknown",
    "na",
    "n/a",
    "none",
    "null",
    "undefined",
    "not available",
    "not specified",
    "system serial number",
    "to be filled by o.e.m.",
    "default string",
}
IDENTIFIERS = ("dcim_id", "ucs_dn", "dell_tag")
FIELDS = ("hostname", "mgmt_ip", "location", "vendor", "model", *IDENTIFIERS)


def migrate(db, schema):
    from .migrations.upgrade import apply_statements

    apply_statements(
        db,
        """
        CREATE TABLE IF NOT EXISTS assets (
            asset_id TEXT PRIMARY KEY NOT NULL,
            serial TEXT NOT NULL UNIQUE COLLATE NOCASE,
            hostname TEXT, mgmt_ip TEXT, location TEXT, vendor TEXT, model TEXT,
            dcim_id TEXT UNIQUE, ucs_dn TEXT UNIQUE, dell_tag TEXT UNIQUE COLLATE NOCASE,
            status TEXT NOT NULL CHECK(status IN ('active','missing','conflict')),
            conflict_reason TEXT,
            inventory_seen INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS asset_history (
            id INTEGER PRIMARY KEY,
            asset_id TEXT NOT NULL REFERENCES assets(asset_id),
            source TEXT NOT NULL, observed_at TEXT NOT NULL, changes TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_asset_history ON asset_history(asset_id,id DESC);
        CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status,serial);
    """,
    )


@contextmanager
def observation_session():
    """Participate in a surrounding job transaction if one is already active."""
    db = get_db()
    if db.in_transaction:
        yield db
    else:
        with db:
            yield db


def valid_serial(value):
    serial = value.strip() if isinstance(value, str) else ""
    return bool(
        re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/ -]{0,159}", serial)
        and serial.lower() not in PLACEHOLDERS
        and serial.strip("0")
    )


def _text(value):
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        return str(value).strip() or None
    return None


def _decode(row):
    asset = dict(row)
    asset["location"] = json.loads(asset["location"] or "{}")
    return asset


def _apply(db, asset, source, facts, now):
    changes = {
        key: {"old": asset.get(key), "new": value}
        for key, value in facts.items()
        if asset.get(key) != value
    }
    if not changes:
        return
    # Keys are restricted to internal column names by observe() and reconcile().
    values = {key: facts[key] for key in changes}
    if "location" in values:
        values["location"] = json.dumps(
            values["location"], sort_keys=True, ensure_ascii=False
        )
    columns = ", ".join(f"{key}=?" for key in values)
    db.execute(
        f"UPDATE assets SET {columns}, updated_at=? WHERE asset_id=?",
        (*values.values(), now, asset["asset_id"]),
    )
    db.execute(
        "INSERT INTO asset_history(asset_id,source,observed_at,changes) VALUES (?,?,?,?)",
        (asset["asset_id"], source, now, json.dumps(changes, ensure_ascii=False)),
    )


def observe(
    db,
    serial,
    source,
    *,
    mgmt_ip=None,
    hostname=None,
    location=None,
    dcim_id=None,
    ucs_dn=None,
    dell_tag=None,
    model=None,
    vendor=None,
    inventory_conflict=False,
):
    """Record verified facts within the caller's transaction, never join on IP or name."""
    if not valid_serial(serial):
        return None
    serial = serial.strip().upper()
    now = datetime.now(UTC).isoformat()
    cursor = db.execute(
        """INSERT INTO assets(asset_id,serial,status,created_at,updated_at)
           VALUES (?,?,'active',?,?) ON CONFLICT(serial) DO NOTHING""",
        (str(uuid4()), serial, now, now),
    )
    asset = _decode(
        db.execute("SELECT * FROM assets WHERE serial=?", (serial,)).fetchone()
    )
    if cursor.rowcount:
        # Record creation even for an asset first identified by its serial alone.
        asset["serial"] = None
    facts = {"serial": serial}
    if source == "inventory":
        facts["inventory_seen"] = 1
        if asset["conflict_reason"] in (None, "inventory"):
            facts["status"] = "conflict" if inventory_conflict else "active"
            facts["conflict_reason"] = "inventory" if inventory_conflict else None
    if not inventory_conflict:
        fields = {
            "mgmt_ip": mgmt_ip,
            "hostname": hostname,
            "vendor": vendor,
            "model": model,
            "dcim_id": dcim_id,
            "ucs_dn": ucs_dn,
            "dell_tag": dell_tag,
        }
        for key, raw in fields.items():
            value = _text(raw)
            if not value:
                continue
            if key in IDENTIFIERS:
                if key == "dell_tag":
                    value = value.upper()
                other = db.execute(
                    f"SELECT * FROM assets WHERE {key}=? AND asset_id<>?",
                    (value, asset["asset_id"]),
                ).fetchone()
                if (
                    other
                    or (asset[key] and asset[key] != value)
                    or (key == "dell_tag" and serial != value)
                ):
                    conflict = {"status": "conflict", "conflict_reason": key}
                    facts.update(conflict)
                    if other:
                        _apply(db, _decode(other), source, conflict, now)
                    continue
            # Local inventory owns names and addresses once observed. Remote aliases
            # must not churn them each time an operator opens the same device.
            elif source != "inventory" and asset["inventory_seen"] and asset[key]:
                continue
            facts[key] = value
        if (
            isinstance(location, dict)
            and location
            and (source == "inventory" or not asset["location"])
        ):
            facts["location"] = {
                k: _text(location[k])
                for k in ("data_center", "room", "row", "rack", "u")
                if _text(location.get(k))
            }
    _apply(db, asset, source, facts, now)
    return asset["asset_id"]


def observe_dcim(db, asset_id, detail, *, expected=None):
    if not asset_id:
        return None
    serials = {
        detail[key].strip().upper()
        for key in ("serial_number", "serialNumber", "serial")
        if isinstance(detail.get(key), str) and detail[key].strip()
    }
    if len(serials) != 1 or (expected and str(expected).strip().upper() not in serials):
        return None
    return observe(
        db,
        serials.pop(),
        "dcim",
        dcim_id=asset_id,
        hostname=detail.get("name"),
        vendor=detail.get("manufacturer"),
        model=detail.get("modelName") or detail.get("model"),
        location={
            "rack": detail["rack"].get("name")
            if isinstance(detail.get("rack"), dict)
            else None,
            "room": detail["parent"].get("name")
            if isinstance(detail.get("parent"), dict)
            else None,
            "row": detail.get("row"),
        },
    )


def reconcile(db, rows, *, complete):
    """Capture one full inventory atomically. Partial input cannot retire unseen assets."""
    counts = Counter(
        row["serial"].strip().upper() for row in rows if valid_serial(row.get("serial"))
    )
    if len(counts) != len(rows):
        complete = False
    for row in rows:
        if not valid_serial(row.get("serial")):
            continue
        serial = row["serial"].strip().upper()
        duplicate = bool(row.get("duplicate_sources")) or counts[serial] > 1
        if duplicate:
            complete = False
            row.setdefault(
                "duplicate_sources", [{"file": row["source"], "row": row["mgmt_ip"]}]
            )
        row["asset_id"] = observe(
            db,
            serial,
            "inventory",
            inventory_conflict=duplicate,
            **{key: row.get(key) for key in FIELDS},
        )
    if complete:
        now = datetime.now(UTC).isoformat()
        for asset in db.execute(
            "SELECT * FROM assets WHERE inventory_seen=1 AND status='active'"
        ):
            if asset["serial"] not in counts:
                _apply(db, _decode(asset), "inventory", {"status": "missing"}, now)


def lookup(db, serial_or_id):
    key = str(serial_or_id).strip()
    row = db.execute("SELECT * FROM assets WHERE asset_id=?", (key,)).fetchone()
    if row is None:
        row = db.execute("SELECT * FROM assets WHERE serial=?", (key,)).fetchone()
    if row is None:
        return None
    asset = _decode(row)
    asset["history"] = [
        {
            **dict(item),
            "changes": {
                field: value
                for field, value in json.loads(item["changes"]).items()
                if field != "inventory_seen"
            },
        }
        for item in db.execute(
            """SELECT source, observed_at, changes FROM asset_history
               WHERE asset_id=? ORDER BY id DESC LIMIT 100""",
            (asset["asset_id"],),
        )
    ]
    return asset


def _filter(query):
    value = query.strip()
    if not value:
        return "", ()
    keys = ("asset_id", "serial", *FIELDS)
    where = " OR ".join(f"instr(lower({key}), lower(?))" for key in keys)
    return " WHERE " + where, (value,) * len(keys)


def search(db, query="", limit=100, offset=0):
    where, args = _filter(query)
    return [
        _decode(row)
        for row in db.execute(
            "SELECT * FROM assets" + where + " ORDER BY serial LIMIT ? OFFSET ?",
            (*args, limit, offset),
        )
    ]


def refresh_inventory():
    from .modules.server_dashboard import get_server_manager

    return get_server_manager().snapshot()[1]


@asset_registry.get("/api/assets")
def list_assets():
    query = request.args.get("q", "")
    try:
        limit = int(request.args.get("limit", 100))
        offset = int(request.args.get("offset", 0))
    except ValueError:
        abort(400)
    if not 1 <= limit <= 250 or offset < 0 or offset > 2**63 - 1 or len(query) > 256:
        abort(400)
    metadata = refresh_inventory()
    db = get_db()
    where, args = _filter(query)
    total = db.execute("SELECT count(*) FROM assets" + where, args).fetchone()[0]
    return jsonify(
        assets=search(db, query, limit, offset),
        total=total,
        inventory_status=metadata["status"],
    )


@asset_registry.get("/api/assets/<path:key>")
def get_asset(key):
    refresh_inventory()
    asset = lookup(get_db(), key)
    if not asset:
        abort(404)
    return jsonify(asset)
