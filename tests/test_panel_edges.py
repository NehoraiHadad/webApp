from uuid import uuid4

from omegaApp.db import get_db


def panels(app, records):
    with app.app_context(), get_db() as db:
        db.executemany(
            """INSERT INTO panels(dcim_id,rack,destination,classification,how_many_ports_remain,
                                  room,status,interface) VALUES (?,?,?,?,?,'X','True','RJ')""",
            records,
        )


def search(client, start="A", end="C", **extra):
    return client.post(
        "/panels/find_routes",
        json={
            "interfaceType": "RJ",
            "startRack": start,
            "endRack": end,
            "startRoom": "X",
            "endRoom": "X",
            "minPorts": 1,
            **extra,
        },
    )


def test_composite_keys_and_classification(app, client):
    # The two graph entries previously had identical underscore-joined identifiers.
    panels(app, [("p_x", "A", "C", "red+black", "1"), ("p", "Z", "x_C", "black", "1")])
    routes = search(client, classification="red").json
    assert [[step["panelId"] for step in r] for r in routes] == [["p_x"]]
    assert (
        search(client, start="Z", end="x_C", classification="black").json[0][0][
            "panelId"
        ]
        == "p"
    )


def test_no_colour_crossing_via_dual_panel(app, client):
    panels(
        app,
        [
            ("x", "A", "B", "red", "1"),
            ("y", "B", "D", "red+black", "1"),
            ("z", "D", "C", "black", "1"),
        ],
    )
    assert search(client, classification="red+black").json == []


def test_stale_topology_and_removed_destination_rejected(app, client):
    panels(app, [("p", "A", "C", "red", "C: 2, old: 2")])
    step = search(client).json[0][0]
    with app.app_context(), get_db() as db:
        db.execute("UPDATE panels SET rack='B' WHERE dcim_id='p'")
    for stale in [step, {"panelId": "p", "destination": "old"}]:
        response = client.post(
            "/panels/reservations",
            json={"steps": [stale], "count": 1, "requestId": str(uuid4())},
        )
        assert response.status_code == 409
    with app.app_context():
        assert get_db().execute("SELECT count(*) FROM reservations").fetchone()[0] == 0


def test_identity_revision_allows_remaining_capacity(app, client):
    panels(app, [("p", "A", "C", "black", "3")])
    route = search(client).json[0]
    with app.app_context(), get_db() as db:
        db.execute("UPDATE panels SET how_many_ports_remain='2' WHERE dcim_id='p'")
    payload = {"requestId": str(uuid4()), "steps": route, "count": 1}
    assert client.post("/panels/reservations", json=payload).status_code == 200
    assert client.post("/panels/reservations", json=payload).status_code == 200
    with app.app_context():
        assert (
            get_db().execute("SELECT how_many_ports_remain FROM panels").fetchone()[0]
            == "C: 1"
        )


def test_zero_free_ports_cannot_be_requested(app, client):
    panels(app, [("p", "A", "C", "red", "0")])
    assert search(client, minPorts=0).status_code == 400
    assert search(client, classification="unexpected").status_code == 400


def test_capacity_and_room_scoped_racks(app, client):
    panels(
        app,
        [
            ("p", "A", "B", "red", "B: 2"),
            ("q", "A", "D", "red", "4"),
            ("s", "C", "D", "red", "D: wrong"),
        ],
    )
    with app.app_context(), get_db() as db:
        db.execute("UPDATE panels SET capacity=8 WHERE dcim_id='p'")
        db.execute("UPDATE panels SET room='Y' WHERE dcim_id='q'")
    stats = client.get("/panels/get_panel_statistics").json
    assert stats["summaryStats"]["totalRacks"] == 3
    assert stats["classificationStats"]["red"]["rackCount"] == 3
    assert stats["summaryStats"]["ports"] == {
        "total": 8,
        "available": 2,
        "used": 6,
        "utilization": 75.0,
        "measuredPanels": 1,
        "unknownCapacityPanels": 1,
        "missingPanels": 0,
        "invalidPanels": 1,
    }
    assert stats["roomStats"]["Y"]["portUtilization"] is None
    assert (
        client.post(
            "/panels/p/edit", json={"how_many_ports_remain": "B: 9"}
        ).status_code
        == 400
    )
    rows = client.post(
        "/panels/get_panels", json={"filterRoom": "Y", "filterTextInput": "zz"}
    ).json
    assert not rows["panelsData"]


def test_disconnected_and_token_tampering_leave_ports_intact(app, client):
    panels(app, [("p", "A", "B", "red", "2"), ("q", "D", "C", "red", "2")])
    step = search(client, start="A", end="B").json[0][0]
    for invalid in [
        [step, {"panelId": "q", "destination": "C"}],
        [{"panelId": "p", "destination": "B"}, {"panelId": "q", "destination": "C"}],
    ]:
        response = client.post(
            "/panels/reservations",
            json={"requestId": str(uuid4()), "count": 1, "steps": invalid},
        )
        assert response.status_code == 409
    with app.app_context():
        assert not get_db().execute("SELECT 1 FROM panel_sync").fetchone()
        assert {
            r[0] for r in get_db().execute("SELECT how_many_ports_remain FROM panels")
        } == {"2"}


def test_delivery_conflict_and_paused_queue(app, client, monkeypatch):
    from unittest.mock import Mock

    from omegaApp.panel_ports import deliver

    panels(app, [("p", "A", "B", "red", "2")])
    app.config["DCIM_WRITE_ENABLED"] = False
    remote = Mock()
    monkeypatch.setattr(app.extensions["dcim_transport"], "asset", remote)
    assert client.post("/panels/p/edit", json={"name": "desired"}).json["pending"]
    remote.assert_not_called()
    with app.app_context():
        db = get_db()
        assert db.execute("SELECT state FROM panel_sync").fetchone()[0] == "paused"
        app.config["DCIM_WRITE_ENABLED"] = True
        remote.return_value.json.return_value = {"id": "p", "name": "changed elsewhere"}
        assert not deliver("p")
        assert db.execute("SELECT state,last_error FROM panel_sync").fetchone()[:] == (
            "conflict",
            "remote_value_changed",
        )
        remote.assert_called_once_with("p")


def test_panel_search_literal_identifiers_and_partial_locations(app, client):
    panels(
        app,
        [("a%0", "rack-105", "C", "red", "3"), ("next", "rack-205", "D", "red", "2")],
    )
    with app.app_context(), get_db() as db:
        db.execute("UPDATE panels SET room='north',name='test_2' WHERE dcim_id='a%0'")

    def ids(text):
        result = client.post("/panels/get_panels", json={"filterTextInput": text})
        return [row["dcim_id"] for row in result.json["panelsData"]]

    for text in ("a%0", "Ort", "-10", "_2"):
        assert ids(text) == ["a%0"]
    assert not ids("%")
    assert not ids("nex")


def test_pending_edits_merge_with_latest_inventory_and_reject_absent_assets(
    app, client, monkeypatch
):
    from omegaApp.modules.dcim_client import DCIMClient
    from omegaApp.panel_ports import deliver

    app.config.update(DCIM_INVENTORY_SCOPE="site", DCIM_CONFIRMED_FULL_SCOPE=True)
    inventory = {
        key: {
            "id": key,
            "type": "patch-panel",
            "name": key,
            "location": "/X/row/A/U01/" + key,
            "customProperties": {
                "status": "true",
                "interface": "RJ",
                "destination": "C",
                "how_many_ports_remain": "3",
            },
        }
        for key in ("target", "unrelated")
    }
    monkeypatch.setattr(
        DCIMClient,
        "search_pages",
        lambda self, kind: [(list(inventory.values()), len(inventory))],
    )
    monkeypatch.setattr(
        DCIMClient, "get_asset_details", lambda self, key: inventory[key]
    )
    pull = "/panels/admin/pullallpanels"
    path = "/panels/target/edit"
    assert client.post(pull).json["reconciled"]
    assert (
        client.get("/panels/get_panel_statistics").json["summaryStats"]["activePanels"]
        == 2
    )
    assert client.post(path, json={"name": "new name"}).json["pending"]
    revision = client.get(path).json["revision"]
    inventory["target"]["location"] = "/X/row/B/U01/target"
    assert client.post(pull).json["reconciled"]
    after = client.get(path).json
    assert (after["name"], after["rack"]) == ("new name", "B")
    assert (
        client.post(path, json={"name": "stale", "revision": revision}).status_code
        == 409
    )
    route = search(client, start="B").json[0]
    del inventory["target"]
    assert client.post(pull).json["reconciled"]
    assert client.get(path).json["inventory_missing"] == 1
    assert client.post(path, json={"name": "missing"}).status_code == 409
    assert search(client, start="B").json == []
    assert (
        client.post(
            "/panels/reservations",
            json={
                "requestId": str(uuid4()),
                "steps": route,
                "count": 1,
            },
        ).status_code
        == 409
    )
    with app.app_context():
        assert not deliver("target", retry_blocked=True)
        assert get_db().execute("SELECT state,last_error FROM panel_sync").fetchone()[
            :
        ] == ("conflict", "asset_missing")


def test_failed_readback_keeps_reservation_and_conflict_blocks_new_allocations(
    app, client, monkeypatch
):
    from unittest.mock import Mock

    from omegaApp.panel_ports import deliver

    panels(app, [("p", "A", "C", "red", "3")])
    route = search(client).json[0]

    def reserve():
        return client.post(
            "/panels/reservations",
            json={"requestId": str(uuid4()), "steps": route, "count": 1},
        )

    assert reserve().status_code == 200
    remote = Mock()
    remote.return_value.headers = {}
    props = {"destination": "C", "how_many_ports_remain": "3"}
    remote.return_value.json.return_value = {"id": "p", "customProperties": props}
    monkeypatch.setattr(app.extensions["dcim_transport"], "asset", remote)
    with app.app_context():
        assert not deliver("p")
        assert (
            get_db().execute("SELECT state FROM panel_sync").fetchone()[0] == "pending"
        )
        props["destination"] = "other"
        assert not deliver("p")
        assert (
            get_db().execute("SELECT state FROM panel_sync").fetchone()[0] == "conflict"
        )
        assert sum(len(call.args) > 1 for call in remote.call_args_list) == 1
    assert not search(client).json
    assert reserve().status_code == 409
    del props["destination"]
    props["how_many_ports_remain"] = "C: 2"
    remote.return_value.json.return_value["name"] = "A to C"
    with app.app_context():
        assert deliver("p", retry_blocked=True)
    assert search(client).json
    assert sum(len(call.args) > 1 for call in remote.call_args_list) == 1


def test_room_labels_follow_app_config_and_confirmed_inventory(app, client):
    app.config["ROOM_NAMES"] = "north:צפון,invalid,south:דרום"
    with app.app_context(), get_db() as db:
        db.executemany(
            "INSERT INTO panels(dcim_id,room,inventory_missing) VALUES(?,?,?)",
            [("a", "North", 0), ("b", "South", 1)],
        )
    assert client.get("/panels/api/rooms").json == [{"value": "North", "label": "צפון"}]
    app.config["ROOM_NAMES"] = ""
    assert client.get("/panels/api/rooms").json == [{"value": "North", "label": "North"}]
