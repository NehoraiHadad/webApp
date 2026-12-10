from .panel_statistics import panel_statistics
import hashlib
from .panel_ports import reserve, deliver, port_counts, queue_changes
from flask import g
from filelock import FileLock, Timeout
from .modules.dcim_client import DCIMClient
from omegaApp.automations import translation_manager
from omegaApp.logger_manager import LoggerManager
from omegaApp.modules.panel_networkX import (
    DataCenterMap,
    Panel,
    Location,
    InterfaceType,
    ClassificationType,
    RouteConstraints,
)

import json
import requests

from flask import (
    Blueprint,
    render_template,
    request,
    jsonify,
    current_app,
)
from werkzeug.exceptions import abort

from omegaApp.db import get_db, execute_query, DatabaseError


bp = Blueprint("panels", __name__, url_prefix="/panels")

logger = LoggerManager().get_logger()

EDITABLE_FIELDS = (
    "name",
    "interface",
    "status",
    "how_many_ports_remain",
    "classification",
    "destination",
)


def panel_revision(row):
    values = [row[field] for field in EDITABLE_FIELDS]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


@bp.route("/")
def index():
    return render_template("panels/index.html")


@bp.route(
    "/get_panels",
    methods=[
        "POST",
    ],
)
def get_panels():
    try:
        if request.is_json:
            body = request.get_json()
        else:
            body = request.form.to_dict()
        if not isinstance(body, dict):
            return jsonify(error="Invalid panel filters"), 400
        body = {
            key: str(body.get(key) or "")
            for key in ("filterRoom", "filterRack", "filterTextInput")
        }
        # Base query
        base_query = """
            SELECT dcim_id, "name", room, rack, U, interface, size, 
                   status, how_many_ports_remain, classification, 
                   destination, date_created, date_updated 
            FROM panels
        """

        # Build query based on filters
        if body["filterRoom"] and len(body["filterRack"]) > 0:
            query = f"{base_query} WHERE room = ? AND rack = ?"
            params = (body["filterRoom"], body["filterRack"])
        elif body["filterRoom"]:
            query = f"{base_query} WHERE room = ?"
            params = (body["filterRoom"],)
        elif body["filterRack"]:
            query = f"{base_query} WHERE rack = ?"
            params = (body["filterRack"],)
        elif body["filterTextInput"]:
            query = f"{base_query} WHERE room = ? OR rack = ? OR (name LIKE ?)"
            params = (
                body["filterTextInput"],
                body["filterTextInput"],
                f"%{body['filterTextInput']}%",
            )
        else:
            query = base_query
            params = ()

        # Execute query
        filtered_panels = execute_query(query, params)

        # Process results
        filtered_panels = sorted(filtered_panels, key=lambda x: x["rack"])
        filtered_panels_dict = [dict(row) for row in filtered_panels]

        # Get unique racks if needed
        unique_racks_in_room = set()
        if len(body["filterRack"]) == 0:
            unique_racks_in_room = sorted({row["rack"] for row in filtered_panels})

        return {
            "filterData": unique_racks_in_room if unique_racks_in_room else "",
            "panelsData": filtered_panels_dict,
        }

    except DatabaseError as e:
        logger.error(f"Database error in get_panels: {str(e)}")
        return jsonify({"error": "Database error occurred"}), 500
    except Exception as e:
        logger.error(f"Error in get_panels: {str(e)}")
        return jsonify({"error": "An unexpected error occurred"}), 500


@bp.route("/<id>/edit", methods=("GET", "POST"))
def edit(id):
    db = get_db()
    if request.method == "GET":
        row = dict(get_panel(id))
        row["revision"] = panel_revision(row)
        row["status"] = (
            "True" if str(row["status"]).lower() in {"1", "true"} else "False"
        )
        row["U"] = row.pop("u", row.get("U"))
        return row
    data = request.get_json() if request.is_json else request.form
    if data.get("dcim_id", id) != id:
        abort(400, "Panel identifier mismatch")
    changes = {k: data[k] for k in EDITABLE_FIELDS if k in data}
    if not changes or any(
        not isinstance(v, (str, int, bool)) for v in changes.values()
    ):
        abort(400, "Invalid panel fields")
    if "status" in changes:
        if str(changes["status"]).lower() not in ("0", "1", "true", "false"):
            abort(400, "Invalid panel status")
        changes["status"] = str(str(changes["status"]).lower() in ("1", "true"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = get_panel(id)
        if data.get("revision") is not None and panel_revision(row) != data["revision"]:
            abort(409, "הפאנל השתנה. יש לפתוח אותו מחדש לפני השמירה")
        if "how_many_ports_remain" in changes or "destination" in changes:
            try:
                counts = port_counts(
                    changes.get("how_many_ports_remain", row["how_many_ports_remain"]),
                    changes.get("destination", row["destination"]),
                )
            except (ValueError, TypeError):
                abort(400, "Invalid port counts")
            if any(n < 0 for n in counts.values()):
                abort(400, "Invalid port counts")
        fields = ", ".join(f"{k}=?" for k in changes)
        db.execute(
            f"UPDATE panels SET {fields},date_updated=CURRENT_TIMESTAMP WHERE dcim_id=?",
            (*changes.values(), id),
        )
        queue_changes(db, id, changes)
    return jsonify(success=True, pending=not deliver(id))


@bp.post("/reservations")
def reserve_route():
    data = request.get_json()
    steps = data.get("steps")
    reserve(g.username, data.get("requestId"), steps, data.get("count"))
    pending = [
        panel_id
        for panel_id in sorted({s["panelId"] for s in steps})
        if not deliver(panel_id)
    ]
    return jsonify(success=True, pending=pending)


@bp.post("/<id>/update_dcim")
def update_dcim(id):
    """Compatibility endpoint for clients that saved an edit before synchronizing."""
    get_panel(id)
    if not deliver(id):
        abort(503, "Panel synchronization pending")
    return jsonify(success=True)


@bp.post("/admin/pullallpanels")
def get_all_panel_from_dcim():
    db = get_db()
    try:
        with FileLock(current_app.config["DATABASE"] + ".pull.lock", timeout=0):
            revision = db.execute("PRAGMA data_version").fetchone()[0]
            client = DCIMClient()
            can_reconcile = bool(
                current_app.extensions["dcim_transport"].search_contract.offset
            )
            assets = (
                client.iter_assets("patch-panel")
                if can_reconcile
                else client.get_all_assets(type="patch-panel")
            )
            rows = [
                create_patch_panel_item(p)
                for p in assets
                if not any(tag in p["name"].lower() for tag in ("tap", "חד סיב"))
            ]
            with db:
                db.execute("BEGIN IMMEDIATE")
                if revision != db.execute("PRAGMA data_version").fetchone()[0]:
                    abort(409, "Data changed during synchronization; retry")
                if can_reconcile:
                    db.execute(
                        "UPDATE panels SET status='False' WHERE dcim_id NOT IN (SELECT panel_id FROM panel_sync)"
                    )
                for row in rows:
                    fields = ", ".join(row)
                    updates = ", ".join(
                        f"{k}=excluded.{k}" for k in row if k != "dcim_id"
                    )
                    db.execute(
                        f"""INSERT INTO panels ({fields}) VALUES ({",".join("?" for _ in row)})
                        ON CONFLICT(dcim_id) DO UPDATE SET {updates}, date_updated=CURRENT_TIMESTAMP
                        WHERE panels.dcim_id NOT IN (SELECT panel_id FROM panel_sync)""",
                        tuple(row.values()),
                    )
        return jsonify(
            status="success",
            count=len(rows),
            reconciled=can_reconcile,
            message=(
                f"סונכרנו {len(rows)} פאנלים"
                if can_reconcile
                else f"עודכנו {len(rows)} פאנלים שהוחזרו בחיפוש. פאנלים שלא הוחזרו שמרו על מצבם"
            ),
        )
    except Timeout:
        abort(409, "Synchronization in progress")
    except (ValueError, requests.RequestException, KeyError, IndexError):
        current_app.logger.exception("Panel import failed")
        return jsonify(error="משיכת הפאנלים נכשלה"), 502


def create_patch_panel_item(item):
    if item.get("type", "patch-panel") != "patch-panel":
        raise ValueError("Unexpected asset type in the panel search")
    location = item["location"].split("/")
    if len(location) > 6:
        location.pop(1)

    interface = ""
    status = ""
    how_many_ports_remain = ""
    classification = ""
    destination = ""

    details = DCIMClient().get_asset_details(item["id"])
    size = details["rackMounted"]["unitHeight"]
    custom_propertie = details.get("customProperties")
    if custom_propertie:
        for key, value in custom_propertie.items():
            if key == "interface":
                interface = value.get("value")
            elif key == "status":
                status = value.get("value")
            elif key == "how_many_ports_remain":
                how_many_ports_remain = value.get("value")
            elif key == "classification":
                classification = value.get("value")
            elif key == "destination":
                destination = value.get("value")

    if interface == "":
        if (
            "RJ" in item["name"]
            or "copper" in item["name"]
            or "COPPER" in item["name"]
            or "RIT" in item["name"]
            or "rit" in item["name"]
            or "Rit" in item["name"]
        ):
            interface = "RJ"
        elif "mm" in item["name"] or "MM" in item["name"]:
            interface = "MM"
        elif "sm" in item["name"] or "SM" in item["name"]:
            interface = "SM"

    if destination == "":
        destination = (
            item["name"].split(" to ")[1] if len(item["name"].split(" to ")) > 1 else ""
        )
    if destination == "":
        destination = (
            item["name"].split(" TO ")[1] if len(item["name"].split(" TO ")) > 1 else ""
        )

    patchPanel = {
        "room": location[1],
        "dcim_id": item["id"],
        "name": item["name"],
        "rack": location[3],
        "U": location[4],
        "size": size,
        "interface": interface,
        "status": status,
        "how_many_ports_remain": how_many_ports_remain,
        "classification": classification,
        "destination": destination,
    }

    return patchPanel


def get_panel(id):
    panel = (
        get_db()
        .execute(
            "SELECT dcim_id, name, room, rack, U, interface, size, status, how_many_ports_remain, classification, destination, date_created, date_updated"
            " FROM panels"
            " WHERE dcim_id = ?",
            (id,),
        )
        .fetchone()
    )

    if panel is None:
        abort(404, f"panel id {id} doesn't exist.")

    return panel


@bp.route("/pull-status", methods=("GET",))
def pull_status():
    try:
        with FileLock(current_app.config["DATABASE"] + ".pull.lock", timeout=0):
            return jsonify(isUpdating=False)
    except Timeout:
        return jsonify(isUpdating=True)


@bp.route("/find_routes", methods=["POST"])
def find_routes():
    try:
        data = request.get_json()
        logger.warning(f"Received route search request: {data}")

        dc_map = DataCenterMap()
        db = get_db()

        # בניית שאילתה דינמית לפי הפרמטרים
        query = """
            SELECT * FROM panels 
            WHERE (status = "True" OR status = "1" OR status = 1)
            AND interface LIKE ?
        """
        params = [f"{data['interfaceType']}%"]  # משתמשים ב-% כדי לתפוס גם MM-LC וכו'

        # הוספת תנאי סיווג אם נבחר סיווג ספציפי
        if data["classification"] and data["classification"].lower() != "red+black":
            query += " AND classification = ?"
            params.append(data["classification"].lower())
        elif data["classification"] and data["classification"].lower() == "red+black":
            query += ' AND (classification = "red" OR classification = "black" OR classification = "red+black")'

        panels = db.execute(query, params).fetchall()

        logger.warning(f"Found {len(panels)} matching panels")

        # Add panels to map
        for panel in panels:
            try:
                interface_type = InterfaceType(panel["interface"].split("-")[0])

                # טיפול בסיווג
                classification = None
                if panel["classification"]:
                    if "red+black" in panel["classification"]:
                        classification = None
                    else:
                        try:
                            classification = ClassificationType(
                                panel["classification"].upper()
                            )
                        except ValueError:
                            classification = None

                # פיצול היעדים והפורטים
                destinations = (
                    [
                        dest.strip()
                        for dest in panel["destination"].split(",")
                        if dest.strip()
                    ]
                    if panel["destination"]
                    else []
                )
                ports_dict = port_counts(
                    panel["how_many_ports_remain"], panel["destination"]
                )

                # יצירת פאנל נפרד לכל יעד
                for dest in destinations:
                    panel_id = f"{panel['dcim_id']}_{dest}"
                    ports = ports_dict.get(dest, 0)

                    p = Panel(
                        id=panel_id,
                        room=panel["room"],
                        location=Location(panel["rack"], panel["U"]),
                        interface_type=interface_type,
                        status=True,
                        how_many_ports_remain=ports,
                        classification=classification,
                        destination=dest,
                    )
                    dc_map.add_panel(p)

            except (ValueError, KeyError, AttributeError) as e:
                logger.warning(f"Skipping panel {panel['dcim_id']}: {str(e)}")
                continue

        # Connect panels

        logger.warning("Panels connected")

        # Create constraints from request
        try:
            interface_type = InterfaceType(data["interfaceType"])
            min_ports = int(data["minPorts"])
            classification = None  # ברירת מחדל - מתאים לכל סיווג

            # טיפול בערך ברירת המחדל של max_hops
            max_hops = 3  # ערך ברירת מחדל
            if "maxHops" in data:
                try:
                    max_hops = int(data["maxHops"])
                    max_hops = min(max(1, max_hops), 10)  # הגבלה בין 1 ל-10
                except (ValueError, TypeError):
                    pass

            # טיפול באולמות מועדפים
            preferred_rooms = None
            if "preferredRooms" in data and data["preferredRooms"]:
                preferred_rooms = data["preferredRooms"]

            if data["classification"]:
                if data["classification"].lower() != "red+black":
                    classification = ClassificationType(data["classification"])

            constraints = RouteConstraints(
                interface_type=interface_type,
                min_free_ports=min_ports,
                classification=classification,
                max_hops=max_hops,
                preferred_rooms=preferred_rooms,
            )
            logger.warning(f"Created constraints: {constraints}")

            # Find routes
            routes = dc_map.find_all_routes(
                data["startRack"],
                data["endRack"],
                constraints,
                data.get("startRoom"),
                data.get("endRoom"),
            )

            logger.warning(f"Found {len(routes)} possible routes")

            # Format routes for response
            formatted_routes = []
            for route in routes:
                route_steps = []
                for key in route:
                    panel = dc_map.panels[key]
                    physical_id = key[: -(len(panel.destination) + 1)]
                    route_steps.append(
                        {
                            "panelId": physical_id,
                            "room": panel.room,
                            "location": f"{panel.room} / {panel.location}",
                            "destination": panel.destination,
                            "interfaceType": panel.interface_type.value,
                        }
                    )
                formatted_routes.append(route_steps)

            return jsonify(formatted_routes)

        except Exception as e:
            logger.error(f"Error in route finding process: {str(e)}", exc_info=True)
            return jsonify({"error": f"Error finding routes: {str(e)}"}), 500

    except Exception as e:
        logger.error(f"Error in find_routes: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@bp.route("/api/rooms", methods=["GET"])
def get_rooms():
    try:
        logger.info("Fetching rooms from database...")
        # הוספת תנאי לסינון חדרי טסט
        query = """
            SELECT DISTINCT room 
            FROM panels 
            WHERE room IS NOT NULL 
              AND LOWER(room) != 'test'  
              AND room NOT LIKE '%test%' 
            ORDER BY room
        """
        db = get_db()
        rooms = db.execute(query).fetchall()

        if not rooms:
            logger.warning("No rooms found in database")
            return jsonify([])

        rooms = [row["room"] for row in rooms]
        logger.info(f"Found {len(rooms)} rooms: {rooms}")

        try:
            # ניסיון להשתמש בתרגומים
            translated_rooms = []
            for room in rooms:
                translation = translation_manager.get_translation(room)
                translated_rooms.append({"value": room, "label": translation})
            return jsonify(translated_rooms)

        except Exception as translation_error:
            logger.error(f"Translation error: {translation_error}")
            # במקרה של שגיאה בתרגום, החזרת השמות המקוריים
            return jsonify([{"value": room, "label": room} for room in rooms])

    except Exception as e:
        logger.error(f"Error fetching rooms: {str(e)}", exc_info=True)
        return jsonify({"error": "שגיאה בטעינת רשימת החדרים"}), 500


@bp.route("/api/rooms/refresh-translations", methods=["POST"])
def refresh_translations():
    try:
        query = "SELECT DISTINCT room FROM panels WHERE room IS NOT NULL"
        db = get_db()
        rooms = db.execute(query).fetchall()
        rooms = [row["room"] for row in rooms]

        # שימוש במתודה החדשה
        translation_manager.refresh_translations()
        translation_manager.initialize_translations(rooms)

        return jsonify({"status": "success", "message": "התרגומים עודכנו בהצלחה"})
    except Exception as e:
        logger.error(f"Error refreshing translations: {str(e)}")
        return jsonify({"error": "שגיאה בעדכון התרגומים"}), 500


@bp.route("/get_panel_statistics", methods=["GET"])
def get_panel_statistics():
    return jsonify(panel_statistics(get_db()))
