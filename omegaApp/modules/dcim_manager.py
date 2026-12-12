import requests

from ..asset_registry import observation_session, observe_dcim
from ..auth import transport
from .dcim_analyzer import DCIMAnalyzer
from .dcim_client import DCIMClient


class DCIMManager:
    def __init__(self):
        self.client = DCIMClient()
        self.analyzer = DCIMAnalyzer(self.client)

    def refresh_auth(self):
        try:
            transport().headers()
            return True
        except (ValueError, requests.RequestException):
            return False

    def is_available(self):
        return bool(transport().base)

    def analyze_server(self, server_data: dict) -> dict:
        """Analyze a single server against DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        result = self.analyzer.analyze_server(server_data)
        remote = result.get("dcim_data")
        if remote and server_data.get("serial"):
            with observation_session() as db:
                observe_dcim(
                    db, remote.get("id"), remote, expected=server_data["serial"]
                )
        return result

    def analyze_servers(self, servers_data: dict[str, dict]) -> dict:
        """Analyze multiple servers against DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        results = {}
        for server_id, server_data in servers_data.items():
            results[server_id] = self.analyze_server(server_data)

        return {
            "status": "error"
            if any(r.get("status") == "error" for r in results.values())
            else "success",
            "results": results,
        }

    def update_server(self, server_data: dict, fields_to_update: list[str]) -> dict:
        """Update server data in DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        return self.analyzer.update_dcim(server_data, fields_to_update)

    def update_servers(self, updates: dict[str, dict]) -> dict:
        """Update multiple servers in DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        results = {}
        for server_id, update_data in updates.items():
            results[server_id] = self.update_server(
                update_data.get("server_data", {}), update_data.get("fields", [])
            )

        return {
            "status": "error"
            if any(r.get("status") == "error" for r in results.values())
            else "success",
            "results": results,
        }
