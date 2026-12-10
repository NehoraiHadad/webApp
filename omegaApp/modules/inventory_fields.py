"""Normalize inventory fields independently so a bad reading cannot hide a server."""

from math import isfinite


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if not isfinite(value):
        return None
    return int(value) if value.is_integer() else value


def normalize(row):
    warnings = []

    def mapping(value, path):
        if isinstance(value, dict):
            return value
        if value is not None:
            warnings.append(f"{path}: expected object")
        return {}

    def numeric(value, path):
        result = number(value)
        if value is not None and result is None:
            warnings.append(f"{path}: expected finite number")
        return result

    def text(value, path):
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            return str(value).strip()
        if value is not None:
            warnings.append(f"{path}: expected text")
        return None

    def devices(items, path, convert):
        if not isinstance(items, list):
            warnings.append(f"{path}: expected list")
            return []
        output = []
        for i, item in enumerate(items):
            if isinstance(item, dict):
                output.append(convert(item, f"{path}[{i}]"))
            else:
                warnings.append(f"{path}[{i}]: expected object")
        return output

    def device(item, path):
        return {
            key: text(item.get(key, item.get(key.title())), f"{path}.{key}")
            for key in ("name", "class", "vendor")
        }

    def disk(item, path):
        capacity = numeric(
            item.get("capacity_gb", item.get("CapacityGB")), f"{path}.CapacityGB"
        )
        if capacity is None:
            size = numeric(item.get("CapacityBytes"), f"{path}.CapacityBytes")
            capacity = size / 1024**3 if size is not None else None
        return {
            "model": text(item.get("model", item.get("Model")), f"{path}.Model"),
            "id": text(item.get("id", item.get("Id")), f"{path}.Id"),
            "capacity_gb": capacity,
        }

    result = {"diagnostics": warnings}
    network = mapping(row.get("Network", row.get("network")), "Network")
    result["network"] = network
    aliases = {
        "serial": ("serial", "serialNumber", "Serial"),
        "model": ("model", "Model", "SystemModel"),
        "vendor": ("vendor", "Vendor", "manufacturer"),
        "hostname": ("hostname", "HostName", "host_name"),
        "mgmt_ip": ("mgmt_ip", "management_ip", "ManagementIP"),
    }
    for key, names in aliases.items():
        for source in [row, network] if key == "mgmt_ip" else [row]:
            for name in names:
                value = text(source.get(name), name)
                if value:
                    result[key] = value
                    break
            if key in result:
                break

    for key in ("Power", "Temperature"):
        section = mapping(row.get(key, row.get(key.lower())), key)
        result[key.lower()] = {
            field: numeric(
                section.get(field, section.get(field.title())), f"{key}.{field}"
            )
            for field in ("avg", "max", "min")
        }
    memory = mapping(row.get("memory"), "memory")
    result["memory"] = {
        "total": numeric(
            row.get("TotalSystemMemoryGiB", memory.get("total")), "memory.total"
        )
    }
    cpu = mapping(row.get("Processors", row.get("processors")), "Processors")
    count = numeric(cpu.get("CPUCount", cpu.get("count")), "Processors.CPUCount")
    cores = numeric(
        cpu.get("CorePerCPU", cpu.get("cores_per_cpu")), "Processors.CorePerCPU"
    )
    total = (
        count * cores
        if count is not None and cores is not None
        else numeric(cpu.get("total_cores"), "Processors.total_cores")
    )
    result["processors"] = {
        "count": count,
        "cores_per_cpu": cores,
        "total_cores": total,
    }

    location = mapping(row.get("Location", row.get("location")), "Location")
    result["location"] = {}
    for key, alias in (
        ("data_center", "DataCenter"),
        ("room", "Room"),
        ("row", "Row"),
        ("rack", "Rack"),
        ("u", "U"),
    ):
        value = text(location.get(alias, location.get(key)), f"Location.{alias}")
        if value:
            result["location"][key] = value.upper()
    storage = mapping(row.get("Storage", row.get("storage")), "Storage")
    result["storage"] = {}
    for name, converter in (("Disks", disk), ("PCIe", device)):
        group = mapping(storage.get(name, storage.get(name.lower())), f"Storage.{name}")
        result["storage"][name.lower()] = {
            controller: devices(items, f"Storage.{name}.{controller}", converter)
            for controller, items in group.items()
        }
    internal = row.get(
        "InternalDevices", row.get("InternlDevices", row.get("internal_devices", []))
    )
    result["internal_devices"] = devices(internal, "InternalDevices", device)
    return result
