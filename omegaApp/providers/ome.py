"""Dell OpenManage Enterprise DeviceService, exact service-tag filter."""

from .common import connection, device_record, display_fields, endpoint, read_json

NAME = "ome"
REQUIRED = ("OME_URL", "OME_AUTH_TOKEN")
SETTINGS = (*REQUIRED, "OME_CA")


def inspect(asset, config):
    base = endpoint(config["OME_URL"])
    tag = asset["serial"].replace("'", "''")
    with connection(config["OME_CA"]) as session:
        session.headers["X-Auth-Token"] = config["OME_AUTH_TOKEN"]
        page = read_json(
            session,
            base + "/api/DeviceService/Devices",
            params={"$filter": f"DeviceServiceTag eq '{tag}'"},
        )
    device = device_record(
        page,
        records="value",
        count="@odata.count",
        next_page="@odata.nextLink",
        field="DeviceServiceTag",
        serial=asset["serial"],
    )
    return display_fields(
        {
            "name": device.get("DeviceName"),
            "device_id": device.get("Id"),
            "serial": device["DeviceServiceTag"],
            "model": device.get("Model"),
        }
    )
