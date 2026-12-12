import html
import json
import os
import re
from pathlib import Path
from uuid import uuid4

import pytest

from omegaApp.modules.inventory_fields import normalize
from omegaApp.powerConsumer import estimate_costs
from omegaApp.routes.server_dashboard import dcim_manager


def inventory(app):
    folder = Path(app.config["SERVERS_DATA_DIR"])
    folder.mkdir(exist_ok=True)
    return folder


def test_field_normalization():
    row = normalize(
        {
            "Serial": "s",
            "Power": {"Max": "110.25", "Min": 0},
            "Temperature": {"Avg": False},
            "Location": {"U": 7},
            "Processors": {"CPUCount": "2", "CorePerCPU": "4"},
            "Storage": {"Disks": {"ctrl": [None, {"CapacityBytes": 1073741824}]}},
            "InternalDevices": {},
            "TotalSystemMemoryGiB": "NaN",
        }
    )
    assert row["serial"] == "s" and row["location"]["u"] == "7"
    assert row["power"] == {"avg": None, "max": 110.25, "min": 0}
    assert row["temperature"]["avg"] is None and row["memory"]["total"] is None
    assert row["processors"]["total_cores"] == 8
    assert row["storage"]["disks"]["ctrl"][0]["capacity_gb"] == 1
    assert {item.split(":")[0] for item in row["diagnostics"]} == {
        "Temperature.avg",
        "Storage.Disks.ctrl[0]",
        "InternalDevices",
        "memory.total",
    }


def test_provenance_stale_and_compact_views(app, client):
    folder = inventory(app)
    older = folder / "z.json"
    newer = folder / "a.json"
    older.write_text('{"s":{"hostname":"old"}, "b":{}}')
    newer.write_text(
        '{"s":{"hostname":"new","Storage":{"Disks":{"ctrl":[{"Model":"ssd"}]}}}}'
    )
    os.utime(older, (100, 100))
    os.utime(newer, (200, 200))
    url = "/api/servers?view=summary&limit=1"
    one = client.get(url).json
    assert one["total"] == 2 and one["data"][0]["mgmt_ip"] == "b"
    two = client.get(url + "&offset=1&version=" + one["snapshot"]["version"]).json
    row = two["data"][0]
    assert row["hostname"] == "new" and row["source"] == newer.name
    assert not {"raw_data", "storage", "network", "Storage"} & row.keys()
    assert {source["file"] for source in row["duplicate_sources"]} == {
        older.name,
        newer.name,
    }
    detail = client.get("/api/servers/s?view=detail").json["data"]
    assert (
        "raw_data" not in detail
        and detail["storage"]["disks"]["ctrl"][0]["model"] == "ssd"
    )
    assert "raw_data" in client.get("/api/servers/s").json["data"]
    newer.write_text("{")
    stale = client.get(url).json["snapshot"]
    assert (
        stale["status"] == "stale"
        and stale["loaded_at"] == one["snapshot"]["loaded_at"]
    )
    assert (
        client.post(
            "/api/servers/s/dcim/update", json={"fields": ["hostname"]}
        ).status_code
        == 409
    )
    newer.unlink()
    assert client.get(url + "&version=" + one["snapshot"]["version"]).status_code == 409
    assert client.get("/api/servers/s?view=detail").json["data"]["hostname"] == "old"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"mgmt_ips": []},
        {"mgmt_ips": "abc"},
        {"analyze_all": "true"},
        {"analyze_all": True, "mgmt_ips": []},
        {"mgmt_ips": ["x"] * 26},
    ],
)
def test_implicit_or_oversize_batches_do_not_contact_dcim(client, monkeypatch, payload):
    monkeypatch.setattr(
        dcim_manager, "refresh_auth", lambda: pytest.fail("unexpected IO")
    )
    assert client.post("/api/servers/dcim/analyze", json=payload).status_code == 400


def test_batch_persists_partial_outcome_and_checks_owner(app, client, monkeypatch):
    (inventory(app) / "assets.json").write_text('{"a":{"hostname":"A"}}')
    monkeypatch.setattr(dcim_manager, "refresh_auth", lambda: True)
    calls = []

    def update(row, fields):
        calls.append((row["mgmt_ip"], fields))
        return {"status": "success", "updated_fields": fields}

    monkeypatch.setattr(dcim_manager, "update_server", update)
    bid = str(uuid4())
    payload = {"batch_id": bid, "updates": {"absent": ["hostname"], "a": ["hostname"]}}
    response = client.post("/api/servers/dcim/update", json=payload)
    assert response.status_code == 502
    assert response.json["results"]["a"]["status"] == "success"
    assert response.json["results"]["absent"]["status"] == "error"
    assert client.post("/api/servers/dcim/update", json=payload).status_code == 409
    assert calls == [("a", ["hostname"])]
    path = "/api/servers/dcim/batches/" + bid
    assert client.get(path).json["results"] == response.json["results"]
    assert client.get(path, environ_overrides={"REMOTE_USER": "bob"}).status_code == 404


def test_estimates_share_chart_and_table_values(app, client):
    app.config.update(POWER_PRICE_PER_KWH=1, POWER_OVERHEAD_FACTOR=2)
    with app.app_context():
        assert estimate_costs("12.5")["basicCosts"] == [0.01, 0.30, 9, 109.5]
        assert estimate_costs(0)["totalCosts"] == [0, 0, 0, 0]
        assert estimate_costs("bad") is None
    page = client.post(
        "/powerConsumer/search", data={"query": "Web", "selectType": "server"}
    ).get_data(as_text=True)
    dto = json.loads(
        html.unescape(re.search(r"data-estimate='([^']+)'", page).group(1))
    )
    for value in dto["basicCosts"] + dto["totalCosts"]:
        assert f"{value:.2f} ₪" in page


def test_ambiguous_server_shows_candidates_without_writing(monkeypatch):
    from omegaApp.modules.dcim_analyzer import DCIMAnalyzer
    from omegaApp.modules.dcim_client import DCIMClient

    client = DCIMClient()
    monkeypatch.setattr(
        client,
        "iter_assets",
        lambda *_: [{"id": "a", "name": "same"}, {"id": "b", "name": "same"}],
    )
    monkeypatch.setattr(
        client, "get_asset_details", lambda *_: pytest.fail("ambiguous read")
    )
    monkeypatch.setattr(
        client, "update_asset", lambda *_: pytest.fail("ambiguous write")
    )
    analyzer = DCIMAnalyzer(client)
    for result in (
        analyzer.analyze_server({"hostname": "same"}),
        analyzer.update_dcim({"hostname": "same"}, ["hostname"]),
    ):
        assert result["status"] == "error"
        assert [r["id"] for r in result["candidates"]] == ["a", "b"]


def test_deferred_batch_runs_in_worker_and_rechecks_identity(app, client, monkeypatch):
    folder = inventory(app)
    file = folder / "input.json"
    file.write_text('{"a":{"hostname":"before"},"b":{"hostname":"keep"}}')
    monkeypatch.setattr(
        dcim_manager, "refresh_auth", lambda: pytest.fail("submission did external IO")
    )
    submitted = client.post(
        "/api/servers/dcim/update",
        json={"deferred": True, "updates": {"a": ["hostname"], "b": ["hostname"]}},
    )
    assert submitted.status_code == 202
    receipt_path = "/api/servers/dcim/batches/" + submitted.json["batch_id"]
    assert client.get(receipt_path).json["counts"] == {"queued": 2}
    file.write_text('{"a":{"hostname":"changed"},"b":{"hostname":"keep"}}')
    calls = []
    monkeypatch.setattr(dcim_manager, "refresh_auth", lambda: True)

    def update(row, fields):
        calls.append(row["hostname"])
        return {"status": "success", "updated_fields": fields}

    monkeypatch.setattr(dcim_manager, "update_server", update)
    runner = app.test_cli_runner()
    result = runner.invoke(args=["inventory-worker", "--once"])
    assert result.exit_code == 0, result.exception
    receipt = client.get(receipt_path).json
    assert calls == ["keep"] and receipt["complete"]
    assert receipt["counts"] == {"success": 1, "error": 1}
    assert runner.invoke(args=["inventory-worker", "--once"]).exit_code == 0
    assert calls == ["keep"]


def test_interrupted_deferred_write_never_replays(app, client, monkeypatch):
    from omegaApp.db import get_db

    (inventory(app) / "assets.json").write_text('{"a":{"hostname":"A"}}')
    result = client.post(
        "/api/servers/dcim/update",
        json={"updates": {"a": ["hostname"]}, "deferred": True},
    )
    batch = result.json["batch_id"]
    with app.app_context():
        db = get_db()
        with db:
            db.execute(
                "UPDATE inventory_batch_items SET status='processing' WHERE batch_id=?",
                (batch,),
            )
    monkeypatch.setattr(
        dcim_manager, "refresh_auth", lambda: pytest.fail("unexpected replay")
    )
    assert (
        app.test_cli_runner().invoke(args=["inventory-worker", "--once"]).exit_code == 0
    )
    receipt = client.get("/api/servers/dcim/batches/" + batch).json
    assert receipt["complete"] and receipt["results"]["a"]["status"] == "unknown"


def test_power_summary_and_inventory_measurement_require_unique_serial(app, client):
    raw = {
        "a": {"Serial": "srv2023001", "Power": {"Avg": 0}},
        "b": {"Serial": "SRV2023002", "Power": {"Avg": 150}},
        "c": {"Serial": "SRV2023002", "Power": {"Avg": 175}},
        "d": {"Power": {"Avg": 200}},
    }
    file = inventory(app) / "sensors.json"
    file.write_text(json.dumps(raw))

    def results():
        return client.post(
            "/powerConsumer/search", data={"query": "Server", "type": "server"}
        ).get_data(as_text=True)

    page = results()
    assert "3 מתוך 3" in page
    assert "1,400 ואט" in page
    assert "1,008.00 קוט״ש" in page
    assert page.count("הספק ממוצע במלאי השרתים") == 1
    assert "<strong>0 ואט</strong>" in page
    file.write_text("{")
    assert "הספק ממוצע במלאי השרתים" not in results()


def test_zero_tariff_preserves_energy_and_invalid_load_does_not_crash(app):
    app.config["POWER_PRICE_PER_KWH"] = 0
    with app.app_context():
        estimate = estimate_costs(125)
        assert estimate["energyKwh"] == [0.13, 3, 90, 1095]
        assert estimate["totalCosts"] == [0, 0, 0, 0]
        assert estimate_costs("1e200") is None


def test_power_summary_counts_zero_and_excludes_missing_load(client, monkeypatch):
    from omegaApp.modules.server_manager import MOCK_SERVERS

    monkeypatch.setitem(
        MOCK_SERVERS["srv-001"], "powerConsumer", {"estimatedLoad": 0, "nameplate": 750}
    )
    monkeypatch.setitem(
        MOCK_SERVERS["srv-002"],
        "powerConsumer",
        {"estimatedLoad": None, "nameplate": 1000},
    )
    page = client.post(
        "/powerConsumer/search", data={"query": "Server", "type": "server"}
    ).get_data(as_text=True)
    assert "2 מתוך 3" in page
    assert "252.00 קוט״ש" in page
    assert "אין אומדן הספק תקין" in page
