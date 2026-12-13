"""Parse deployment settings before constructing app services."""

import json
import os


def env_json(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must contain valid JSON") from exc


def env_bool(name, default=None):
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be true or false")


def env_int(name, default, minimum, maximum):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def env_number(name, default, minimum, maximum):
    value = os.getenv(name)
    if value is None:
        return default
    number = float(value)
    if not minimum <= number <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return number


def deployment_options():
    return {
        "ACCOUNTS": env_json("OMEGA_ACCOUNTS", {}),
        "TRUSTED_PROXY_HOPS": env_int("OMEGA_PROXY_HOPS", 0, 0, 8),
        "TRUSTED_HOSTS": env_json("OMEGA_TRUSTED_HOSTS", None),
        "LOG_FILE": os.getenv("OMEGA_LOG_FILE"),
        "METRICS_ENABLED": env_bool("OMEGA_METRICS_ENABLED", False),
        "DCIM_INVENTORY_SCOPE": os.getenv("DCIM_INVENTORY_SCOPE", ""),
        "DCIM_CONFIRMED_FULL_SCOPE": env_bool("DCIM_CONFIRMED_FULL_SCOPE", False),
        "DCIM_PANEL_CAPACITY_PROPERTY": os.getenv("DCIM_PANEL_CAPACITY_PROPERTY"),
        "DCIM_WRITE_ENABLED": env_bool("DCIM_WRITE_ENABLED"),
        "UCS_WRITE_ENABLED": env_bool("UCS_WRITE_ENABLED"),
        "UCS_COMPATIBILITY_RULES": env_json("UCS_COMPATIBILITY_RULES", []),
        "UCS_PLAN_TTL_SECONDS": env_int("UCS_PLAN_TTL_SECONDS", 900, 1, 86400),
        "UCS_CA_BUNDLE": os.getenv("UCS_CA_BUNDLE"),
        "UCS_CONNECT_TIMEOUT": env_int("UCS_CONNECT_TIMEOUT", 4, 1, 60),
        "UCS_READ_TIMEOUT": env_int("UCS_READ_TIMEOUT", 25, 1, 120),
        "UPGRADE_MAX_PARALLEL": env_int("UPGRADE_MAX_PARALLEL", 20, 1, 20),
        "UPGRADE_DOMAINS": env_json("UPGRADE_DOMAINS", {}),
        "UPGRADE_VMWARE_MIN_REMAINING": env_int(
            "UPGRADE_VMWARE_MIN_REMAINING", 0, 0, 95
        ),
        "VMWARE_VIM_RELEASE": os.getenv("VMWARE_VIM_RELEASE", "8.0.3.0"),
        "UPGRADE_JIRA_APPROVED_STATUSES": env_json(
            "UPGRADE_JIRA_APPROVED_STATUSES", []
        ),
        "FIRMWARE_TIMEOUT": env_int("FIRMWARE_TIMEOUT", 3600, 1, 86400),
        "DCIM_FIRMWARE_PROPERTY": os.getenv("DCIM_FIRMWARE_PROPERTY", ""),
        "DCIM_DELL_FIRMWARE_PROPERTIES": env_json("DCIM_DELL_FIRMWARE_PROPERTIES", {}),
        "DELL_WRITE_ENABLED": env_bool("DELL_WRITE_ENABLED", False),
        "DELL_FIRMWARE_PACKAGES": env_json("DELL_FIRMWARE_PACKAGES", []),
        "DELL_PLAN_TTL_SECONDS": env_int("DELL_PLAN_TTL_SECONDS", 900, 1, 86400),
        "DELL_IDRAC_TARGETS": os.getenv("DELL_IDRAC_TARGETS", "{}"),
        "DELL_IDRAC_USER": os.getenv("DELL_IDRAC_USER"),
        "DELL_IDRAC_PASSWORD": os.getenv("DELL_IDRAC_PASSWORD"),
        "DELL_IDRAC_CA": os.getenv("DELL_IDRAC_CA") or True,
        "INVENTORY_DEFERRED_BATCHES": env_bool("INVENTORY_DEFERRED_BATCHES", False),
        "POWER_PRICE_PER_KWH": env_number("POWER_PRICE_PER_KWH", 0.4, 0, 100),
        "POWER_OVERHEAD_FACTOR": env_number("POWER_OVERHEAD_FACTOR", 1.7, 0, 100),
        "WORK_SYNC_ENABLED": env_bool("WORK_SYNC_ENABLED", False),
        "WORK_JIRA": env_json("WORK_JIRA", {}),
        "WORK_DCIM": env_json("WORK_DCIM", {}),
        "WORK_ASSIGNEES": env_json("WORK_ASSIGNEES", {}),
        "WORK_USERS": env_json("WORK_USERS", {}),
        "WORK_CHECKS": env_json("WORK_CHECKS", {}),
        "WORK_MONITOR_URL": os.getenv("WORK_MONITOR_URL"),
        "WORK_MONITOR_TOKEN": os.getenv("WORK_MONITOR_TOKEN"),
        "WORK_MONITOR_CA": os.getenv("WORK_MONITOR_CA") or True,
        "WORK_TEMPLATES": env_json("WORK_TEMPLATES", {}),
        "JIRA_WRITE_ENABLED": env_bool("JIRA_WRITE_ENABLED"),
        "JIRA_DEPLOYMENT": os.getenv("JIRA_DEPLOYMENT", "legacy"),
        "JIRA_PROJECT_ID": os.getenv("JIRA_PROJECT_ID"),
        "JIRA_ISSUE_TYPE_ID": os.getenv("JIRA_ISSUE_TYPE_ID"),
        "JIRA_SERVICE_DESK_ID": os.getenv("JIRA_SERVICE_DESK_ID"),
        "JIRA_REQUEST_TYPE_ID": os.getenv("JIRA_REQUEST_TYPE_ID"),
        "JIRA_CORRELATION_FIELD": os.getenv("JIRA_CORRELATION_FIELD"),
        "JIRA_REQUIRED_FIELDS": env_json("JIRA_REQUIRED_FIELDS", {}),
        "JIRA_EPIC_MAP": env_json("JIRA_EPIC_MAP", {}),
        "JIRA_EPIC_FIELD": os.getenv("JIRA_EPIC_FIELD"),
        "JIRA_SERVER": os.getenv("JIRA_SERVER"),
        "JIRA_EMAIL": os.getenv("JIRA_EMAIL"),
        "JIRA_API_TOKEN": os.getenv("JIRA_API_TOKEN"),
        "JIRA_CA": os.getenv("JIRA_CA") or True,
        "JIRA_QUERY_TIMEZONE": os.getenv("JIRA_QUERY_TIMEZONE", "UTC"),
        "JIRA_PRIORITY_OWNER": os.getenv("JIRA_PRIORITY_OWNER", "jira"),
        "ROSTER_TZ": os.getenv("ROSTER_TZ", "Asia/Jerusalem"),
        "ROSTER_SHIFT_START": os.getenv("ROSTER_SHIFT_START", "08:00"),
        "ROSTER_SHIFT_END": os.getenv("ROSTER_SHIFT_END", "20:00"),
        "ROSTER_CALENDAR_ID": os.getenv("ROSTER_CALENDAR_ID"),
        "CHAT_TIMEOUT_SECONDS": env_int("CHAT_TIMEOUT_SECONDS", 45, 1, 180),
        "CHAT_HISTORY_CHARS": env_int("CHAT_HISTORY_CHARS", 12000, 100, 100000),
        "MODEL_MAX_TOKENS": env_int("MODEL_MAX_TOKENS", 1024, 1, 32000),
    }


def validate_platform_config(config):
    if not valid_list(config["UPGRADE_JIRA_APPROVED_STATUSES"]):
        raise ValueError(
            "UPGRADE_JIRA_APPROVED_STATUSES must be a list of status names"
        )
    from .work.checks import validate_checks
    from .work.planning import validate_templates

    validate_checks(config)
    validate_templates(config["WORK_TEMPLATES"])
    for key in ("WORK_JIRA", "WORK_DCIM", "WORK_ASSIGNEES", "WORK_USERS"):
        if not isinstance(config[key], dict):
            raise ValueError(f"{key} must be an object")  # noqa: TRY004 - invalid JSON setting
    for key in ("WORK_ASSIGNEES", "WORK_USERS"):
        mapping = config[key]
        if (
            not valid_list(list(mapping.keys()))
            or not valid_list(list(mapping.values()))
            or len(set(mapping.values())) != len(mapping)
        ):
            raise ValueError(f"{key} must map distinct user IDs one to one")
    properties = config["DCIM_DELL_FIRMWARE_PROPERTIES"]
    if (
        not isinstance(properties, dict)
        or not valid_list(list(properties))
        or not valid_list(list(properties.values()))
    ):
        raise ValueError(
            "DCIM_DELL_FIRMWARE_PROPERTIES must map components to property names"
        )
    names = [name.strip().casefold() for name in properties.values()]
    if len(names) != len(set(names)):
        raise ValueError("Each Dell component requires a distinct DCIM property")
    accounts = config["ACCOUNTS"]
    if not isinstance(accounts, dict) or any(
        not isinstance(username, str)
        or not isinstance(account, dict)
        or account.get("role") not in {"reader", "operator", "admin"}
        or ("capabilities" in account and not valid_list(account["capabilities"]))
        for username, account in accounts.items()
    ):
        raise ValueError("ACCOUNTS must map usernames to valid roles and capabilities")
    hosts = config.get("TRUSTED_HOSTS")
    if hosts is not None and not valid_list(hosts):
        raise ValueError("TRUSTED_HOSTS must be a list of hosts")


def valid_list(value):
    return isinstance(value, list) and all(
        isinstance(item, str) and item.strip() for item in value
    )
