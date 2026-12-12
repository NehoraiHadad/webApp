import json
import threading
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from flask import current_app

from ..asset_registry import reconcile
from ..db import get_db
from ..logger_manager import LoggerManager
from .dcim_analyzer import DCIMAnalyzer
from .inventory_fields import normalize

logger = LoggerManager().get_logger()


def get_server_manager():
    if "inventory" not in current_app.extensions:
        current_app.extensions["inventory"] = ServerDataManager(
            current_app.config["SERVERS_DATA_DIR"]
        )
    return current_app.extensions["inventory"]


class ServerDataManager:
    def __init__(self, data_directory: str, dcim_client=None):
        self.data_directory = Path(data_directory)
        self.dcim_client = dcim_client
        self.dcim_analyzer = DCIMAnalyzer(dcim_client) if dcim_client else None
        self._snapshot = {}
        self._signature = None
        self._metadata = {
            "loaded_at": None,
            "version": None,
            "duplicates": {},
            "diagnostics": [],
            "field_warnings": 0,
        }
        self._lock = threading.Lock()

    def snapshot(self):
        with self._lock:
            files, path = [], None
            try:
                files = sorted(self.data_directory.glob("*.json"))
                signature = []
                for path in files:
                    stat = path.stat()
                    signature.append(
                        (path, stat.st_ino, stat.st_mtime_ns, stat.st_size)
                    )
                if signature != self._signature:
                    rows, sources, diagnostics = {}, {}, []
                    observations = []
                    for path, _, mtime, _ in sorted(
                        signature, key=lambda item: (item[2], item[0])
                    ):
                        data = json.loads(
                            path.read_text(encoding="utf-8"),
                            parse_constant=self._invalid_constant,
                        )
                        if not isinstance(data, dict):
                            raise TypeError("Expected inventory object")
                        modified = datetime.fromtimestamp(mtime / 1e9, UTC).isoformat()
                        for key, raw in data.items():
                            if not isinstance(raw, dict):
                                diagnostics.append(
                                    {
                                        "source": path.name,
                                        "row": key,
                                        "reason": "Expected object",
                                    }
                                )
                                continue
                            row = normalize(raw)
                            address = row.get("mgmt_ip") or key
                            sources.setdefault(address, []).append(
                                {"file": path.name, "row": key}
                            )
                            rows[address] = dict(
                                row,
                                mgmt_ip=address,
                                source=path.name,
                                last_updated=modified,
                                raw_data=raw,
                            )
                            observations.append(rows[address])
                    duplicates = {
                        key: value for key, value in sources.items() if len(value) > 1
                    }
                    for row in observations:
                        if row["mgmt_ip"] in duplicates:
                            row["duplicate_sources"] = duplicates[row["mgmt_ip"]]
                    db = get_db()
                    complete = bool(files) and not diagnostics
                    nested = db.in_transaction
                    if nested:
                        # Never commit an enclosing action or cache uncommitted UUIDs.
                        reconcile(db, observations, complete=complete)
                    else:
                        with db:
                            reconcile(db, observations, complete=complete)
                    metadata = {
                        "status": "fresh",
                        "loaded_at": datetime.now(UTC).isoformat(),
                        "oldest_source_at": min(
                            (r["last_updated"] for r in rows.values()), default=None
                        ),
                        "newest_source_at": max(
                            (r["last_updated"] for r in rows.values()), default=None
                        ),
                        "version": sha256(repr(signature).encode()).hexdigest(),
                        "duplicates": duplicates,
                        "diagnostics": diagnostics,
                        "field_warnings": sum(
                            len(row["diagnostics"]) for row in rows.values()
                        ),
                    }
                    ordered = dict(sorted(rows.items()))
                    if nested:
                        return ordered, metadata
                    self._snapshot = ordered
                    self._signature = signature
                    self._metadata = metadata
                return self._snapshot.copy(), self._metadata.copy()
            except (
                OSError,
                TypeError,
                ValueError,
                RecursionError,
                OverflowError,
            ) as exc:
                logger.warning("Inventory refresh failed: %s", exc)
                meta = dict(
                    self._metadata,
                    status="stale" if self._signature is not None else "unavailable",
                    error="Inventory file could not be read",
                    source=path.name if path else None,
                )
                return self._snapshot.copy(), meta

    @staticmethod
    def _invalid_constant(value):
        raise ValueError(f"Invalid JSON number {value}")

    @property
    def servers_data(self):
        return self.snapshot()[0]

    def projection(self, row, view):
        status = (
            "not_analyzed"
            if current_app.config.get("DCIM_BASE_URL")
            else "not_available"
        )
        if view == "legacy":
            return {**row["raw_data"], **row, "dcim_status": status}
        excluded = {"raw_data"}
        if view == "analytics":
            return {key: row[key] for key in ("mgmt_ip", "storage", "internal_devices")}
        if view == "summary":
            excluded.update({"network", "internal_devices", "storage"})
        projected = {key: value for key, value in row.items() if key not in excluded}
        projected["dcim_status"] = status
        return projected

    def power_by_serial(self):
        """Match dashboard readings only when one inventory row owns the serial."""
        rows, metadata = self.snapshot()
        if metadata["status"] != "fresh":
            return {}
        readings = {}
        for row in rows.values():
            serial = (row.get("serial") or "").casefold()
            if not serial:
                continue
            watts = row["power"]["avg"]
            if (
                serial in readings
                or row.get("duplicate_sources")
                or watts is None
                or watts < 0
            ):
                readings[serial] = None
            else:
                readings[serial] = {"watts": watts, "updated": row["last_updated"]}
        return readings

    def set_dcim_client(self, dcim_client):
        """Set or update DCIM client"""
        self.dcim_client = dcim_client
        self.dcim_analyzer = DCIMAnalyzer(self.dcim_client)

    def analyze_server_dcim(self, mgmt_ip: str) -> dict:
        """Analyze a single server against DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        server_data = self.servers_data.get(mgmt_ip)
        if not server_data:
            return {"status": "error", "error": f"Server {mgmt_ip} not found"}

        return self.dcim_analyzer.analyze_server(server_data)

    def analyze_servers_dcim(self, mgmt_ips: list[str] | None = None) -> dict:
        """Analyze multiple servers against DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        results = {}
        servers_to_analyze = mgmt_ips or []

        for ip in servers_to_analyze:
            results[ip] = self.analyze_server_dcim(ip)

        return {"status": "success", "results": results}

    def update_dcim(self, mgmt_ip: str, fields_to_update: list[str]) -> dict:
        """Update DCIM with server data"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        server_data = self.servers_data.get(mgmt_ip)
        if not server_data:
            return {"status": "error", "error": f"Server {mgmt_ip} not found"}

        return self.dcim_analyzer.update_dcim(server_data, fields_to_update)

    def update_servers_dcim(self, updates: dict[str, list[str]]) -> dict:
        """Update multiple servers in DCIM"""
        if not self.dcim_analyzer:
            return {"status": "error", "error": "DCIM integration not configured"}

        results = {}
        for ip, fields in updates.items():
            results[ip] = self.update_dcim(ip, fields)

        return {"status": "success", "results": results}

    def get_all_assets(self) -> list[dict[str, Any]]:
        """Include comparison results when a DCIM analyzer is attached."""
        servers = [self.projection(row, "legacy") for row in self.servers_data.values()]
        for server in servers:
            if self.dcim_analyzer:
                server.update(self.dcim_analyzer.analyze_server(server))
            else:
                server["dcim_status"] = (
                    "not_analyzed"
                    if current_app.config.get("DCIM_BASE_URL")
                    else "not_available"
                )
                server["dcim_message"] = ""
        return servers

    def get_server(self, mgmt_ip: str) -> dict:
        return self.servers_data.get(mgmt_ip, {})
