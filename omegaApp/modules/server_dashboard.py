import json
import threading
from pathlib import Path
from flask import current_app
from typing import Dict, List, Any, Optional
from datetime import datetime
from ..logger_manager import LoggerManager
from .dcim_analyzer import DCIMAnalyzer

# Get logger from LoggerManager
logger = LoggerManager().get_logger()


class ServerDataManager:
    def __init__(self, data_directory: str, dcim_client=None):
        self.data_directory = Path(data_directory)
        self.dcim_client = dcim_client
        self.dcim_analyzer = DCIMAnalyzer(dcim_client) if dcim_client else None
        self._snapshot = {}
        self._signature = None
        self._lock = threading.Lock()

    @property
    def servers_data(self):
        # Read a complete snapshot. File replacements and deletions change its signature.
        with self._lock:
            files = sorted(self.data_directory.glob("*.json"))
            signature = []
            for path in files:
                stat = path.stat()
                signature.append((path, stat.st_ino, stat.st_mtime_ns, stat.st_size))
            if signature != self._signature:
                snapshot = {}
                for path in files:
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(data, dict):
                            raise ValueError("Expected a mapping of servers")
                    except (OSError, ValueError):
                        logger.warning("Inventory refresh deferred for %s", path.name)
                        return self._snapshot.copy()
                    for ip, row in data.items():
                        try:
                            normalized = self._normalize_server_data(row)
                            address = normalized.get("mgmt_ip") or ip
                            snapshot[address] = {
                                **row,
                                **normalized,
                                "mgmt_ip": address,
                            }
                        except (AttributeError, ValueError, TypeError):
                            logger.warning(
                                "Skipped invalid inventory row in %s", path.name
                            )
                self._snapshot, self._signature = snapshot, signature
            return self._snapshot.copy()

    def _normalize_server_data(self, data: Dict) -> Dict:
        """Normalize server data to handle flexible field names"""
        try:
            normalized = {}

            # Map common fields regardless of exact name
            field_mappings = {
                "serial": ["serial", "serialNumber", "Serial"],
                "vendor": ["vendor", "Vendor", "manufacturer"],
                "model": ["model", "Model", "SystemModel"],
                "hostname": ["hostname", "HostName", "host_name"],
                "mgmt_ip": ["mgmt_ip", "management_ip", "ManagementIP"],
            }

            # Check base level fields first
            for norm_key, possible_keys in field_mappings.items():
                # Check in root level
                for key in possible_keys:
                    if key in data and (
                        norm_key != "mgmt_ip" or isinstance(data[key], str)
                    ):
                        normalized[norm_key] = data[key]
                        break

                # If not found and it's mgmt_ip, check in Network section
                if norm_key == "mgmt_ip" and norm_key not in normalized:
                    if "Network" in data and isinstance(data["Network"], dict):
                        for key in possible_keys:
                            if isinstance(data["Network"].get(key), str):
                                normalized[norm_key] = data["Network"][key]
                                break

            # Handle nested structures
            if "Network" in data and isinstance(data["Network"], dict):
                normalized["network"] = data["Network"]

            # Handle memory
            if "TotalSystemMemoryGiB" in data:
                normalized["memory"] = {"total": data["TotalSystemMemoryGiB"]}

            # Handle processors
            if "Processors" in data and isinstance(data["Processors"], dict):
                normalized["processors"] = {
                    "count": data["Processors"].get("CPUCount", 0),
                    "cores_per_cpu": data["Processors"].get("CorePerCPU", 0),
                    "total_cores": data["Processors"].get("CPUCount", 0)
                    * data["Processors"].get("CorePerCPU", 0),
                }

            # Handle storage
            if "Storage" in data and isinstance(data["Storage"], dict):
                normalized["storage"] = {
                    "disks": data["Storage"].get("disks", {}),
                    "pcie": data["Storage"].get("pcie", {}),
                }

                # Process Disks
                if "Disks" in data["Storage"]:
                    for controller, drives in data["Storage"]["Disks"].items():
                        normalized["storage"]["disks"][controller] = [
                            {
                                "model": drive.get("Model", "N/A"),
                                "id": drive.get("Id", "N/A"),
                                "capacity_gb": drive.get("CapacityGB", 0)
                                or (drive.get("CapacityBytes", 0) / (1024**3)),
                            }
                            for drive in drives
                        ]

                # Process PCIe devices
                if "PCIe" in data["Storage"]:
                    for controller, devices in data["Storage"]["PCIe"].items():
                        normalized["storage"]["pcie"][controller] = [
                            {
                                "name": device.get("Name", "N/A"),
                                "class": device.get("class", "N/A"),
                                "vendor": device.get("Vendor", "N/A"),
                            }
                            for device in devices
                        ]

            # Handle location
            if "Location" in data:
                logger.debug(f"Processing location data: {data['Location']}")
                if not isinstance(data["Location"], dict):
                    logger.error(
                        f"Location data is not a dictionary: {type(data['Location'])}"
                    )
                    raise TypeError(
                        f"Expected dict for Location, got {type(data['Location'])}"
                    )
                normalized["location"] = {
                    "data_center": data["Location"].get("DataCenter", "N/A").upper(),
                    "room": data["Location"].get("Room", "N/A").upper(),
                    "row": data["Location"].get("Row", "N/A").upper(),
                    "rack": data["Location"].get("Rack", "N/A").upper(),
                    "u": data["Location"].get("U", "N/A").upper(),
                }

            # Handle power and temperature
            if "Power" in data:
                logger.debug(f"Processing power data: {data['Power']}")
                if not isinstance(data["Power"], dict):
                    logger.error(
                        f"Power data is not a dictionary: {type(data['Power'])}"
                    )
                    raise TypeError(
                        f"Expected dict for Power, got {type(data['Power'])}"
                    )
                normalized["power"] = {
                    "max": round(data["Power"].get("Max", 0), 2),
                    "avg": round(data["Power"].get("Avg", 0), 2),
                    "min": round(data["Power"].get("Min", 0), 2),
                }

            if "Temperature" in data:
                logger.debug(f"Processing temperature data: {data['Temperature']}")
                if not isinstance(data["Temperature"], dict):
                    logger.error(
                        f"Temperature data is not a dictionary: {type(data['Temperature'])}"
                    )
                    raise TypeError(
                        f"Expected dict for Temperature, got {type(data['Temperature'])}"
                    )
                normalized["temperature"] = {
                    "max": round(data.get("Temperature", {}).get("Max", 0), 2),
                    "avg": round(data.get("Temperature", {}).get("Avg", 0), 2),
                    "min": round(data.get("Temperature", {}).get("Min", 0), 2),
                }

            # Handle internal devices
            internal_devices = (
                "InternalDevices" if "InternalDevices" in data else "InternlDevices"
            )
            if internal_devices in data:
                logger.debug(
                    f"Processing internal devices data: {data[internal_devices]}"
                )
                devices_data = data[internal_devices]
                if not isinstance(devices_data, list):
                    logger.error(
                        f"Internal devices data is not a list: {type(devices_data)}"
                    )
                    raise TypeError(
                        f"Expected list for InternalDevices, got {type(devices_data)}"
                    )
                normalized["internal_devices"] = [
                    {
                        "name": device.get("Name", "N/A"),
                        "class": device.get("class", "N/A"),
                        "vendor": device.get("Vendor", "N/A"),
                    }
                    for device in devices_data
                ]

            # Add original data for fields we didn't normalize
            normalized["raw_data"] = data
            normalized["last_updated"] = datetime.now().isoformat()

            return normalized
        except Exception as e:
            logger.error(f"Error normalizing server data: {str(e)}")
            raise

    def set_dcim_client(self, dcim_client):
        """Set or update DCIM client"""
        self.dcim_client = dcim_client
        self.dcim_analyzer = DCIMAnalyzer(self.dcim_client)

    def analyze_server_dcim(self, mgmt_ip: str) -> Dict:
        """Analyze a single server against DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        server_data = self.servers_data.get(mgmt_ip)
        if not server_data:
            return {"status": "error", "error": f"Server {mgmt_ip} not found"}

        return self.dcim_analyzer.analyze_server(server_data)

    def analyze_servers_dcim(self, mgmt_ips: Optional[List[str]] = None) -> Dict:
        """Analyze multiple servers against DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        results = {}
        servers_to_analyze = mgmt_ips if mgmt_ips else list(self.servers_data.keys())

        for ip in servers_to_analyze:
            results[ip] = self.analyze_server_dcim(ip)

        return {"status": "success", "results": results}

    def update_dcim(self, mgmt_ip: str, fields_to_update: List[str]) -> Dict:
        """Update DCIM with server data"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        server_data = self.servers_data.get(mgmt_ip)
        if not server_data:
            return {"status": "error", "error": f"Server {mgmt_ip} not found"}

        return self.dcim_analyzer.update_dcim(server_data, fields_to_update)

    def update_servers_dcim(self, updates: Dict[str, List[str]]) -> Dict:
        """Update multiple servers in DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        results = {}
        for ip, fields in updates.items():
            results[ip] = self.update_dcim(ip, fields)

        return {"status": "success", "results": results}

    def get_all_assets(self) -> List[Dict[str, Any]]:
        """Get all servers with DCIM analysis if available"""
        try:
            servers = [dict(row) for row in self.servers_data.values()]

            # If DCIM analyzer is available, enrich data with DCIM information
            if self.dcim_analyzer:
                for server in servers:
                    try:
                        dcim_info = self.dcim_analyzer.analyze_server(server)
                        server.update(dcim_info)
                    except Exception as e:
                        logger.error(
                            f"Error analyzing DCIM for server {server.get('mgmt_ip')}: {str(e)}"
                        )
                        server["dcim_status"] = "error"
                        server["dcim_error"] = str(e)
            else:
                # If no DCIM analyzer, mark servers as DCIM not available
                for server in servers:
                    server["dcim_status"] = (
                        "not_analyzed"
                        if current_app.config.get("DCIM_BASE_URL")
                        else "not_available"
                    )
                    server["dcim_message"] = ""

            return servers

        except Exception as e:
            logger.error(f"Error getting all servers: {str(e)}")
            raise

    def get_server(self, mgmt_ip: str) -> Dict:
        """Get data for a specific server"""
        try:
            return self.servers_data.get(mgmt_ip, {})
        except Exception as e:
            logger.error(f"Error getting server {mgmt_ip}: {str(e)}")
            return {}
