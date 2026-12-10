import json
from uuid import UUID, uuid4

from flask import Blueprint, current_app, g, jsonify, render_template, request
from werkzeug.exceptions import (
    BadRequest,
    Conflict,
    Forbidden,
    NotFound,
    ServiceUnavailable,
)

from ..db import get_db
from ..modules.dcim_analyzer import FIELDS
from ..modules.dcim_manager import DCIMManager
from ..modules.inventory_batches import (
    input_record,
    inventory_worker,
    item_result,
    receipt,
    save_result,
)
from ..modules.server_dashboard import ServerDataManager
from ..security import allowed, require_integration_write

server_dashboard = Blueprint("server_dashboard", __name__)
dcim_manager = DCIMManager()
BATCH_LIMIT = 25


@server_dashboard.record_once
def register_worker(state):
    state.app.cli.add_command(inventory_worker)


def get_server_manager():
    if "inventory" not in current_app.extensions:
        current_app.extensions["inventory"] = ServerDataManager(
            current_app.config["SERVERS_DATA_DIR"]
        )
    return current_app.extensions["inventory"]


@server_dashboard.get("/dashboard")
def index():
    return render_template("dashboard/index.html")


@server_dashboard.get("/api/servers")
def get_servers():
    manager = get_server_manager()
    rows, snapshot = manager.snapshot()
    view = request.args.get("view", "legacy")
    if view not in {"legacy", "summary", "analytics"}:
        raise BadRequest("Unknown inventory view")
    try:
        start = int(request.args.get("offset", 0))
        limit = int(request.args.get("limit", 100))
    except ValueError:
        raise BadRequest("Invalid pagination")
    if start < 0 or not 1 <= limit <= 250:
        raise BadRequest("Invalid pagination")
    if request.args.get("version") and request.args["version"] != snapshot["version"]:
        raise Conflict("Inventory changed during pagination")
    keys = list(rows)
    if view != "legacy" or "limit" in request.args or start:
        keys = keys[start : start + limit]
    return jsonify(
        status="success",
        data=[manager.projection(rows[key], view) for key in keys],
        snapshot=snapshot,
        deferred_batches=current_app.config.get("INVENTORY_DEFERRED_BATCHES", False),
        total=len(rows),
        offset=start,
    )


@server_dashboard.get("/api/servers/<mgmt_ip>")
def get_server(mgmt_ip):
    manager = get_server_manager()
    rows, snapshot = manager.snapshot()
    if mgmt_ip not in rows:
        raise NotFound("Server not found")
    view = request.args.get("view", "legacy")
    if view not in {"legacy", "detail"}:
        raise BadRequest("Unknown inventory view")
    return jsonify(
        status="success",
        data=manager.projection(rows[mgmt_ip], view),
        snapshot=snapshot,
    )


def request_object():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Expected a JSON object")
    return data


def validate_fields(fields):
    if (
        not isinstance(fields, list)
        or not fields
        or any(not isinstance(field, str) or field not in FIELDS for field in fields)
    ):
        raise BadRequest("Select writable server fields")
    return list(dict.fromkeys(fields))


def check_connection():
    if not dcim_manager.refresh_auth():
        raise ServiceUnavailable("DCIM authentication required")


def check_writable(row, snapshot):
    if snapshot["status"] != "fresh" or row.get("duplicate_sources"):
        raise Conflict("Resolve stale or conflicting inventory before updating DCIM")


@server_dashboard.get("/api/servers/<mgmt_ip>/dcim/analyze")
def analyze_server_dcim(mgmt_ip):
    row = get_server_manager().get_server(mgmt_ip)
    if not row:
        raise NotFound("Server not found")
    check_connection()
    result = dcim_manager.analyze_server(row)
    return jsonify(result), 502 if result.get("status") == "error" else 200


@server_dashboard.post("/api/servers/<mgmt_ip>/dcim/update")
def update_server_dcim(mgmt_ip):
    fields = validate_fields(request_object().get("fields"))
    rows, snapshot = get_server_manager().snapshot()
    if mgmt_ip not in rows:
        raise NotFound("Server not found")
    check_writable(rows[mgmt_ip], snapshot)
    require_integration_write("dcim")
    check_connection()
    result = dcim_manager.update_server(rows[mgmt_ip], fields)
    return jsonify(result), 502 if result.get("status") == "error" else 200


@server_dashboard.post("/api/servers/dcim/analyze")
def analyze_servers_dcim():
    data = request_object()
    rows, snapshot = get_server_manager().snapshot()
    if data.get("analyze_all") is True and "mgmt_ips" not in data:
        ids = list(rows)
    elif "analyze_all" not in data:
        ids = data.get("mgmt_ips")
    else:
        raise BadRequest("Choose explicit identifiers or analyze_all")
    if (
        not isinstance(ids, list)
        or not ids
        or len(ids) > BATCH_LIMIT
        or any(not isinstance(key, str) or not key.strip() for key in ids)
    ):
        raise BadRequest(f"Select 1 to {BATCH_LIMIT} servers per batch")
    return run_batch(
        "analyze", dict.fromkeys(ids), rows, snapshot, data.get("batch_id")
    )


@server_dashboard.post("/api/servers/dcim/update")
def update_servers_dcim():
    data = request_object()
    updates = data.get("updates")
    if not isinstance(updates, dict) or not 1 <= len(updates) <= BATCH_LIMIT:
        raise BadRequest(f"Select 1 to {BATCH_LIMIT} servers per batch")
    fields = {key: validate_fields(value) for key, value in updates.items()}
    require_integration_write("dcim")
    rows, snapshot = get_server_manager().snapshot()
    return run_batch("update", fields, rows, snapshot, data.get("batch_id"))


@server_dashboard.get("/api/servers/dcim/batches/<batch_id>")
def batch_status(batch_id):
    records = (
        get_db()
        .execute(
            "SELECT batch_id, server_id, action, status, result_json FROM inventory_batch_items WHERE batch_id=? AND owner=?",
            (batch_id, g.username),
        )
        .fetchall()
    )
    if not records:
        raise NotFound("Batch not found")
    capability = (
        "dcim.asset_write" if records[0]["action"] == "update" else "dcim.search"
    )
    if not allowed(capability):
        raise Forbidden()
    return jsonify(receipt(records))


def run_batch(action, items, inventory, snapshot, supplied_id):
    deferred = request.get_json().get("deferred", False)
    if not isinstance(deferred, bool):
        raise BadRequest("deferred must be a boolean")
    try:
        batch_id = str(UUID(supplied_id)) if supplied_id is not None else str(uuid4())
    except (TypeError, ValueError, AttributeError):
        raise BadRequest("Invalid batch ID")
    db = get_db()
    # Reserve this ID atomically before any external writes. Retrying a known ID cannot replay a write.
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM inventory_batch_items WHERE batch_id=? LIMIT 1", (batch_id,)
        ).fetchone():
            raise Conflict("Batch ID already exists")
        for key, fields in items.items():
            row = inventory.get(key)
            payload = {
                "row": input_record(row),
                "fields": fields,
                "writable": bool(
                    row
                    and snapshot["status"] == "fresh"
                    and not row.get("duplicate_sources")
                ),
            }
            db.execute(
                "INSERT INTO inventory_batch_items(batch_id,owner,server_id,action,status,payload_json) VALUES(?,?,?,?,?,?)",
                (
                    batch_id,
                    g.username,
                    key,
                    action,
                    "queued" if deferred else "pending",
                    json.dumps(payload),
                ),
            )
    if deferred:
        return jsonify(status="queued", batch_id=batch_id, complete=False), 202

    results = {}
    for key, fields in items.items():
        with db:
            db.execute(
                "UPDATE inventory_batch_items SET status='in_progress' WHERE batch_id=? AND server_id=?",
                (batch_id, key),
            )
        result = item_result(dcim_manager, action, inventory.get(key), fields, snapshot)
        save_result(db, batch_id, key, result)
        results[key] = result
    failed = any(item["status"] in {"error", "unknown"} for item in results.values())
    return jsonify(
        status="error" if failed else "success", batch_id=batch_id, results=results
    ), 502 if failed else 200
