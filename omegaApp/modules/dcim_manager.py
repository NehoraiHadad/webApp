from typing import Dict, List
from .dcim_client import DCIMClient
from .dcim_analyzer import DCIMAnalyzer
from ..logger_manager import LoggerManager
from ..auth import transport
import requests

logger = LoggerManager().get_logger()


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

    def analyze_server(self, server_data: Dict) -> Dict:
        """Analyze a single server against DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        try:
            return self.analyzer.analyze_server(server_data)
        except Exception as e:
            logger.error(f"Error analyzing server in DCIM: {str(e)}")
            return {"status": "error", "error": str(e)}

    def analyze_servers(self, servers_data: Dict[str, Dict]) -> Dict:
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

    def update_server(self, server_data: Dict, fields_to_update: List[str]) -> Dict:
        """Update server data in DCIM"""
        if not self.is_available():
            return {"status": "error", "error": "DCIM integration not available"}

        try:
            return self.analyzer.update_dcim(server_data, fields_to_update)
        except Exception as e:
            logger.error(f"Error updating server in DCIM: {str(e)}")
            return {"status": "error", "error": str(e)}

    def update_servers(self, updates: Dict[str, Dict]) -> Dict:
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
