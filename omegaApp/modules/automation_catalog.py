"""Read-only hardware lookup shared by the automation API and assistant."""

import logging

from flask import current_app

from ..asset_registry import observation_session, observe
from . import dell_update, update_firmware_server
from .dell_inventory import ALIAS, TAG
from .redfish import RedfishError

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


def search_dell(criteria, query):
    pattern = {"name": ALIAS, "serial_number": TAG}.get(criteria)
    if not pattern or not pattern.fullmatch(query):
        return {
            "status": "invalid",
            "response": "יש להזין כינוי iDRAC או Service Tag תקין",
        }
    inventory = current_app.extensions["dell_inventory"]
    if not inventory.configured:
        return {
            "status": "unavailable",
            "code": "dell_unconfigured",
            "response": "חיבור Dell iDRAC אינו מוגדר",
        }
    try:
        result = inventory.find(criteria, query)
    except RedfishError as error:
        logger.warning("Dell inventory read failed (%s)", error.code)
        return {
            "status": "error",
            "code": f"dell_{error.code}",
            "response": (
                "זהות השרת ב־iDRAC אינה תואמת ל־Service Tag שהוגדר"
                if error.code == "identity_mismatch"
                else "קריאת המלאי מ־Dell iDRAC נכשלה"
            ),
        }
    if result is None:
        return {"status": "not_found", "response": "לא נמצא שרת Dell מוגדר"}
    with observation_session() as db:
        observe(
            db,
            result["serial"],
            "dell",
            dell_tag=result["serial"],
            vendor=result["manufacturer"],
            model=result["model"],
            hostname=result["name"],
        )
    return {"status": "success", "data": result, "response": "נמצא שרת Dell"}


async def search_server(criteria: str, query: str, provider: str = "ucs") -> dict:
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
        if (
            not isinstance(criteria, str)
            or not isinstance(query, str)
            or not query.strip()
            or provider not in ("ucs", "dell")
        ):
            return {"status": "invalid", "response": "חסר סוג חיפוש או ערך תקין"}
        criteria = {"serial": "serial_number", "id": "serial_number"}.get(
            criteria, criteria
        )
        if provider == "dell":
            return search_dell(criteria, query.strip())
        if criteria not in MOCK_SERVERS:
            return {"status": "invalid", "response": "חסר סוג חיפוש או ערך תקין"}
        if current_app.config.get("USE_FIXTURES", False):
            if criteria in MOCK_SERVERS and query in MOCK_SERVERS[criteria]:
                return {"status": "success", "data": MOCK_SERVERS[criteria][query]}

            return {"status": "not_found", "response": "לא נמצא שרת"}

        result = update_firmware_server.lookup_server(criteria, query)
        if result["status"] == "success":
            matches = result["data"]
            with observation_session() as db:
                for item in matches if isinstance(matches, list) else [matches]:
                    observe(
                        db,
                        item.get("serial"),
                        "ucs",
                        ucs_dn=item.get("dn"),
                        vendor="Cisco",
                        hostname=item.get("usr_lbl"),
                    )
        return result
    except ValueError:
        return {"status": "invalid", "response": "ערך חיפוש לא תקין"}
    except Exception as error:  # noqa: BLE001 - The SDK exposes vendor-specific failures.
        logger.warning("UCS lookup failed (%s)", type(error).__name__)
        return {
            "status": "error",
            "response": "אירעה שגיאה בחיפוש השרת",
        }


async def get_firmware_versions(provider="ucs") -> dict:
    """Expose approved package metadata only, never artifact locations."""
    if provider not in ("ucs", "dell"):
        return {"status": "invalid", "response": "ספק השרת אינו נתמך"}
    try:
        if provider == "dell":
            versions = dell_update.list_packages()
        elif current_app.config.get("USE_FIXTURES", False):
            versions = MOCK_FIRMWARE_LIST
        else:
            versions = update_firmware_server.get_firmware_list()

        return {
            "status": "success",
            "data": versions,
            "response": (
                f"הגרסאות הזמינות הן: {', '.join(v['name'] for v in versions)}"
                if versions
                else "אין חבילות קושחה זמינות"
            ),
        }
    except Exception as error:  # noqa: BLE001 - The SDK exposes vendor-specific failures.
        logger.warning("%s firmware lookup failed (%s)", provider, type(error).__name__)
        return {
            "status": "error",
            "response": "אירעה שגיאה בקבלת גרסאות הקושחה",
        }
