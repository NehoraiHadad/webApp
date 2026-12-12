import json
from pathlib import Path

from omegaApp.db import get_db


def inventory(app, rows):
    source = Path(app.config["SERVERS_DATA_DIR"]) / "sample.json"
    source.parent.mkdir(exist_ok=True)
    source.write_text(json.dumps(rows))
    return source


def insert_panel(db):
    db.execute("""INSERT INTO panels(dcim_id,room,rack,u,size,destination,status,how_many_ports_remain)
                  VALUES ('P1','x','Rack 1','U02','2','Z',1,'3')""")
    db.execute("""INSERT INTO panels(dcim_id,room,rack,u,inventory_missing)
                  VALUES ('old','x','Rack 1','U01',1)""")


def test_elevation_with_measurement_coverage_and_owned_upgrades(app, client):
    place = {"Room": "X", "Rack": "RACK 1", "DataCenter": "North"}
    file = inventory(
        app,
        {
            "zero": {
                "Serial": "S1",
                "Location": {**place, "U": 3},
                "Power": {"Avg": 0},
                "private": "SECRET",
            },
            "other": {
                "Serial": "S2",
                "Location": {**place, "U": "5U"},
                "Power": {"Avg": -1},
            },
        },
    )
    with app.app_context(), get_db() as db:
        insert_panel(db)
        db.execute("""INSERT INTO automations(instance_id,user_id,serial_number,status,automation_type)
                      VALUES ('job','alice','s1','queued','server_upgrade')""")
    assert client.get("/topology/").status_code == 200
    response = client.get("/topology/data")
    assert response.cache_control.no_store
    assert b"SECRET" not in response.data
    (rack,) = response.json["racks"]
    assert (rack["servers"], rack["panels"], rack["watts"], rack["measured"]) == (
        2,
        1,
        0,
        1,
    )
    assert rack["conflicts"] == [3]
    unmeasured, server, panel = rack["items"]
    assert unmeasured["watts"] is None
    assert server["url"] == "/assets/S1" and server["flags"] and server["conflict"]
    assert panel["ports"] == 3 and panel["url"].startswith("/panels/?")
    client.environ_base["REMOTE_USER"] = "bob"
    assert not client.get("/topology/data").json["racks"][0]["items"][1]["flags"]
    file.write_text("{")
    stale = client.get("/topology/data").json
    assert stale["inventory"] == "stale" and stale["racks"]


def test_ambiguous_locations_and_duplicate_identity(app, client):
    inventory(
        app,
        {
            site: {
                "Serial": "duplicate",
                "Power": {"Avg": 1},
                "Location": {
                    "Room": "X",
                    "Rack": "Rack 1",
                    "U": "2",
                    "DataCenter": site,
                },
            }
            for site in ("North", "South")
        },
    )
    with app.app_context(), get_db() as db:
        insert_panel(db)
    data = client.get("/topology/data").json
    assert len(data["racks"]) == 3
    for rack in data["racks"]:
        assert not rack["conflicts"] and rack["attention"]
        if rack["servers"]:
            assert rack["watts"] is None and rack["items"][0]["url"] is None


def test_unplaced_hardware_does_not_imply_a_shared_rack(app, client):
    inventory(app, {"a": {"Location": {"U": 1}}, "b": {"Location": {"U": "U01"}}})
    (group,) = client.get("/topology/data").json["racks"]
    assert not group["conflicts"] and group["attention"] == 2
