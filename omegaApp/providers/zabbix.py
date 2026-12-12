"""Zabbix JSON-RPC, host identity and current unresolved problems."""

from .common import ObservationError, connection, endpoint, read_json, single

NAME = "zabbix"
REQUIRED = ("ZABBIX_API_URL", "ZABBIX_API_TOKEN")
SETTINGS = (*REQUIRED, "ZABBIX_CA")


def _query(session, url, method, params):
    request = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    reply = read_json(session, url, rpc=request)
    if (
        not isinstance(reply, dict)
        or reply.get("id") != request["id"]
        or reply.get("jsonrpc") != "2.0"
        or "error" in reply
        or "result" not in reply
    ):
        raise ObservationError("unavailable")
    return reply["result"]


def inspect(asset, config):
    url = endpoint(config["ZABBIX_API_URL"], allow_path=True)
    serial = asset["serial"]
    hostname = asset["hostname"]
    params = {
        "output": ["hostid", "host", "status"],
        "selectInventory": ["serialno_a"],
        "limit": 2,
    }
    if hostname:
        params["filter"] = {"host": [hostname]}
    else:
        params["searchInventory"] = {"serialno_a": serial}

    with connection(config["ZABBIX_CA"]) as session:
        session.headers["Authorization"] = f"Bearer {config['ZABBIX_API_TOKEN']}"
        host = single(_query(session, url, "host.get", params))
        inventory = host.get("inventory") or {}
        if not isinstance(inventory, dict):
            raise ObservationError("unavailable")
        tag = inventory.get("serialno_a")
        name = host.get("host")
        if (
            not isinstance(name, str)
            or not name.strip()
            or (hostname and name.casefold() != hostname.casefold())
            or (not hostname and not tag)
            or (
                tag
                and (
                    not isinstance(tag, str)
                    or tag.strip().casefold() != serial.casefold()
                )
            )
        ):
            raise ObservationError("identity_mismatch")
        host_id = host.get("hostid")
        if not str(host_id).isdecimal() or host.get("status") not in ("0", "1", 0, 1):
            raise ObservationError("unavailable")
        count = _query(
            session,
            url,
            "problem.get",
            {
                "hostids": [str(host_id)],
                "countOutput": True,
                "recent": False,
            },
        )
        if not str(count).isdecimal():
            raise ObservationError("unavailable")
        return {
            "name": name,
            "monitored": str(host["status"]) == "0",
            "alerts": int(count),
        }
