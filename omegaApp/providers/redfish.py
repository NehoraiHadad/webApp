"""Read generic Redfish ComputerSystem inventory from allowlisted BMCs."""

from ..modules.redfish import ROOT, RedfishClient, reference
from .common import (
    ObservationError,
    connection,
    display_fields,
    endpoint,
    mapping,
    single,
)

NAME = "redfish"
REQUIRED = ("REDFISH_TARGETS", "REDFISH_USER", "REDFISH_PASSWORD")
SETTINGS = (*REQUIRED, "REDFISH_CA")


def inspect(asset, config):
    serial = asset["serial"].casefold()
    target = mapping(config["REDFISH_TARGETS"]).get(serial)
    if not target:
        raise ObservationError("not_found")
    with connection(config["REDFISH_CA"]) as session:
        session.auth = (config["REDFISH_USER"], config["REDFISH_PASSWORD"])
        client = RedfishClient(session, endpoint(target), session.verify)
        systems = reference(client.get(ROOT), "Systems")
        if not systems:
            raise ObservationError("unavailable")
        matches = [
            system
            for system in client.members(systems, "SerialNumber")
            if isinstance(system.get("SerialNumber"), str)
            and system["SerialNumber"].strip().casefold() == serial
        ]
    if not matches:
        raise ObservationError("identity_mismatch")
    item = single(matches)
    status = item.get("Status")
    status = status if isinstance(status, dict) else {}
    observed = {
        "serial": item["SerialNumber"],
        "name": item.get("HostName") or item.get("Name") or asset["serial"],
        "manufacturer": item.get("Manufacturer"),
        "model": item.get("Model"),
        "bios_version": item.get("BiosVersion"),
        "power_state": item.get("PowerState"),
        "health": status.get("HealthRollup") or status.get("Health"),
    }
    return display_fields(observed)
