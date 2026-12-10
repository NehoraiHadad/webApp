"""Stage an IT Advisor inventory read before merging the verified snapshot."""

import re
from datetime import datetime, timezone

from flask import current_app
from werkzeug.exceptions import Conflict

from .modules.dcim_client import DCIMClient


def panel_record(item, details):
    if (
        item.get("type", "patch-panel") != "patch-panel"
        or details.get("type", "patch-panel") != "patch-panel"
    ):
        raise ValueError("Unexpected asset type in patch-panel search")
    name = item.get("name") or details.get("name")
    if not isinstance(name, str):
        raise ValueError("Panel detail is missing its name")
    raw = item.get("location") or details.get("location") or ""
    if not isinstance(raw, str):
        raise ValueError("Unexpected panel location")
    location = raw.split("/")
    # Known ITA location layouts have four trailing components: row, rack, U and asset.
    if len(location) >= 6:
        room, rack, unit = location[-5], location[-3], location[-2]
    elif len(location) == 5:
        room, rack, unit = location[1], location[3], location[4]
    else:
        room, rack, unit = None, None, None
    mounted = details.get("rackMounted") or {}
    props = details.get("customProperties") or {}
    if not isinstance(props, dict) or not isinstance(mounted, dict):
        raise ValueError("Invalid panel properties")

    def prop(key):
        value = props.get(key)
        if isinstance(value, dict):
            value = value.get("value")
        if value is not None and not isinstance(value, (str, int, bool)):
            raise ValueError("Invalid panel property value")
        return value

    interface = prop("interface")
    if not interface:
        kind = name.upper()
        interface = next(
            (
                v
                for k, v in (
                    ("RJ", "RJ"),
                    ("COPPER", "RJ"),
                    ("RIT", "RJ"),
                    ("MM", "MM"),
                    ("SM", "SM"),
                )
                if k in kind
            ),
            "",
        )
    dest = prop("destination")
    if not dest:
        parts = re.split(r"\s+to\s+", name, maxsplit=1, flags=re.I)
        dest = parts[1] if len(parts) > 1 else ""
    capacity = prop(current_app.config.get("DCIM_PANEL_CAPACITY_PROPERTY"))
    return {
        "dcim_id": item["id"],
        "name": name,
        "room": room,
        "rack": rack,
        "u": unit,
        "raw_location": raw,
        "size": mounted.get("unitHeight"),
        "status": prop("status"),
        "destination": dest,
        "interface": interface,
        "classification": prop("classification"),
        "how_many_ports_remain": prop("how_many_ports_remain"),
        "capacity": int(capacity)
        if str(capacity).isdecimal() and len(str(capacity)) <= 9
        else None,
    }


def import_panels(db):
    client = DCIMClient()
    scope = current_app.config.get("DCIM_INVENTORY_SCOPE") or ""
    started_version = db.execute(
        "SELECT revision FROM panel_generation WHERE id=1"
    ).fetchone()[0]
    db.execute("DROP TABLE IF EXISTS temp.panel_stage")
    db.execute("CREATE TEMP TABLE panel_stage AS SELECT * FROM panels WHERE 0")
    count, seen, expected = 0, 0, None
    all_pages_report_total = True
    types_verified = True
    for rows, total in client.search_pages("patch-panel"):
        if total is None:
            all_pages_report_total = False
        else:
            expected = total
        seen += len(rows)
        with db:
            for item in rows:
                if item.get("type", "patch-panel") != "patch-panel":
                    raise ValueError("Unexpected asset type in panel search")
                details = client.get_asset_details(item["id"])
                types_verified &= "patch-panel" in (
                    item.get("type"),
                    details.get("type"),
                )
                row = panel_record(item, details)
                if any(tag in row["name"].lower() for tag in ("tap", "חד סיב")):
                    continue
                columns = list(row)
                db.execute(
                    f"INSERT INTO temp.panel_stage ({','.join(columns)}) VALUES ({','.join('?' for _ in row)})",
                    tuple(row.values()),
                )
                count += 1
    confirmed = bool(
        scope
        and current_app.config.get("DCIM_CONFIRMED_FULL_SCOPE") is True
        and types_verified
        and all_pages_report_total
        and seen == expected
        and count > 0
    )
    # A full-scope assertion describes visibility of the configured service account.
    # Changes to the account, filters or scope require a fresh baseline.
    now = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if (
            db.execute("SELECT revision FROM panel_generation WHERE id=1").fetchone()[0]
            != started_version
        ):
            raise Conflict("Inventory changed during synchronization; retry")
        if confirmed:
            db.execute(
                """UPDATE panels SET inventory_missing=1
                          WHERE inventory_scope=? AND dcim_id NOT IN (SELECT dcim_id FROM temp.panel_stage)
                          AND dcim_id NOT IN (SELECT panel_id FROM panel_sync)""",
                (scope,),
            )
        if count:
            metadata = ("last_seen_at", "inventory_missing", "inventory_scope")
            names = columns + list(metadata)
            # Outbox changes always take precedence over a delayed external read.
            db.execute(
                f"""INSERT INTO panels ({",".join(names)}) SELECT {",".join(columns)},?,0,?
                          FROM temp.panel_stage WHERE 1 ON CONFLICT(dcim_id) DO UPDATE SET
                          {",".join(f"{key}=excluded.{key}" for key in names if key != "dcim_id")},
                          date_updated=CURRENT_TIMESTAMP WHERE panels.dcim_id NOT IN (SELECT panel_id FROM panel_sync)""",
                (now, scope or None),
            )
            db.execute(
                """UPDATE panels SET inventory_missing=0,last_seen_at=?,inventory_scope=?
                          WHERE dcim_id IN (SELECT panel_id FROM panel_sync)
                          AND dcim_id IN (SELECT dcim_id FROM temp.panel_stage)""",
                (now, scope or None),
            )
        db.execute(
            """INSERT INTO panel_import_state(id,finished_at,scope,coverage,asset_count)
                      VALUES (1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET finished_at=excluded.finished_at,
                      scope=excluded.scope,coverage=excluded.coverage,asset_count=excluded.asset_count""",
            (now, scope, "confirmed" if confirmed else "partial", count),
        )
    return count, confirmed
