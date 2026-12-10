"""Aggregate panel capacity and inventory statistics."""


def available_count(stored):
    counts = (entry.rsplit(":", 1)[-1].strip() for entry in (stored or "").split(","))
    return sum(int(value) for value in counts if value.isdecimal())


def panel_statistics(db):
    cursor = db.cursor()

    # Get room statistics
    room_stats = {}
    cursor.execute("""
        SELECT
            room,
            COUNT(*) as panel_count,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_panels,
            COUNT(*) * 24 as total_ports,
            SUM(CAST(COALESCE(NULLIF(how_many_ports_remain, ''), '0') AS INTEGER)) as ports_remain,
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
            COUNT(DISTINCT CASE WHEN destination IS NOT NULL AND destination != '' THEN destination END) as destinations_count,
            GROUP_CONCAT(how_many_ports_remain) as all_ports_remain
        FROM panels
        WHERE room IS NOT NULL
        GROUP BY room
        ORDER BY panel_count DESC
    """)

    for row in cursor.fetchall():
        total_ports = row["total_ports"]

        available_ports = available_count(row["all_ports_remain"])
        used_ports = total_ports - available_ports
        port_utilization = (used_ports / total_ports * 100) if total_ports > 0 else 0
        interfaces = row["interfaces"].split(",") if row["interfaces"] else []
        classifications = (
            row["classifications"].split(",") if row["classifications"] else []
        )

        room_stats[row["room"]] = {
            "panelCount": row["panel_count"],
            "activePanels": row["active_panels"],
            "totalPorts": total_ports,
            "usedPorts": used_ports,
            "availablePorts": available_ports,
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
            "portUtilization": round(port_utilization, 1),
        }

    # Get interface type statistics with classification breakdown
    cursor.execute("""
        SELECT
            interface,
            classification,
            COUNT(*) as type_count,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_count
        FROM panels
        WHERE interface IS NOT NULL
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
        WHERE classification IS NOT NULL
        GROUP BY classification
    """)
    classification_stats = {
        row["classification"]: {
            "count": row["count"],
            "roomCount": row["room_count"],
            "rackCount": row["rack_count"],
            "activeCount": row["active_count"],
        }
        for row in cursor.fetchall()
    }

    # Get time-based statistics (panels added per month)
    cursor.execute("""
        SELECT
            strftime('%Y-%m', date_created) as month,
            COUNT(*) as panel_count
        FROM panels
        GROUP BY month
        ORDER BY month DESC
        LIMIT 12
    """)
    time_stats = {row["month"]: row["panel_count"] for row in cursor.fetchall()}

    # Get overall port statistics
    cursor.execute("""
        SELECT
            COUNT(*) * 24 as total_ports,
            GROUP_CONCAT(how_many_ports_remain) as all_ports_remain,
            COUNT(DISTINCT room) as total_rooms,
            COUNT(DISTINCT rack) as total_racks,
            COUNT(DISTINCT classification) as total_classifications,
            COUNT(DISTINCT interface) as total_interfaces,
            AVG(CAST(COALESCE(NULLIF(size, ''), '0') AS INTEGER)) as avg_panel_size,
            COUNT(*) as total_panels,
            SUM(CASE WHEN status = 'True' OR status = '1' THEN 1 ELSE 0 END) as active_panels
        FROM panels
    """)
    summary_data = cursor.fetchone()
    total_ports = summary_data["total_ports"] if summary_data["total_ports"] else 0

    available_ports = available_count(summary_data["all_ports_remain"])
    used_ports = total_ports - available_ports

    summary_stats = {
        "totalPanels": summary_data["total_panels"],
        "activePanels": summary_data["active_panels"],
        "totalRooms": summary_data["total_rooms"],
        "totalRacks": summary_data["total_racks"],
        "totalClassifications": summary_data["total_classifications"],
        "totalInterfaces": summary_data["total_interfaces"],
        "avgPanelSize": round(summary_data["avg_panel_size"], 1)
        if summary_data["avg_panel_size"]
        else 0,
        "ports": {
            "total": total_ports,
            "used": used_ports,
            "available": available_ports,
            "utilization": round(((used_ports) / total_ports * 100), 1)
            if total_ports > 0
            else 0,
        },
    }

    return {
        "roomStats": room_stats,
        "typeStats": type_stats,
        "classificationStats": classification_stats,
        "timeStats": time_stats,
        "summaryStats": summary_stats,
    }
