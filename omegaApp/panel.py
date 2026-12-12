import hashlib
import json

import requests
from filelock import FileLock, Timeout
from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    render_template,
    request,
)
from werkzeug.exceptions import abort

from omegaApp.db import get_db
from omegaApp.modules.panel_networkX import (
    ClassificationType,
    DataCenterMap,
    InterfaceType,
    Location,
    Panel,
    RouteConstraints,
)

from .panel_import import import_panels
from .panel_ports import (
    comparable,
    deliver,
    port_counts,
    port_measurement,
    queue_changes,
    reserve,
    route_revision,
    route_signature,
    route_signer,
)
from .panel_statistics import panel_statistics

bp = Blueprint("panels", __name__, url_prefix="/panels")


EDITABLE_FIELDS = (
    "name",
    "interface",
    "status",
    "how_many_ports_remain",
    "classification",
    "destination",
)


def panel_revision(row):
    fields = (*EDITABLE_FIELDS, "room", "rack", "u", "capacity", "inventory_missing")
    values = [row[field] for field in fields]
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
    clauses, params = [], []
    for key, column in (("filterRoom", "room"), ("filterRack", "rack")):
        if body[key]:
            clauses.append(column + "=?")
            params.append(body[key])
    if needle := body["filterTextInput"]:
        clauses.append(
            """(dcim_id=? OR instr(lower(room),lower(?))>0
               OR instr(lower(rack),lower(?))>0 OR instr(lower(name),lower(?))>0)"""
        )
        params.extend([needle] * 4)
    query = """SELECT panels.*,panel_sync.state AS sync_state,panel_sync.last_error AS sync_error
               FROM panels LEFT JOIN panel_sync ON panel_sync.panel_id=panels.dcim_id"""
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    rows = [
        dict(row)
        for row in get_db().execute(query + " ORDER BY room,rack,dcim_id", params)
    ]
    for row in rows:
        row["port_counts"], row["measurement_state"] = port_measurement(row)
    racks = sorted({row["rack"] for row in rows if row["rack"]})
    return {
        "filterData": racks if not body["filterRack"] else [],
        "panelsData": rows,
    }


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
    if not hasattr(data, "get"):
        abort(400, "Expected panel fields")
    if data.get("dcim_id", id) != id:
        abort(400, "Panel identifier mismatch")
    changes = {k: data[k] for k in EDITABLE_FIELDS if k in data}
    if not changes or any(
        not isinstance(v, (str, int, bool))
        or (k not in ("how_many_ports_remain", "status") and not isinstance(v, str))
        for k, v in changes.items()
    ):
        abort(400, "Invalid panel fields")
    for field in ("classification", "interface"):
        if changes.get(field):
            value = changes[field].upper()
            valid = (
                ("RED", "BLACK", "RED+BLACK", "BLACK+RED")
                if field == "classification"
                else ("RJ", "SM", "MM", "SM-SC", "SM-LC", "MM-SC", "MM-LC")
            )
            if value not in valid:
                abort(400, "Unsupported panel " + field)
    if "status" in changes:
        if str(changes["status"]).lower() not in ("0", "1", "true", "false"):
            abort(400, "Invalid panel status")
        changes["status"] = str(str(changes["status"]).lower() in ("1", "true"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = get_panel(id)
        if row["inventory_missing"]:
            abort(409, "הפאנל חסר במלאי האחרון. יש לרענן את המלאי לפני עריכה")
        if data.get("revision") is not None and panel_revision(row) != data["revision"]:
            abort(409, "הפאנל השתנה. יש לפתוח אותו מחדש לפני השמירה")
        changes = {
            field: value
            for field, value in changes.items()
            if comparable(field, row[field]) != comparable(field, value)
        }
        if not changes:
            pending = db.execute(
                "SELECT 1 FROM panel_sync WHERE panel_id=?", (id,)
            ).fetchone()
            return jsonify(success=True, pending=bool(pending))
        if "how_many_ports_remain" in changes or "destination" in changes:
            try:
                counts = port_counts(
                    changes.get("how_many_ports_remain", row["how_many_ports_remain"]),
                    changes.get("destination", row["destination"]),
                )
            except (ValueError, TypeError):
                abort(400, "Invalid port counts")
            if row["capacity"] is not None and sum(counts.values()) > row["capacity"]:
                abort(400, "Invalid port counts")
        fields = ", ".join(f"{k}=?" for k in changes)
        db.execute(
            f"UPDATE panels SET {fields},date_updated=CURRENT_TIMESTAMP WHERE dcim_id=?",
            (*changes.values(), id),
        )
        queue_changes(db, id, changes, row)
    return jsonify(success=True, pending=True)


@bp.post("/reservations")
def reserve_route():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Invalid reservation")
    steps = data.get("steps")
    reserve(g.username, data.get("requestId"), steps, data.get("count"))
    panel_ids = [s["panelId"] for s in steps]
    query = (
        "SELECT panel_id FROM panel_sync WHERE panel_id IN ("
        + ",".join("?" for _ in panel_ids)
        + ") ORDER BY panel_id"
    )
    pending = [r[0] for r in get_db().execute(query, panel_ids)]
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
        with FileLock(f"{current_app.config['DATABASE']}.pull.lock", timeout=0):
            count, can_reconcile = import_panels(db)
        return jsonify(
            status="success",
            count=count,
            reconciled=can_reconcile,
            message=(
                f"סונכרנו {count} פאנלים"
                if can_reconcile
                else f"עודכנו {count} פאנלים שהוחזרו בחיפוש. פאנלים שלא הוחזרו שמרו על מצבם"
            ),
        )
    except Timeout:
        abort(409, "Synchronization in progress")
    except (ValueError, requests.RequestException, KeyError, IndexError):
        current_app.logger.exception("Panel import failed")
        return jsonify(error="משיכת הפאנלים נכשלה"), 502


def get_panel(id):
    panel = (
        get_db()
        .execute(
            "SELECT * FROM panels WHERE dcim_id = ?",
            (id,),
        )
        .fetchone()
    )

    if panel is None:
        abort(404, f"panel id {id} doesn't exist.")

    return panel


@bp.route("/pull-status", methods=("GET",))
def pull_status():
    state = (
        get_db()
        .execute(
            "SELECT finished_at,scope,coverage,asset_count FROM panel_import_state WHERE id=1"
        )
        .fetchone()
    )
    snapshot = dict(state) if state else None
    try:
        with FileLock(f"{current_app.config['DATABASE']}.pull.lock", timeout=0):
            return jsonify(isUpdating=False, snapshot=snapshot)
    except Timeout:
        return jsonify(isUpdating=True, snapshot=snapshot)


@bp.route("/find_routes", methods=["POST"])
def find_routes():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Invalid route search")
    try:
        start, end = data["startRack"], data["endRack"]
        if not all(isinstance(rack, str) and rack.strip() for rack in (start, end)):
            raise ValueError("Choose a start rack and an end rack")
        interface = InterfaceType(data["interfaceType"])
        selection = (data.get("classification") or "").upper()
        classification = (
            ClassificationType(selection)
            if selection not in ("", "RED+BLACK")
            else None
        )
        preferred = data.get("preferredRooms")
        if preferred is not None and (
            not isinstance(preferred, list)
            or any(not isinstance(room, str) for room in preferred)
        ):
            raise ValueError("Invalid preferred rooms")
        minimum = int(data.get("minPorts", 1))
        if minimum < 1:
            raise ValueError("At least one port is required")
        constraints = RouteConstraints(
            interface,
            minimum,
            classification,
            min(10, max(1, int(data.get("maxHops", 3)))),
            data.get("preferredRooms"),
        )
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        abort(400, str(error))

    query = """SELECT * FROM panels WHERE inventory_missing=0 AND room IS NOT NULL AND rack IS NOT NULL AND lower(status) IN ('true', '1')
               AND NOT EXISTS (SELECT 1 FROM panel_sync WHERE panel_id=dcim_id
                               AND state IN ('conflict','terminal'))
               AND (upper(interface) = ? OR upper(interface) LIKE ?)"""
    params = [interface.value, interface.value + "-%"]
    if selection:
        allowed = ["RED", "BLACK"] if not classification else [classification.value]
        allowed.extend(["RED+BLACK", "BLACK+RED"])
        query += (
            " AND upper(classification) IN (" + ",".join("?" for _ in allowed) + ")"
        )
        params.extend(allowed)

    dc_map = DataCenterMap()
    for row in get_db().execute(query, params):
        counts, _ = port_measurement(row)
        label = (row["classification"] or "").upper()
        if label and label not in {"RED", "BLACK", "RED+BLACK", "BLACK+RED"}:
            continue
        panel_class = ClassificationType(label) if label in ("RED", "BLACK") else None
        for destination, available in counts.items():
            dc_map.add_panel(
                Panel(
                    row["dcim_id"],
                    row["room"],
                    Location(row["rack"], row["U"]),
                    interface,
                    True,
                    available,
                    panel_class,
                    destination,
                    route_revision(row),
                )
            )
    try:
        routes = dc_map.find_all_routes(
            start, end, constraints, data.get("startRoom"), data.get("endRoom")
        )
    except ValueError as error:
        abort(400, str(error))

    def step(key):
        panel = dc_map.panels[key]
        return {
            "panelId": panel.id,
            "room": panel.room,
            "location": f"{panel.room} / {panel.location}",
            "destination": panel.destination,
            "interfaceType": panel.interface_type.value,
            "routeRevision": panel.revision,
        }

    results = [[step(key) for key in route] for route in routes]
    for steps in results:
        if steps:
            steps[0]["routeToken"] = route_signer().dumps(route_signature(steps))
    return jsonify(results)


def room_labels():
    """Keep each application instance's configured room labels independent."""
    labels = {}
    for pair in (current_app.config.get("ROOM_NAMES") or "").split(","):
        room, _, name = pair.partition(":")
        if room.strip() and name.strip():
            labels[room.strip().casefold()] = name.strip()
    return labels


@bp.get("/api/rooms")
def get_rooms():
    rooms = get_db().execute(
        """SELECT DISTINCT room FROM panels
           WHERE room IS NOT NULL AND trim(room)!='' AND room NOT LIKE '%test%'
             AND inventory_missing=0 ORDER BY room"""
    )
    labels = room_labels()
    return jsonify([
        {"value": room, "label": labels.get(room.casefold(), room)}
        for (room,) in rooms
    ])


@bp.post("/api/rooms/refresh-translations")
def refresh_translations():
    return jsonify(status="success", message="התרגומים עודכנו בהצלחה", labels=room_labels())


@bp.route("/get_panel_statistics", methods=["GET"])
def get_panel_statistics():
    db = get_db()
    # All breakdowns must describe the same snapshot, even during an import.
    with db:
        db.execute("BEGIN")
        return jsonify(panel_statistics(db))
