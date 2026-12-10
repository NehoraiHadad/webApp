"""Aggregate panel capacity and inventory statistics."""

from collections import Counter, defaultdict

from .panel_ports import port_measurement


def add_measurement(summary, row):
    counts, state = port_measurement(row)
    summary[state] += 1
    if state == "measured":
        summary["total"] += row["capacity"]
        summary["available"] += sum(counts.values())


def capacity_summary(summary):
    measured = summary["measured"]
    total = summary["total"] if measured else None
    available = summary["available"] if measured else None
    used = total - available if measured else None
    return {
        "total": total,
        "available": available,
        "used": used,
        "utilization": round(used * 100 / total, 1) if total else None,
        "measuredPanels": measured,
        "unknownCapacityPanels": summary["capacity_unknown"],
        "missingPanels": summary["missing"],
        "invalidPanels": summary["invalid"],
    }


def panel_statistics(db):
    cursor = db.cursor()
    rooms = defaultdict(Counter)
    overall = Counter()
    racks = set()
    class_racks = defaultdict(set)
    for panel in db.execute("SELECT * FROM panels WHERE inventory_missing=0"):
        add_measurement(overall, panel)
        add_measurement(rooms[panel["room"]], panel)
        if panel["rack"] and panel["room"]:
            key = (panel["room"], panel["rack"])
            racks.add(key)
            class_racks[panel["classification"]].add(key)

    # Get room statistics
    room_stats = {}
    cursor.execute("""
        SELECT
            room,
            COUNT(*) as panel_count,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_panels,
            COUNT(DISTINCT rack) as rack_count,
            COUNT(DISTINCT classification) as classification_count,
            AVG(CAST(COALESCE(NULLIF(size, ''), '0') AS INTEGER)) as avg_size,
            GROUP_CONCAT(DISTINCT interface) as interfaces,
            GROUP_CONCAT(DISTINCT classification) as classifications,
            SUM(CASE WHEN interface LIKE 'MM%' THEN 1 ELSE 0 END) as mm_count,
            SUM(CASE WHEN interface LIKE 'SM%' THEN 1 ELSE 0 END) as sm_count,
            SUM(CASE WHEN interface LIKE 'RJ%' THEN 1 ELSE 0 END) as rj_count,
            MIN(CAST(COALESCE(NULLIF(size, ''), '0') AS INTEGER)) as min_size,
            MAX(CAST(COALESCE(NULLIF(size, ''), '0') AS INTEGER)) as max_size,
            COUNT(DISTINCT CASE WHEN destination IS NOT NULL AND destination != '' THEN destination END) as destinations_count
        FROM panels
        WHERE inventory_missing=0 AND room IS NOT NULL
        GROUP BY room
        ORDER BY panel_count DESC
    """)

    for row in cursor.fetchall():
        ports = capacity_summary(rooms[row["room"]])
        interfaces = row["interfaces"].split(",") if row["interfaces"] else []
        classifications = (
            row["classifications"].split(",") if row["classifications"] else []
        )

        room_stats[row["room"]] = {
            "panelCount": row["panel_count"],
            "activePanels": row["active_panels"],
            "totalPorts": ports["total"],
            "usedPorts": ports["used"],
            "availablePorts": ports["available"],
            "rackCount": row["rack_count"],
            "classificationCount": row["classification_count"],
            "avgSize": round(row["avg_size"], 1) if row["avg_size"] else 0,
            "minSize": row["min_size"] or 0,
            "maxSize": row["max_size"] or 0,
            "interfaces": list(set(filter(None, interfaces))),
            "classifications": list(set(filter(None, classifications))),
            "mmCount": row["mm_count"] or 0,
            "smCount": row["sm_count"] or 0,
            "rjCount": row["rj_count"] or 0,
            "destinationsCount": row["destinations_count"] or 0,
            "measuredPanels": ports["measuredPanels"],
            "portUtilization": ports["utilization"],
        }

    # Get interface type statistics with classification breakdown
    cursor.execute("""
        SELECT
            interface,
            classification,
            COUNT(*) as type_count,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_count
        FROM panels
        WHERE inventory_missing=0 AND interface IS NOT NULL
        GROUP BY interface, classification
        ORDER BY interface, classification
    """)
    type_stats = {}
    for row in cursor.fetchall():
        interface = row["interface"] or "לא מוגדר"
        if interface not in type_stats:
            type_stats[interface] = {"total": 0, "active": 0, "classifications": {}}
        type_stats[interface]["total"] += row["type_count"]
        type_stats[interface]["active"] += row["active_count"]
        if row["classification"]:
            type_stats[interface]["classifications"][row["classification"]] = row[
                "type_count"
            ]

    # Get classification statistics
    cursor.execute("""
        SELECT
            classification,
            COUNT(*) as count,
            COUNT(DISTINCT room) as room_count,
            COUNT(DISTINCT rack) as rack_count,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_count
        FROM panels
        WHERE inventory_missing=0 AND classification IS NOT NULL
        GROUP BY classification
    """)
    classification_stats = {
        row["classification"]: {
            "count": row["count"],
            "roomCount": row["room_count"],
            "rackCount": len(class_racks[row["classification"]]),
            "activeCount": row["active_count"],
        }
        for row in cursor.fetchall()
    }

    # Get time-based statistics (panels added per month)
    cursor.execute("""
        SELECT
            strftime('%Y-%m', date_created) as month,
            COUNT(*) as panel_count
        FROM panels WHERE inventory_missing=0
        GROUP BY month
        ORDER BY month DESC
        LIMIT 12
    """)
    time_stats = {row["month"]: row["panel_count"] for row in cursor.fetchall()}

    # Get overall port statistics
    cursor.execute("""
        SELECT
            COUNT(DISTINCT room) as total_rooms,
            COUNT(DISTINCT rack) as total_racks,
            COUNT(DISTINCT classification) as total_classifications,
            COUNT(DISTINCT interface) as total_interfaces,
            AVG(CAST(COALESCE(NULLIF(size, ''), '0') AS INTEGER)) as avg_panel_size,
            COUNT(*) as total_panels,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_panels
        FROM panels WHERE inventory_missing=0
    """)
    summary_data = cursor.fetchone()
    summary_stats = {
        "totalPanels": summary_data["total_panels"],
        "activePanels": summary_data["active_panels"] or 0,
        "totalRooms": summary_data["total_rooms"],
        "totalRacks": len(racks),
        "totalClassifications": summary_data["total_classifications"],
        "totalInterfaces": summary_data["total_interfaces"],
        "avgPanelSize": round(summary_data["avg_panel_size"], 1)
        if summary_data["avg_panel_size"]
        else 0,
        "ports": capacity_summary(overall),
    }

    return {
        "roomStats": room_stats,
        "typeStats": type_stats,
        "classificationStats": classification_stats,
        "timeStats": time_stats,
        "summaryStats": summary_stats,
    }
