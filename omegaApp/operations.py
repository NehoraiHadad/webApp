"""Local readiness and operator visibility, with no outbound service requests."""

import sqlite3
from pathlib import Path

import click
from flask import Blueprint, current_app, jsonify
from flask.cli import with_appcontext

from .db import get_db
from .migrations.upgrade import SCHEMA_VERSION
from .modules.redfish import RedfishError
from .security import INTEGRATIONS, integration_write_allowed

operations = Blueprint("operations", __name__)


def schema_status():
    try:
        database = current_app.config["DATABASE"]
        installed = (
            get_db().execute("PRAGMA user_version").fetchone()[0]
            if database == ":memory:" or Path(database).is_file()
            else None
        )
    except sqlite3.Error:
        installed = None
    return {
        "installed": installed,
        "required": SCHEMA_VERSION,
        "ready": installed == SCHEMA_VERSION,
    }


def integration_status():
    cfg = current_app.config
    dcim = current_app.extensions["dcim_transport"]
    dell = current_app.extensions["dell_inventory"]
    configured = {
        "ucs": all(
            cfg.get(k) for k in ("IP_CENTRAL", "USER_NAME_CENTRAL", "PASSWORD_CENTRAL")
        ),
        "dell": dell.configured,
        "dcim": bool(dcim.base and cfg.get("DCIM_USER") and cfg.get("DCIM_PASSWORD")),
        "jira": bool(
            cfg.get("JIRA_SERVER")
            and cfg.get("JIRA_API_TOKEN")
            and (cfg.get("JIRA_DEPLOYMENT") == "data_center" or cfg.get("JIRA_EMAIL"))
        ),
        "model": bool(cfg.get("MODEL_URL") and cfg.get("MODEL_NAME")),
    }
    status = {}
    for key, ready in configured.items():
        write = key in INTEGRATIONS and ready and integration_write_allowed(key)
        status[key] = {"configured": ready, "write_enabled": write}
    status["dell"]["target_count"] = len(dell.targets)
    if dell.config_error:
        status["dell"]["state"] = "configuration_error"
    if getattr(dcim, "contract_error", None):
        status["dcim"].update(
            configured=False, write_enabled=False, state="contract_error"
        )
    elif dcim.base:
        status["dcim"]["api_version"] = getattr(dcim.search_contract, "version", None)
    return status


def queue_summary(db, sql):
    return {row[0]: row[1] for row in db.execute(sql)}


@operations.get("/health/ready")
def readiness():
    ready = schema_status()["ready"]
    return jsonify(
        status="ready" if ready else "schema_unavailable"
    ), 200 if ready else 503


@operations.get("/api/operations/status")
def operational_status():
    schema = schema_status()
    result = {"database": schema, "integrations": integration_status()}
    if schema["ready"]:
        db = get_db()
        result["queues"] = {
            "automations": queue_summary(
                db, "SELECT status, COUNT(*) FROM automations GROUP BY status"
            ),
            "firmware_sync": queue_summary(
                db, "SELECT status, COUNT(*) FROM firmware_sync GROUP BY status"
            ),
            "panel_sync": queue_summary(
                db, "SELECT state, COUNT(*) FROM panel_sync GROUP BY state"
            ),
            "inventory_batches": queue_summary(
                db, "SELECT status, count(*) FROM inventory_batch_items GROUP BY status"
            ),
            "jira_creations": queue_summary(
                db, "SELECT state, COUNT(*) FROM jira_creations GROUP BY state"
            ),
        }
        run = db.execute(
            "SELECT finished_at, scope, coverage, asset_count FROM panel_import_state WHERE id=1"
        ).fetchone()
        result["panel_inventory"] = dict(run) if run is not None else None
        result["worker_heartbeats"] = [
            dict(row)
            for row in db.execute(
                "SELECT worker,last_seen_at FROM worker_heartbeats ORDER BY worker"
            )
        ]
        result["active_workers"] = [
            dict(row)
            for row in db.execute(
                "SELECT status, phase, max(heartbeat_at) AS last_heartbeat, count(*) AS jobs "
                "FROM automations WHERE status IN ('queued','running','stopping','recovery_required') "
                "GROUP BY status, phase ORDER BY status, phase"
            )
        ]
    return jsonify(result)


@click.command("database-status")
@with_appcontext
def database_status():
    """Report whether the installed database schema can serve requests."""
    status = schema_status()
    click.echo(
        f"Installed schema: {status['installed']}. Required: {status['required']}."
    )
    if not status["ready"]:
        raise click.ClickException(
            "Run init-db after backing up the configured database"
        )


@click.command("integration-check")
@click.argument("service", type=click.Choice(("ucs", "dell", "jira", "dcim")))
@click.option("--target", help="Check only this Dell iDRAC alias.")
@with_appcontext
def integration_check(service, target):
    """Check one configured external connection using a read-only request."""
    if target and service != "dell":
        raise click.UsageError("--target is available for Dell check only")
    if service == "dell":
        check_dell(target)
        return
    if not integration_status()[service]["configured"]:
        raise click.ClickException(f"{service} is not configured")
    try:
        if service == "ucs":
            from .modules.update_firmware_server import inventory_handle

            with inventory_handle() as handle:
                domains = handle.query_classid("ExtpolClient") or ()
            details = f"registered domains visible: {len(domains)}"
        elif service == "jira":
            from .modules.jira_integration import JiraIntegration

            result = JiraIntegration().get_current_user()
            if not result.get("success"):
                raise OSError("Jira identity check failed")
            details = "service account authenticated"
        else:
            from .modules.dcim_client import DCIMClient

            assets = DCIMClient().get_all_assets(limit=1, type="server")
            details = f"asset search returned {len(assets)} result(s)"
    except Exception as exc:
        raise click.ClickException(
            f"{service} read check failed ({type(exc).__name__})"
        ) from exc
    click.echo(f"{service} read check OK. {details}.")


def check_dell(alias):
    inventory = current_app.extensions["dell_inventory"]
    if inventory.config_error:
        raise click.ClickException("Dell iDRAC target configuration is invalid")
    if not inventory.configured:
        raise click.ClickException("Dell iDRAC is not configured")
    if alias:
        target = inventory.targets.get(alias.lower())
        if target is None:
            raise click.ClickException("Unknown Dell iDRAC alias")
        targets = (target,)
    else:
        targets = inventory.targets.values()
    failures = 0
    for target in targets:
        try:
            report = inventory.read(target)
        except RedfishError as error:
            failures += 1
            click.echo(
                f"{target.alias}: Dell read check failed ({error.code})", err=True
            )
            continue
        state = report["firmware_status"]
        click.echo(
            f"{target.alias}: Dell system identity verified. "
            f"Firmware inventory: {state} ({len(report['firmware'])} entries)."
        )
        if state != "complete":
            failures += 1
    if failures:
        raise click.ClickException(f"Dell read checks incomplete: {failures}")
