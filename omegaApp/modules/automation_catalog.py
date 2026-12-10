"""Read-only UCS catalog shared by API and assistant actions."""

import logging

from flask import current_app

from . import update_firmware_server

logger = logging.getLogger(__name__)

MOCK_SERVERS = {
    "name": {
        "server1": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server1",
            "dn": "DN123456",
            "serial": "SN123",
            "name": "TLV",
            "version": "1.1.0",
        },
        "server2": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server2",
            "dn": "DN789012",
            "serial": "SN456",
            "name": "JLM",
            "version": "1.2.0",
        },
    },
    "serial_number": {
        "SN123": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server1",
            "dn": "DN123456",
            "serial": "SN123",
            "name": "TLV",
            "version": "1.1.0",
        },
        "SN456": {
            "domain": "central.cisco.com",
            "usr_lbl": "Server server2",
            "dn": "DN789012",
            "serial": "SN456",
            "name": "JLM",
            "version": "1.2.0",
        },
    },
    "location": {
        "TLV": [
            {
                "domain": "central.cisco.com",
                "usr_lbl": "Server server1",
                "dn": "DN123456",
                "serial": "SN123",
                "name": "TLV",
                "version": "1.1.0",
            }
        ],
        "JLM": [
            {
                "domain": "central.cisco.com",
                "usr_lbl": "Server server2",
                "dn": "DN789012",
                "serial": "SN456",
                "name": "JLM",
                "version": "1.2.0",
            }
        ],
    },
}

MOCK_FIRMWARE_LIST = [
    {"name": "4.2.1", "blade_bundle_version": "4.2.0", "rack_bundle_version": "4.2.0"},
    {"name": "4.2.2", "blade_bundle_version": "4.2.1", "rack_bundle_version": "4.2.1"},
    {"name": "4.2.3", "blade_bundle_version": "4.2.2", "rack_bundle_version": "4.2.2"},
]


async def search_server(criteria: str, query: str) -> dict:
    """
    Search for a server using the specified criteria and query.
    Can be used both as a module function and through the API.

    Args:
        criteria: The search criteria ('name', 'id', 'serial', 'location')
        query: The search term

    Returns:
        Dict with status, data and response message
    """
    try:
        criteria = {"serial": "serial_number", "id": "serial_number"}.get(
            criteria, criteria
        )
        if (
            criteria not in MOCK_SERVERS
            or not isinstance(query, str)
            or not query.strip()
        ):
            return {"status": "invalid", "response": "חסר סוג חיפוש או ערך תקין"}
        if current_app.config.get("USE_FIXTURES", False):
            if criteria in MOCK_SERVERS and query in MOCK_SERVERS[criteria]:
                return {"status": "success", "data": MOCK_SERVERS[criteria][query]}

            return {"status": "not_found", "response": "לא נמצא שרת"}

        return update_firmware_server.lookup_server(criteria, query)
    except ValueError:
        return {"status": "invalid", "response": "ערך חיפוש לא תקין"}
    except Exception as error:  # noqa: BLE001 - The SDK exposes vendor-specific failures.
        logger.warning("UCS lookup failed (%s)", type(error).__name__)
        return {
            "status": "error",
            "response": "אירעה שגיאה בחיפוש השרת",
        }


async def get_firmware_versions() -> dict:
    """
    Get available firmware versions for a server.
    Can be used both as a module function and through the API.


    Returns:
        Dict with status, data and response message
    """
    try:
        logger.info("Getting firmware versions")

        if current_app.config.get("USE_FIXTURES", False):
            versions = MOCK_FIRMWARE_LIST
        else:
            versions = update_firmware_server.get_firmware_list()

        return {
            "status": "success",
            "data": versions,
            "response": f"הגרסאות הזמינות הן: {', '.join(v['name'] for v in versions)}",
        }
    except Exception as error:  # noqa: BLE001 - The SDK exposes vendor-specific failures.
        logger.warning("UCS firmware lookup failed (%s)", type(error).__name__)
        return {
            "status": "error",
            "response": "אירעה שגיאה בקבלת גרסאות הקושחה",
        }
