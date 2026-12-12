"""VMware vCenter host state and allocated VM resources visible to this session."""

from .common import ObservationError, connection, endpoint, mapping, read_json, single

NAME = "vmware"
REQUIRED = ("VMWARE_VCENTER_URL", "VMWARE_SESSION_ID")
SETTINGS = (*REQUIRED, "VMWARE_CA", "VMWARE_HOSTS")


def inspect(asset, config):
    origin = endpoint(config["VMWARE_VCENTER_URL"])
    aliases = mapping(config["VMWARE_HOSTS"])
    serial = asset["serial"].casefold()
    hostname = aliases.get(serial) or asset["hostname"]
    if not hostname:
        raise ObservationError("missing_identity")
    if any(
        tag != serial and name.casefold() == hostname.casefold()
        for tag, name in aliases.items()
    ):
        raise ObservationError("ambiguous")
    with connection(config["VMWARE_CA"]) as session:
        session.headers["vmware-api-session-id"] = config["VMWARE_SESSION_ID"]
        host = single(
            read_json(session, origin + "/api/vcenter/host", params={"names": hostname})
        )
        if host.get("name") != hostname:
            raise ObservationError("identity_mismatch")
        if not all(
            isinstance(host.get(k), str) and host[k].strip()
            for k in ("host", "connection_state", "power_state")
        ):
            raise ObservationError("unavailable")
        machines = read_json(
            session, origin + "/api/vcenter/vm", params={"hosts": host["host"]}
        )
    if (
        not isinstance(machines, list)
        or any(
            not isinstance(vm, dict)
            or not isinstance(vm.get("vm"), str)
            or not vm["vm"].strip()
            or not isinstance(vm.get("power_state"), str)
            for vm in machines
        )
        or len({vm["vm"] for vm in machines}) != len(machines)
    ):
        raise ObservationError("unavailable")
    summary = {
        "name": hostname,
        "connection_state": host["connection_state"],
        "power_state": host["power_state"],
        "vm_count": len(machines),
        "running_vms": sum(vm["power_state"] == "POWERED_ON" for vm in machines),
    }
    for field, key in (("cpu_count", "cpu_count"), ("memory_size_mib", "memory_mib")):
        if all(type(vm.get(field)) is int and vm[field] >= 0 for vm in machines):
            summary[key] = sum(vm[field] for vm in machines)
    return summary
