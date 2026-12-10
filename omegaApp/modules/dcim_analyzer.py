from typing import Dict, List, Optional
from enum import Enum
from ..logger_manager import LoggerManager
from .dcim_client import AmbiguousAsset

logger = LoggerManager().get_logger()


class DCIMMatchStatus(Enum):
    NOT_FOUND = "not_found"
    FOUND_WITH_DIFFERENCES = "found_with_differences"
    FOUND_MATCH = "found_match"
    ERROR = "error"


FIELDS = {
    "hostname": ("name", "שם שרת"),
    "serial": ("serialNumber", "מספר סידורי"),
    "location.data_center": ("location", "מיקום"),
    "model": ("modelName", "דגם"),
    "vendor": ("manufacturer", "יצרן"),
}


ALIASES = {"serialNumber": ("serial_number", "serial"), "modelName": ("model",)}


def asset_field(data, field):
    return next(
        (key for key in (field, *ALIASES.get(field, ())) if data.get(key) is not None),
        field,
    )


class DCIMAnalyzer:
    def __init__(self, dcim_client):
        self.dcim_client = dcim_client

    def analyze_server(self, server_data: Dict) -> Dict:
        """
        Analyze a single server against DCIM data
        Returns analysis results including match status and differences
        """
        try:
            # Search for server in DCIM using various identifiers
            dcim_server = self._find_server_in_dcim(server_data)

            if not dcim_server:
                return {
                    "status": DCIMMatchStatus.NOT_FOUND.value,
                    "differences": [],
                    "dcim_data": None,
                }

            # Compare server data with DCIM data
            differences = self._compare_server_data(server_data, dcim_server)

            status = (
                DCIMMatchStatus.FOUND_MATCH.value
                if not differences
                else DCIMMatchStatus.FOUND_WITH_DIFFERENCES.value
            )

            return {
                "status": status,
                "differences": differences,
                "dcim_data": dcim_server,
            }

        except AmbiguousAsset as exc:
            return {
                "status": "error",
                "error": str(exc),
                "candidates": exc.candidates,
                "differences": [],
                "dcim_data": None,
            }
        except Exception as e:
            logger.error(f"Error analyzing server against DCIM: {str(e)}")
            return {
                "status": DCIMMatchStatus.ERROR.value,
                "differences": [],
                "dcim_data": None,
                "error": str(e),
            }

    def _find_server_in_dcim(self, server_data: Dict) -> Optional[Dict]:
        """
        Try to find server in DCIM using various identifiers
        Returns DCIM server data if found, None otherwise
        """
        for local, keys in (
            ("serial", ("serial_number", "serialNumber", "serial")),
            ("hostname", ("name", "hostname")),
        ):
            value = server_data.get(local)
            if not value:
                continue
            rows = self.dcim_client.iter_assets("server", str(value))
            matches = [
                r
                for r in rows
                if any(
                    str(r.get(k, "")).casefold() == str(value).casefold() for k in keys
                )
            ]
            if len(matches) > 1:
                raise AmbiguousAsset(matches)
            if matches:
                details = self.dcim_client.get_asset_details(matches[0]["id"])
                expected = str(server_data.get("serial") or "").casefold()
                observed = str(
                    details.get("serial_number")
                    or details.get("serialNumber")
                    or details.get("serial")
                    or ""
                ).casefold()
                if expected and observed and expected != observed:
                    raise ValueError("Conflicting serial numbers")
                return {**details, "id": matches[0]["id"]}
        return None

    def _compare_server_data(self, server_data: Dict, dcim_data: Dict) -> List[Dict]:
        """
        Compare server data with DCIM data and return list of differences
        """
        differences = []

        # Define fields to compare
        for server_field, (dcim_field, field_display) in FIELDS.items():
            server_value = self._get_nested_value(server_data, server_field)
            dcim_value = self._get_nested_value(
                dcim_data, asset_field(dcim_data, dcim_field)
            )

            if server_value != dcim_value:
                differences.append(
                    {
                        "field": server_field,
                        "label": field_display,
                        "server_value": server_value,
                        "dcim_value": dcim_value,
                    }
                )

        return differences

    def _get_nested_value(self, data: Dict, field_path: str) -> Optional[str]:
        """
        Get value from nested dictionary using dot notation
        """
        try:
            value = data
            for key in field_path.split("."):
                value = value.get(key, {})
            return value if value and not isinstance(value, dict) else None
        except Exception:
            return None

    def update_dcim(self, server_data: Dict, fields_to_update: List[str]) -> Dict:
        """
        Update DCIM with server data for specified fields
        Returns update status and any errors
        """
        try:
            # Find server in DCIM first
            dcim_server = self._find_server_in_dcim(server_data)
            if not dcim_server:
                raise ValueError("Server not found in DCIM")

            # Prepare update data
            update_data = {}
            selected = []
            for field in fields_to_update:
                if field in FIELDS:
                    dcim_field, _ = FIELDS[field]
                    value = self._get_nested_value(server_data, field)
                    if value is not None:
                        update_data[asset_field(dcim_server, dcim_field)] = value
                        selected.append(field)

            # Perform update
            if update_data:
                self.dcim_client.update_asset(dcim_server["id"], update_data)
                return {"status": "success", "updated_fields": selected}
            else:
                return {"status": "no_updates", "message": "No valid fields to update"}

        except AmbiguousAsset as exc:
            return {"status": "error", "error": str(exc), "candidates": exc.candidates}
        except Exception as e:
            logger.error(f"Error updating DCIM: {str(e)}")
            return {"status": "error", "error": str(e)}
