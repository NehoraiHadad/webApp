"""Hardware identity must survive changes in mutable inventory identifiers."""

import json
import sqlite3
from pathlib import Path
from uuid import UUID

from omegaApp.asset_registry import lookup, migrate, observe, observe_dcim, search
from omegaApp.db import get_db


def test_registry_migrates_without_app_context():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        migrate(db, "")
        migrate(db, "")
        for serial in ("", "N/A", "000", "System Serial Number", None):
            assert observe(db, serial, "test") is None
        key = observe(db, " srv-01 ", "ucs", hostname="host-1", ucs_dn="sys/unit-1")
        assert UUID(key).version == 4
        assert (
            observe(db, "SRV-01", "ucs", hostname="host-1", ucs_dn="sys/unit-1") == key
        )
        assert len(lookup(db, key)["history"]) == 1
        db.rollback()
        assert lookup(db, key) is None
    finally:
        db.close()


def write_inventory(app, rows):
    folder = Path(app.config["SERVERS_DATA_DIR"])
    folder.mkdir(exist_ok=True)
    temporary = folder / "inventory.tmp"
    temporary.write_text(json.dumps(rows))
    temporary.replace(folder / "inventory.json")


def test_changing_ip_name_and_location_and_reused_ip(app, client):
    write_inventory(
        app,
        {
            "10.0.0.1": {
                "serial": "Tag1",
                "hostname": "first",
                "location": {"rack": "R1"},
            }
        },
    )
    first = client.get("/api/assets/tag1").json
    assert first["hostname"] == "first"
    uid = first["asset_id"]
    assert (
        client.get("/api/server-context?serial=TAG1").json["identity"]["asset_id"]
        == uid
    )
    write_inventory(
        app,
        {
            "10.0.0.1": {"serial": "TAG11", "hostname": "first"},
            "10.0.0.2": {
                "serial": "tag1",
                "hostname": "next",
                "location": {"rack": "R2"},
            },
        },
    )
    item = client.get("/api/assets/" + uid).json
    assert item["location"]["rack"] == "R2"
    changes = item["history"][0]["changes"]
    assert changes["hostname"] == {"old": "first", "new": "next"}
    assert changes["mgmt_ip"]["old"] == "10.0.0.1"
    assert changes["location"]["old"] == {"rack": "R1"}
    assert client.get("/api/assets/tag11").json["asset_id"] != uid
    assert client.get("/api/assets?q=R2").json["total"] == 1
    assert (
        client.get("/api/assets?limit=1&offset=1").json["assets"][0]["serial"]
        == "TAG11"
    )
    assert client.get("/api/assets?limit=0").status_code == 400
    assert client.get("/api/assets/absent").status_code == 404
    assert (
        client.get("/api/assets", environ_overrides={"REMOTE_USER": ""}).status_code
        == 401
    )


def test_partial_inventory_preserves_unseen_and_conflicts_do_not_merge(app, client):
    write_inventory(app, {"addr1": {"serial": "A1"}, "addr2": {"serial": "A2"}})
    first = client.get("/api/assets/A1").json
    write_inventory(app, {"addr2": {"serial": "A2"}, "addr3": {"serial": "a2"}})
    assert client.get("/api/assets/A2").json["status"] == "conflict"
    assert client.get("/api/assets/A1").json["status"] == "active"
    write_inventory(app, {"addr2": {"serial": "A2"}})
    assert client.get("/api/assets/A1").json["status"] == "missing"
    assert client.get("/api/assets/A2").json["status"] == "active"
    write_inventory(app, {"addr-new": {"serial": "A1"}})
    restored = client.get("/api/assets/A1").json
    assert restored["asset_id"] == first["asset_id"]
    assert restored["status"] == "active"
    Path(app.config["SERVERS_DATA_DIR"], "inventory.json").write_text("{")
    assert client.get("/api/assets").json["inventory_status"] == "stale"
    assert client.get("/api/assets/A1").json["status"] == "active"


def test_external_ids_pin_to_unique_devices(app):
    with app.app_context(), get_db() as db:
        key = observe(db, "tag1", "dell", dell_tag="tag1", model="R640")
        assert (
            observe_dcim(db, "dcim-1", {"serialNumber": "tag1"}, expected="TAG1") == key
        )
        assert (
            observe_dcim(db, "dcim-2", {"serialNumber": "tag2"}, expected="TAG1")
            is None
        )
        assert (
            observe_dcim(db, "dcim-2", {"serialNumber": "tag2", "serial": "tag1"})
            is None
        )
        assert lookup(db, key)["dcim_id"] == "dcim-1"
        assert search(db, "R640")[0]["dell_tag"] == "TAG1"
        other = observe(db, "tag2", "dcim", dcim_id="dcim-1")
        assert other != key
        assert lookup(db, other)["dcim_id"] is None
        assert all(row["status"] == "conflict" for row in search(db))
        assert lookup(db, key)["conflict_reason"] == "dcim_id"


def test_global_dcim_search_records_only_hardware(client):
    assert (
        client.post(
            "/servers/search", data={"query": "SRV2023001", "type": "server"}
        ).status_code
        == 200
    )
    result = client.get("/api/assets/SRV2023001").json
    assert result["dcim_id"] == "srv-001"
    assert result["location"]["rack"] == "Rack-A01"
    client.post("/servers/search", data={"query": "RACK2023001", "type": "rack"})
    assert client.get("/api/assets/RACK2023001").status_code == 404
