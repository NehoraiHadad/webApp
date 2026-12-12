"""Inventory for explicitly configured Dell iDRAC endpoints."""

import json
import re
from contextlib import contextmanager
from dataclasses import dataclass

import requests

from .redfish import ROOT, RedfishClient, RedfishError, https_url, reference

ALIAS = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
TAG = re.compile(r"[a-zA-Z0-9]{1,32}")


@dataclass(frozen=True)
class Target:
    alias: str
    origin: str
    service_tag: str


def targets_from(value):
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise TypeError("Expected an object of iDRAC targets")
    targets = {}
    tags = set()
    for alias, entry in value.items():
        if not (
            isinstance(alias, str)
            and ALIAS.fullmatch(alias)
            and isinstance(entry, dict)
            and set(entry) == {"url", "service_tag"}
        ):
            raise ValueError("Invalid iDRAC target")
        tag = entry["service_tag"]
        if not isinstance(tag, str) or not TAG.fullmatch(tag) or tag.lower() in tags:
            raise ValueError("Missing, invalid or duplicate Dell Service Tag")
        address = https_url(entry["url"])
        if address.path not in ("", "/") or address.query or alias.lower() in targets:
            raise ValueError("Expected a unique alias and an HTTPS iDRAC origin")
        targets[alias.lower()] = Target(alias, f"https://{address.netloc}", tag)
        tags.add(tag.lower())
    return targets


def text(value):
    return value.strip()[:256] or None if isinstance(value, str) else None


def firmware_reading(item):
    identity = text(item.get("Id"))
    name = text(item.get("Name")) or identity
    if not name:
        raise RedfishError("invalid_response")
    prefix = (identity or "").partition("-")[0].casefold()
    return {
        "name": name,
        "version": text(item.get("Version")),
        "scope": prefix if prefix in {"installed", "previous", "available"} else None,
    }


def firmware_inventory(client, root):
    items = []
    try:
        update = reference(root, "UpdateService")
        collection = (
            reference(client.get(update), "FirmwareInventory") if update else None
        )
        if not collection:
            return "unsupported", items
        for item in client.members(collection, "Version"):
            items.append(firmware_reading(item))
    except RedfishError:
        return ("partial" if items else "unavailable"), items
    return "complete", items


class DellInventory:
    def __init__(self, config):
        self.auth = (config.get("DELL_IDRAC_USER"), config.get("DELL_IDRAC_PASSWORD"))
        self.ca = config.get("DELL_IDRAC_CA") or True
        self.config_error = False
        try:
            self.targets = targets_from(config.get("DELL_IDRAC_TARGETS", {}))
            if config.get("DELL_IDRAC_CA") is False:
                raise ValueError("iDRAC TLS verification is required")
        except (TypeError, ValueError, RecursionError):
            self.targets = {}
            self.config_error = True
        self.by_tag = {
            target.service_tag.lower(): target for target in self.targets.values()
        }

    @property
    def configured(self):
        return bool(self.targets and all(isinstance(v, str) and v for v in self.auth))

    def find(self, criteria, query):
        index = self.by_tag if criteria == "serial_number" else self.targets
        target = index.get(query.lower())
        return self.read(target) if target else None

    @contextmanager
    def connection(self, target):
        with requests.Session() as session:
            session.auth = self.auth
            client = RedfishClient(session, target.origin, self.ca)
            yield client

    @contextmanager
    def system(self, target, *, require_single=False):
        with self.connection(target) as client:
            root = client.get(ROOT)
            systems = reference(root, "Systems")
            if not systems:
                raise RedfishError("invalid_response")
            servers = list(client.members(systems, "SerialNumber"))
            # SimpleUpdate is controller-wide. A matching Service Tag alone
            # cannot scope a write on a controller managing several systems.
            if require_single and len(servers) != 1:
                raise RedfishError("ambiguous_target")
            matching = [
                system
                for system in servers
                if isinstance(system.get("SerialNumber"), str)
                and system["SerialNumber"].strip().casefold()
                == target.service_tag.casefold()
            ]
            if len(matching) != 1:
                raise RedfishError("identity_mismatch")
            system = matching[0]
            manufacturer = text(system.get("Manufacturer"))
            if not manufacturer or not manufacturer.casefold().startswith("dell"):
                raise RedfishError("identity_mismatch")
            yield client, root, system

    def read(self, target):
        with self.system(target) as (client, root, system):
            status = system.get("Status")
            status = status if isinstance(status, dict) else {}
            firmware_status, firmware = firmware_inventory(client, root)
            return {
                "provider": "dell",
                "id": target.alias,
                "name": text(system.get("HostName")) or target.alias,
                "serial": target.service_tag,
                "manufacturer": text(system["Manufacturer"]),
                "model": text(system.get("Model")),
                "health": text(status.get("HealthRollup"))
                or text(status.get("Health")),
                "state": text(status.get("State")),
                "power_state": text(system.get("PowerState")),
                "bios_version": text(system.get("BiosVersion")),
                "firmware_status": firmware_status,
                "firmware": firmware,
            }
