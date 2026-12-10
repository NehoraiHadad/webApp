"""Durable DCIM comparison and update batches backed by the application's SQLite database."""

import json
import time
from collections import Counter

import click
from filelock import FileLock
from flask import current_app
from flask.cli import with_appcontext

from ..db import get_db
from ..worker_status import heartbeat
from ..security import integration_write_allowed, permissions_for

ACTIVE = {"pending", "in_progress", "queued", "processing"}


def input_record(row):
    if row is None:
        return None
    return {
        key: row.get(key)
        for key in ("mgmt_ip", "hostname", "serial", "location", "model", "vendor")
    }


def save_result(db, batch_id, key, result):
    with db:
        db.execute(
            "UPDATE inventory_batch_items SET status=?, result_json=? WHERE batch_id=? AND server_id=?",
            (result["status"], json.dumps(result), batch_id, key),
        )


def item_result(manager, action, row, fields, snapshot):
    if row is None:
        return {"status": "error", "error": "Unknown server"}
    if action == "update" and (
        snapshot["status"] != "fresh" or row.get("duplicate_sources")
    ):
        return {"status": "error", "error": "Stale or conflicting inventory"}
    if not manager.refresh_auth():
        return {"status": "error", "error": "DCIM authentication required"}
    if action == "analyze":
        return manager.analyze_server(row)
    return manager.update_server(row, fields)


def receipt(records):
    statuses = Counter(r["status"] for r in records)
    results = {
        r["server_id"]: json.loads(r["result_json"])
        if r["result_json"]
        else {"status": r["status"]}
        for r in records
    }
    return {
        "batch_id": records[0]["batch_id"],
        "action": records[0]["action"],
        "results": results,
        "complete": not ACTIVE.intersection(statuses),
        "counts": dict(statuses),
    }


def process_queued_item(db, manager, inventory):
    with db:
        db.execute("BEGIN IMMEDIATE")
        job = db.execute(
            "SELECT * FROM inventory_batch_items WHERE status='queued' ORDER BY created_at, rowid LIMIT 1"
        ).fetchone()
        if job is None:
            return False
        key = job["server_id"]
        db.execute(
            "UPDATE inventory_batch_items SET status='processing' WHERE batch_id=? AND server_id=?",
            (job["batch_id"], key),
        )
    try:
        payload = json.loads(job["payload_json"])
        account = current_app.config["ACCOUNTS"].get(job["owner"], {})
        write = job["action"] == "update"
        capability = "dcim.asset_write" if write else "dcim.search"
        rows, snapshot = inventory.snapshot()
        row = rows.get(key)
        if account.get("role") not in {
            "admin",
            "operator",
            "reader",
        } or capability not in permissions_for(account):
            result = {"status": "error", "error": "Permission no longer granted"}
        elif write and not integration_write_allowed("dcim"):
            result = {"status": "error", "error": "DCIM writes are disabled"}
        elif payload["row"] != input_record(row) or (write and not payload["writable"]):
            result = {
                "status": "error",
                "error": "Inventory changed or conflicted since submission",
            }
        else:
            result = item_result(
                manager, job["action"], row, payload["fields"], snapshot
            )
    except Exception:
        current_app.logger.exception("Inventory batch processing interrupted")
        result = {
            "status": "unknown" if job["action"] == "update" else "error",
            "error": "Check the outcome in DCIM before issuing another update",
        }
    save_result(db, job["batch_id"], key, result)
    return True


@click.command("inventory-worker")
@click.option("--once", is_flag=True, help="Drain the currently queued items and exit.")
@with_appcontext
def inventory_worker(once):
    """Process deferred dashboard DCIM batches; interrupted writes require reconciliation."""
    from ..routes.server_dashboard import dcim_manager, get_server_manager

    db = get_db()
    with FileLock(
        str(current_app.config["DATABASE"]) + ".inventory-worker.lock", timeout=0
    ):
        with db:
            db.execute(
                "UPDATE inventory_batch_items SET status='queued' WHERE status='processing' AND action='analyze'"
            )
            db.execute(
                "UPDATE inventory_batch_items SET status='unknown', result_json=? WHERE status='processing' AND action='update'",
                (
                    json.dumps(
                        {
                            "status": "unknown",
                            "error": "Worker interrupted. Verify the change in DCIM.",
                        }
                    ),
                ),
            )
        while True:
            heartbeat("inventory")
            if process_queued_item(db, dcim_manager, get_server_manager()):
                continue
            if once:
                return
            time.sleep(1)
