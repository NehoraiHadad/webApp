"""Rack elevations from the same inventory and port measurements as the dashboards."""

import re
from collections import defaultdict

from flask import Blueprint, g, jsonify, render_template, url_for

from ..asset_registry import valid_serial
from ..db import get_db
from ..modules.server_dashboard import get_server_manager
from ..panel_ports import port_measurement

topology = Blueprint("topology", __name__, url_prefix="/topology")


def unit(raw):
    match = re.fullmatch(r"U?\s*(\d{1,4})\s*U?", str(raw).strip(), re.IGNORECASE)
    return (int(match[1]) or None) if match else None


def server_entry(row, issues, upgrades, lifecycle):
    serial = row.get("serial", "")
    key = serial.casefold()
    reliable = valid_serial(serial)
    ambiguous = row.get("duplicate_sources")
    watts = row["power"]["avg"]
    flags = []
    if ambiguous:
        flags.append("זיהוי כפול במלאי")
    elif not reliable:
        flags.append("אין מספר סידורי תקין")
    if reliable and not ambiguous:
        if row.get("asset_id") in lifecycle:
            flags.append(lifecycle[row["asset_id"]])
        if key in issues:
            flags.append(f"תקלות פתוחות · {issues[key]}")
        if key in upgrades:
            flags.append("שדרוג שלי בתהליך או בהמתנה")
    return {
        "kind": "server",
        "title": row.get("hostname") or serial or row["mgmt_ip"],
        "detail": " · ".join(filter(None, [row.get("model"), serial])),
        "unit": unit(row["location"].get("u")),
        "watts": watts if watts is not None and watts >= 0 and not ambiguous else None,
        "flags": flags,
        "url": url_for("asset_detail.detail", key=serial)
        if reliable and not ambiguous
        else None,
    }


def panel_entry(panel):
    counts, state = port_measurement(panel)
    flags = []
    if str(panel["status"]).lower() not in ("1", "true"):
        flags.append("הפאנל אינו פעיל")
    if panel["sync_state"] in ("conflict", "terminal"):
        flags.append("נדרשת בדיקת סנכרון")
    if state in ("invalid", "missing"):
        flags.append("אין מדידת פורטים תקינה")
    elif not sum(counts.values()):
        flags.append("אין פורטים פנויים")
    detail = [panel["interface"], panel["classification"], panel["destination"]]
    if panel["sync_state"] in ("pending", "paused"):
        detail.append("ממתין לסנכרון")
    size = unit(panel["size"])
    return {
        "kind": "panel",
        "title": panel["name"] or panel["dcim_id"] or "פאנל ללא מזהה",
        "detail": " · ".join(filter(None, detail)),
        "unit": unit(panel["u"]),
        "height": size if size and size <= 100 else 1,
        "ports": sum(counts.values()) if not flags else None,
        "flags": flags,
        "url": url_for("panels.index", rack=panel["rack"], room=panel["room"]),
    }


def elevation(location, items):
    site, room, row, rack = location
    occupied = defaultdict(list)
    for entry in items:
        if not room or not rack:
            entry["flags"].append("חסר חדר או מסד")
        if not entry["unit"]:
            entry["flags"].append("מיקום U חסר")
        elif room and rack and site is not None:
            start = entry["unit"]
            for position in range(start, start + entry.get("height", 1)):
                occupied[position].append(entry)
    conflicts = [position for position, owners in occupied.items() if len(owners) > 1]
    for position in conflicts:
        for entry in occupied[position]:
            entry["conflict"] = True
    servers = [item for item in items if item["kind"] == "server"]
    readings = [item["watts"] for item in servers if item["watts"] is not None]
    return {
        "site": site if site is not None else "אתר לא מזוהה",
        "room": room,
        "row": row,
        "rack": rack,
        "conflicts": sorted(conflicts),
        "servers": len(servers),
        "panels": len(items) - len(servers),
        "watts": sum(readings) if readings else None,
        "measured": len(readings),
        "attention": sum(bool(item.get("conflict") or item["flags"]) for item in items),
        "items": sorted(items, key=lambda item: (-(item["unit"] or 0), item["title"])),
    }


def build_map(servers, db):
    issues = dict(
        db.execute(
            """SELECT lower(trim(serial_number)), count(*) FROM issues
           WHERE status IN ('open','in_progress') GROUP BY lower(trim(serial_number))"""
        ).fetchall()
    )
    upgrades = {
        r[0]
        for r in db.execute(
            """SELECT lower(trim(serial_number)) FROM automations WHERE user_id=?
           AND status IN ('queued','running','stopping','recovery_required')
           AND automation_type IN ('server_upgrade','dell_upgrade')""",
            (g.username,),
        )
    }
    lifecycle = {
        asset_id: "בתחזוקה"
        if state == "maintenance"
        else "יצא משירות ועדיין מופיע במלאי"
        for asset_id, state in db.execute(
            """SELECT a.asset_id, a.state FROM asset_lifecycle a
               JOIN (SELECT asset_id, MAX(revision) AS revision FROM asset_lifecycle
                     GROUP BY asset_id) recent USING(asset_id, revision)
               WHERE a.state IN ('maintenance','retired')"""
        )
    }
    groups = defaultdict(list)
    possible = defaultdict(set)
    for row in servers.values():
        place = row["location"]
        key = tuple(place.get(k, "") for k in ("data_center", "room", "row", "rack"))
        groups[key].append(server_entry(row, issues, upgrades, lifecycle))
        if key[1] and key[3]:
            possible[key[1], key[3]].add(key)

    ambiguous = defaultdict(list)
    for panel in db.execute(
        """SELECT p.*, s.state AS sync_state FROM panels p LEFT JOIN panel_sync s
           ON p.dcim_id=s.panel_id WHERE p.inventory_missing=0 ORDER BY p.dcim_id"""
    ):
        room = (panel["room"] or "").strip().upper()
        rack = (panel["rack"] or "").strip().upper()
        candidates = possible[room, rack]
        item = panel_entry(panel)
        # Panel exports lack site and aisle. Never pick a site by iteration order.
        if len(candidates) > 1:
            item["flags"].append("המסד מופיע בכמה מיקומים")
            ambiguous[room, rack].append(item)
            continue
        key = next(iter(candidates)) if len(candidates) == 1 else ("", room, "", rack)
        groups[key].append(item)
    racks = [elevation(key, groups[key]) for key in sorted(groups)]
    racks.extend(
        elevation((None, room, "", rack), items)
        for (room, rack), items in ambiguous.items()
    )
    return racks


@topology.get("/")
def index():
    return render_template("topology.html")


@topology.get("/data")
def data():
    servers, metadata = get_server_manager().snapshot()
    db = get_db()
    with db:
        db.execute("BEGIN")
        racks = build_map(servers, db)
        snapshot = db.execute(
            "SELECT finished_at, coverage FROM panel_import_state WHERE id=1"
        ).fetchone()
    response = jsonify(
        racks=racks,
        inventory=metadata["status"],
        newest=metadata.get("newest_source_at"),
        panel_snapshot=dict(snapshot) if snapshot else None,
    )
    response.cache_control.no_store = True
    return response
