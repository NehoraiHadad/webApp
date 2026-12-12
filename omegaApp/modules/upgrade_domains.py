"""Read-only resource overlap checks for the firmware queue."""

import json
import re
import unicodedata

from flask import current_app

from ..asset_registry import PLACEHOLDERS, valid_serial
from .firmware import fingerprint


def _name(value):
    """Normalize operator labels without accepting placeholders as distinct resources."""
    if not isinstance(value, str):
        raise TypeError("Missing resource name")
    name = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    if (
        not name
        or name in PLACEHOLDERS
        or name in {"?", "unassigned", "unspecified", "tbd", "missing", "not set"}
        or len(name) > 512
        or not re.fullmatch(r"[\w./: -]+", name)
        or not any(char.isalnum() for char in name)
    ):
        raise ValueError("Unknown resource name")
    return name


def _reviewed(serial):
    mapping = current_app.config.get("UPGRADE_DOMAINS")
    if not isinstance(mapping, dict):
        return None
    matches = [
        group
        for key, group in mapping.items()
        if valid_serial(key) and _name(key) == serial
    ]
    if len(matches) != 1 or not isinstance(matches[0], list) or not matches[0]:
        return None
    resources = set()
    for label in matches[0]:
        if not isinstance(label, str):
            return None
        kind, _, identity = label.partition(":")
        kind = _name(kind)
        if not re.fullmatch(r"[a-z][a-z0-9_.-]*", kind):
            return None
        resources.add(kind + ":" + _name(identity))
    return resources


def _ucs(plan, asset, server_dn):
    if plan.get("provider", "ucs") != "ucs" or asset["dell_tag"]:
        return None
    if asset["ucs_dn"] and _name(asset["ucs_dn"]) != server_dn:
        return None
    # UCS Central service profiles and templates are global. Hardware numbering
    # is local to the registered UCS domain. Bundle references are read only.
    domain = _name(plan["domain"])
    resources = {"ucs-profile:" + _name(plan["profile_dn"])}
    if plan["server_type"] == "ComputeBlade":
        match = re.search(r"(?:^|/)sys/chassis-([0-9]+)/blade-([0-9]+)$", server_dn)
        if not match or not int(match[1]) or not int(match[2]):
            return None
        resources.add(f"ucs-chassis:{domain}:{int(match[1])}")
    elif plan["server_type"] == "ComputeRackUnit":
        match = re.search(r"(?:^|/)sys/rack-unit-([0-9]+)$", server_dn)
        if not match or not int(match[1]):
            return None
        resources.add(f"ucs-rack-unit:{domain}:{int(match[1])}")
    else:
        return None

    if plan["template"] != "":
        _name(plan["template"])
        resources.add("ucs-profile:" + _name(plan["template_policy"]["dn"]))
    elif plan.get("template_policy") is not None:
        return None
    return resources


def domains(db, job):
    """Return exclusive resource keys, or None when the job must run alone.

    Reviewed per-serial mappings cover dependencies outside the hardware
    inventory, e.g. virtualization clusters, redundant pairs and power feeds.
    """
    try:
        if not valid_serial(job["serial_number"]):
            return None
        serial = _name(job["serial_number"])
        reviewed = _reviewed(serial)
        if not reviewed:
            return None
        plan = json.loads(job["plan_json"])
        if not valid_serial(plan["serial"]) or _name(plan["serial"]) != serial:
            return None
        asset = db.execute(
            """SELECT location, ucs_dn, dell_tag FROM assets
               WHERE serial=? COLLATE NOCASE AND status='active'""",
            (job["serial_number"].strip(),),
        ).fetchone()
        if not asset:
            return None
        # An unqualified rack label must also overlap a qualified observation
        # with the same label. Missing site/room cannot split one physical rack.
        rack = _name(json.loads(asset["location"])["rack"])
        server_dn = _name(plan["server_dn"])
        if job["automation_type"] == "dell_upgrade":
            if plan["provider"] != "dell" or asset["ucs_dn"]:
                return None
            if asset["dell_tag"] and _name(asset["dell_tag"]) != serial:
                return None
            hardware = {"idrac:" + server_dn}
        elif job["automation_type"] == "server_upgrade":
            hardware = _ucs(plan, asset, server_dn)
        else:
            return None
        if not hardware:
            return None
        return frozenset(reviewed | hardware | {"serial:" + serial, "rack:" + rack})
    except (KeyError, IndexError, TypeError, ValueError, RecursionError):
        # A malformed/legacy plan or a partial dependency review is never proof
        # of independence. The queue's serial execution path still applies.
        return None


def approval_evidence(db, group, job):
    """Pin each job separately so completed peers do not invalidate a later batch."""
    policy = (
        "id",
        "owner",
        "name",
        "mode",
        "parallel_limit",
        "wave_size",
        "starts",
        "ends",
        "cooldown",
        "jira_key",
        "reason",
    )
    fields = (
        "instance_id",
        "serial_number",
        "data",
        "wave_no",
        "automation_type",
        "attempt",
        "plan_fingerprint",
        "plan_expires_at",
        "plan_json",
    )
    config = current_app.config
    return fingerprint(
        {
            "campaign": {key: group[key] for key in policy},
            "job": {key: job[key] for key in fields},
            "domains": sorted(domains(db, job) or ()),
            "jira_statuses": config["UPGRADE_JIRA_APPROVED_STATUSES"],
            "vmware_minimum": config["UPGRADE_VMWARE_MIN_REMAINING"],
        }
    )
