"""Reviewed Dell Windows DUPs over iDRAC SimpleUpdate. Never initiate a reset."""

import asyncio
import re
import time
from contextlib import contextmanager
from datetime import date

from flask import current_app

from ..automation_journal import heartbeat, record_event
from ..db import get_db
from ..security import require_integration_write
from .firmware import (
    RecoveryRequired,
    ReviewRequired,
    StopRequested,
    fingerprint,
    validate_approval,
)
from .redfish import SIMPLE_UPDATE, RedfishError, https_url, reference

PUBLIC_FIELDS = ("name", "model", "component", "source_version", "version")
REQUIRED_FIELDS = (*PUBLIC_FIELDS, "image_uri", "source", "reviewed_on", "outage")


def _packages():
    """An operator selects a name. Only deployment configuration supplies URLs."""
    catalog = current_app.config.get("DELL_FIRMWARE_PACKAGES", [])
    if not isinstance(catalog, list):
        raise ReviewRequired("Invalid Dell package catalog")
    packages = {}
    for entry in catalog:
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(field), str)
            or not entry[field].strip()
            or entry[field] != entry[field].strip()
            for field in REQUIRED_FIELDS
        ):
            raise ReviewRequired("Incomplete Dell package review")
        try:
            reviewed = date.fromisoformat(entry["reviewed_on"])
            uri = https_url(entry["image_uri"])
        except ValueError as error:
            raise ReviewRequired("Invalid Dell package URL or review date") from error
        if (
            reviewed > date.today()
            or entry["name"] in packages
            or entry["source_version"] == entry["version"]
            or uri.query
            or not re.fullmatch(r"/[a-zA-Z0-9_./-]+\.(?i:exe)", uri.path)
            or any(part in (".", "..", "") for part in uri.path[1:].split("/"))
        ):
            raise ReviewRequired(
                "Expected a unique reviewed Dell upgrade and HTTPS DUP"
            )
        packages[entry["name"]] = dict(entry)
    return packages


def list_packages():
    try:
        packages = _packages()
    except ReviewRequired:
        return []
    return [{k: entry[k] for k in PUBLIC_FIELDS} for entry in packages.values()]


def _observe(client, root, system, package):
    health = system.get("Status")
    if (
        system.get("Model") != package["model"]
        or not isinstance(health, dict)
        or health.get("State") != "Enabled"
        or health.get("Health") != "OK"
        or health.get("HealthRollup", "OK") != "OK"
    ):
        raise ReviewRequired("Dell model or server health does not match the review")
    service = client.get(reference(root, "UpdateService"))
    if service.get("ServiceEnabled") is False:
        raise ReviewRequired("Redfish UpdateService is disabled")
    collection = reference(service, "FirmwareInventory")
    if not collection:
        raise ReviewRequired("Dell firmware inventory is unavailable")
    matches = [
        item
        for item in client.members(collection, "Version")
        if item.get("Name") == package["component"]
        and str(item.get("Id")).casefold().startswith("installed-")
    ]
    if len(matches) != 1 or not matches[0].get("Version"):
        raise ReviewRequired("Expected one installed Dell component with a version")
    return service, matches[0]


def _plan(client, target, root, system, package):
    service, component = _observe(client, root, system, package)
    actions = service.get("Actions")
    action = (
        actions.get("#UpdateService.SimpleUpdate")
        if isinstance(actions, dict)
        else None
    )
    if not isinstance(action, dict):
        raise ReviewRequired("iDRAC SimpleUpdate is unavailable")
    protocols = action.get("TransferProtocol@Redfish.AllowableValues")
    if (
        client.resource_url(action.get("target")) != client.resource_url(SIMPLE_UPDATE)
        or not isinstance(protocols, list)
        or "HTTPS" not in protocols
        or component.get("Updateable") is not True
        or component["Version"] != package["source_version"]
    ):
        raise ReviewRequired(
            "Unsupported HTTPS update or incompatible installed version"
        )
    return {
        "provider": "dell",
        "server_dn": target.alias,
        "serial": target.service_tag,
        "model": package["model"],
        "component": package["component"],
        "component_id": component["Id"],
        "source_version": component["Version"],
        "target_package": package["name"],
        "target_version": package["version"],
        "steps": [{"package": package["name"], "version": package["version"]}],
        "source": package["source"],
        "reviewed_on": package["reviewed_on"],
        "outage": package["outage"],
        "apply_time": "OnReset",
        "delivery_fingerprint": fingerprint([target.origin, package["image_uri"]]),
    }


@contextmanager
def _preflight(job):
    inventory = current_app.extensions["dell_inventory"]
    target = inventory.by_tag.get(job["serial_number"].strip().lower())
    package = _packages().get(job["data"])
    if not inventory.configured or not target or not package:
        raise ReviewRequired("Dell target or approved package is unavailable")
    with inventory.system(target, require_single=True) as (client, root, system):
        plan = _plan(client, target, root, system, package)
        yield inventory, target, package, client, plan


def build_plan(job):
    try:
        with _preflight(job) as (_, _, _, _, plan):
            return plan
    except RedfishError as error:
        raise ReviewRequired(f"Dell inventory unavailable ({error.code})") from error


def _check_running(job_id):
    row = (
        get_db()
        .execute("SELECT status FROM automations WHERE instance_id=?", (job_id,))
        .fetchone()
    )
    if not row or row["status"] != "running":
        raise StopRequested()


def _journal(job_id, phase, message):
    with get_db() as db:
        record_event(db, job_id, phase, message)


def _submit(job, client, plan, package):
    job_id = job["instance_id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _check_running(job_id)
        validate_approval(job, plan)
        if current_app.config.get("DELL_WRITE_ENABLED") is not True:
            raise ReviewRequired("Dell firmware updates are disabled")
        require_integration_write("dell")
        record_event(db, job_id, "dell_update_intent", "Submit approved DUP on reset")
    try:
        task = client.simple_update(package["image_uri"])
    except RedfishError as error:
        raise RecoveryRequired("Check iDRAC before retrying the update") from error
    _journal(job_id, "dell_update_accepted", f"Tracking {task}")
    return task


def _task_state(data, task):
    task_id = task.rsplit("/", 1)[1]
    if data.get("Id", task_id) != task_id:
        raise RecoveryRequired("Dell task identity changed")
    state = data.get("TaskState")
    oem = data.get("Oem") or {}
    dell = oem.get("Dell") or {}
    job_state = dell.get("JobState")
    if (
        data.get("TaskStatus") not in (None, "OK")
        or state
        not in {
            "New",
            "Starting",
            "Running",
            "Pending",
            "Suspended",
            "Stopping",
            "Service",
            "UserIntervention",
            "Completed",
        }
        or job_state in {"Failed", "CompletedWithErrors", "Cancelled"}
        or (state == "Completed" and job_state not in (None, "Completed"))
    ):
        raise RecoveryRequired("Dell update task failed or needs inspection")
    if state == "UserIntervention" or job_state == "Scheduled":
        return "waiting_reset"
    return state


async def _monitor(job_id, inventory, target, package, task):
    deadline = time.monotonic() + current_app.config.get("FIRMWARE_TIMEOUT", 3600)
    waiting_reset = False
    while time.monotonic() < deadline:
        _check_running(job_id)
        heartbeat(job_id)
        try:
            with inventory.connection(target) as client:
                state = _task_state(client.get(task), task)
            if state == "waiting_reset" and not waiting_reset:
                waiting_reset = True
                message = (
                    "Inspect iDRAC and perform the approved manual restart if needed"
                )
                _journal(job_id, "dell_waiting_reset", message)
                yield {"message": message}
            if state == "Completed":
                with inventory.system(target, require_single=True) as (
                    client,
                    root,
                    system,
                ):
                    _, installed = _observe(client, root, system, package)
                if installed["Version"] != package["version"]:
                    raise RecoveryRequired("Installed Dell version differs from target")
                _check_running(job_id)
                message = f"Verified {package['component']} {installed['Version']} and server health"
                _journal(job_id, "verified", message)
                yield {"progress": 100, "message": message}
                return
        except RedfishError as error:
            # iDRAC itself can briefly go offline during a controller update.
            if error.code not in {"network", "upstream", "rate_limited"}:
                raise
        await asyncio.sleep(5)
    raise RecoveryRequired("Timed out waiting for Dell task and firmware verification")


async def upgrade_firmware(job):
    job_id = job["instance_id"]
    try:
        with _preflight(job) as (inventory, target, package, client, plan):
            task = _submit(job, client, plan, package)
    except RedfishError as error:
        raise ReviewRequired(f"Cannot verify Dell inventory ({error.code})") from error
    try:
        yield {"progress": 10, "message": "Dell firmware update accepted"}
        async for update in _monitor(job_id, inventory, target, package, task):
            yield update
    except RecoveryRequired:
        raise
    except StopRequested as error:
        raise RecoveryRequired(
            "Stopped after submission. Inspect the iDRAC job"
        ) from error
    except Exception as error:
        raise RecoveryRequired("Could not verify Dell firmware and health") from error
