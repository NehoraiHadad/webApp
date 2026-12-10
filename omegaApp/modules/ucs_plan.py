"""Read-only, deterministic planning for a single UCS service profile."""

import hashlib
import json
import re
from datetime import date

from flask import current_app


class ReviewRequired(ValueError):
    """Hardware facts or local compatibility policy need operator review."""

    def __init__(self, message, observations=None):
        super().__init__(message)
        self.observations = observations


def server_matches(handle, criteria, query):
    if not isinstance(query, str) or not re.fullmatch(r"[\w. /:-]{1,160}", query):
        raise ValueError("Invalid server identifier")
    if criteria == "name":
        filter_str = rf'(usr_lbl, ".*\b{re.escape(query)}\b$", type="re")'
    else:
        field = {"serial_number": "serial", "location": "name"}[criteria]
        filter_str = f'({field},"{query}", type="eq")'
    for kind in ("ComputeRackUnit", "ComputeBlade"):
        for server in handle.query_classid(kind, filter_str=filter_str) or ():
            if (
                criteria == "name"
                or getattr(server, field, "").casefold() == query.casefold()
            ):
                yield kind, server


def get_firmware_version(handle, server_dn):
    rows = handle.query_children(in_dn=server_dn, class_id="FirmwareStatus") or ()
    if len(rows) > 1:
        raise ReviewRequired("Multiple firmware status records for this server")
    return getattr(rows[0], "package_version", None) if rows else None


def fingerprint(plan):
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def required(obj, field):
    value = getattr(obj, field, None)
    if not isinstance(value, str) or not value.strip():
        raise ReviewRequired(f"Inventory is missing {field}")
    return value


def verify_health(handle, server, profile):
    for obj in (server, profile):
        state = required(obj, "oper_state")
        if state.casefold() not in {"ok", "operable", "up", "associated"}:
            raise ReviewRequired(f"Object {obj.dn} is in state {state}")
        dn = required(obj, "dn")
        if not re.fullmatch(r"[\w./:-]+", dn):
            raise ReviewRequired("Cannot scope fault lookup for the managed object")
        faults = (
            handle.query_classid(
                "FaultInst", filter_str=f'(dn,"^{re.escape(dn)}/.*", type="re")'
            )
            or ()
        )
        if any(required(f, "severity") in {"critical", "major"} for f in faults):
            raise ReviewRequired(f"Active major or critical fault on {obj.dn}")


def template_snapshot(handle, profile, target_dn):
    if not profile.src_templ_name:
        return None
    template_dn = required(profile, "oper_src_templ_name")
    template = handle.query_dn(template_dn)
    kind = required(template, "type")
    if kind not in {"initial-template", "updating-template"}:
        raise ReviewRequired("Cannot verify the source template type")
    policy = getattr(template, "oper_host_fw_policy_name", None)
    if kind == "updating-template" and policy != target_dn:
        raise ReviewRequired(
            "Reattaching the updating template could replace the approved firmware policy"
        )
    return {"dn": template_dn, "type": kind, "effective_policy": policy}


def component_readings(handle, server_dn, components):
    readings = []
    if not isinstance(components, list) or not components:
        raise ReviewRequired("The rule must specify the expected component versions")
    for component in components:
        path = component.get("relative_dn", "") if isinstance(component, dict) else ""
        if not re.fullmatch(r"[\w:-]+(?:/[\w:-]+)*", path) or not component.get(
            "target_version"
        ):
            raise ReviewRequired("Invalid component definition in compatibility rule")
        observed = required(handle.query_dn(f"{server_dn}/{path}"), "version")
        readings.append({**component, "observed": observed})
    return readings


def build_plan(handle, job):
    matches = list(
        server_matches(handle, "serial_number", job["serial_number"].strip())
    )
    if len(matches) != 1:
        raise ReviewRequired("The serial must match exactly one physical server")
    kind, server = matches[0]
    server_dn = required(server, "dn")
    profile_dn = required(server, "assigned_to_dn")
    profile = handle.query_dn(profile_dn)
    if required(profile, "dn") != profile_dn or required(profile, "pn_dn") != server_dn:
        raise ReviewRequired("Service profile association cannot be verified")
    if required(profile, "type") != "instance":
        raise ReviewRequired(
            "Only an assigned individual service profile can be upgraded"
        )
    verify_health(handle, server, profile)
    ack = handle.query_dn(profile_dn + "/ack")
    if ack is not None and required(ack, "oper_state") not in {
        "applied",
        "none",
        "untriggered",
        "expired",
    }:
        raise ReviewRequired(
            "An existing maintenance activity is pending for this service profile"
        )
    domain = required(profile, "domain")
    domains = [
        d for d in handle.query_classid("ExtpolClient") or () if d.name == domain
    ]
    if len(domains) != 1:
        raise ReviewRequired("Cannot identify the registered UCS domain")
    if (
        required(domains[0], "connection_state") != "connected"
        or required(domains[0], "oper_state") != "registered"
    ):
        raise ReviewRequired(
            "The domain must be connected and registered with UCS Central"
        )
    facts = {
        "model": required(server, "model"),
        "domain_version": required(domains[0], "version"),
        "source_version": get_firmware_version(handle, server_dn),
        "target_package": job["data"],
        "maintenance_policy": required(profile, "oper_maint_policy_name"),
    }
    maintenance = handle.query_dn(facts["maintenance_policy"])
    if required(maintenance, "uptime_disr") != "user-ack":
        raise ReviewRequired(
            "The effective maintenance policy must require a user acknowledgement"
        )
    if not facts["source_version"]:
        raise ReviewRequired("Current firmware bundle is unknown")
    identity = {
        **facts,
        "server_dn": server_dn,
        "serial": required(server, "serial"),
        "server_type": kind,
        "domain": domain,
        "profile_dn": profile_dn,
        "template": profile.src_templ_name or "",
        "profile_health": profile.oper_state,
        "server_health": server.oper_state,
        "domain_connection": domains[0].connection_state,
        "current_policy": profile.host_fw_policy_name or "",
        "scope": "Single assigned service profile",
    }
    rules = current_app.config.get("UCS_COMPATIBILITY_RULES", [])
    rules = [
        r
        for r in rules
        if isinstance(r, dict) and all(r.get(k) == v for k, v in facts.items())
    ]
    if len(rules) != 1:
        raise ReviewRequired(
            "No unique approved rule matches this model, domain, maintenance policy and upgrade",
            identity,
        )
    rule = rules[0]
    try:
        reviewed = date.fromisoformat(rule["reviewed_on"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ReviewRequired("Compatibility rule is missing a review date") from exc
    if reviewed > date.today() or not rule.get("source") or not rule.get("outage"):
        raise ReviewRequired(
            "Compatibility rule requires a source and outage description"
        )
    packages = handle.query_classid("FirmwareComputeHostPack") or ()
    bundle_field = (
        "blade_bundle_version" if kind == "ComputeBlade" else "rack_bundle_version"
    )
    steps = []
    for expected in rule.get("steps", []):
        if not isinstance(expected, dict) or not expected.get("version"):
            raise ReviewRequired("Compatibility rule has an incomplete firmware step")
        matching = [p for p in packages if p.name == expected.get("package")]
        if (
            len(matching) != 1
            or required(matching[0], bundle_field) != expected["version"]
        ):
            raise ReviewRequired(
                "Approved package and version do not match UCS inventory"
            )
        steps.append(
            {
                "package": matching[0].name,
                "version": expected["version"],
                "dn": required(matching[0], "dn"),
            }
        )
    if not steps or steps[-1]["package"] != facts["target_package"]:
        raise ReviewRequired("The approved path must end at the requested package")
    if len({s["version"] for s in steps}) != len(steps):
        raise ReviewRequired("The approved path repeats a firmware bundle")
    template = profile.src_templ_name or ""
    if template and rule.get("allow_profile_detach") is not True:
        raise ReviewRequired("Template detachment requires explicit policy approval")
    return {
        **identity,
        "template_policy": template_snapshot(handle, profile, steps[-1]["dn"]),
        "steps": steps,
        "components": component_readings(handle, server_dn, rule.get("components")),
        "source": rule["source"],
        "reviewed_on": rule["reviewed_on"],
        "outage": rule["outage"],
    }
