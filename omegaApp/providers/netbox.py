"""NetBox DCIM device placement and primary IP addresses by hardware identity."""

from .common import connection, device_record, display_fields, endpoint, read_json

NAME = "netbox"
REQUIRED = ("NETBOX_URL", "NETBOX_TOKEN")
SETTINGS = (*REQUIRED, "NETBOX_CA")


def _nested(device, key, field="name"):
    item = device.get(key)
    return item.get(field) if isinstance(item, dict) else None


def inspect(asset, config):
    base = endpoint(config["NETBOX_URL"], allow_path=True)
    token = config["NETBOX_TOKEN"]
    scheme = "Bearer" if token.startswith("nbt_") else "Token"
    with connection(config["NETBOX_CA"]) as session:
        session.headers["Authorization"] = f"{scheme} {token}"
        page = read_json(
            session,
            base + "/api/dcim/devices/",
            params={"serial": asset["serial"], "limit": 2, "exclude": "config_context"},
        )
    device = device_record(
        page,
        records="results",
        count="count",
        next_page="next",
        field="serial",
        serial=asset["serial"],
    )
    return display_fields(
        {
            "name": device.get("name"),
            "device_id": device.get("id"),
            "serial": device["serial"],
            "site": _nested(device, "site"),
            "rack": _nested(device, "rack"),
            "role": _nested(device, "role"),
            "position": device.get("position"),
            "management_state": _nested(device, "status", "label"),
            "model": _nested(device, "device_type", "model"),
            "ipv4": _nested(device, "primary_ip4", "address"),
            "ipv6": _nested(device, "primary_ip6", "address"),
        }
    )
