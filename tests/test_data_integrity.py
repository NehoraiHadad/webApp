import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from icalendar import Calendar

from omegaApp.db import get_db, init_db
from omegaApp.migrations.upgrade import apply_schema


def test_migrate_legacy_and_repeat(tmp_path):
    db = sqlite3.connect(tmp_path / "legacy")
    db.executescript("""CREATE TABLE team_members(id INTEGER PRIMARY KEY,name TEXT,email TEXT,color TEXT);
        INSERT INTO team_members VALUES(7,'example','test@example.invalid','#123456');""")
    schema = Path("omegaApp/schema.sql").read_text()
    apply_schema(db, schema)
    db.execute("INSERT INTO duty_assignments(member_id,date) VALUES(7,'2025-01-01')")
    db.commit()
    apply_schema(db, schema)
    assert db.execute("SELECT employee_number,color FROM team_members").fetchone() == (
        "TEMP_7",
        "#123456",
    )
    assert db.execute("SELECT member_id FROM duty_assignments").fetchone() == (7,)
    assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)


def test_conflicting_constraints_counters_and_calendar(client, app):
    base = "/duty-roster/api/"
    member = client.post(
        base + "members", json={"name": "A,B", "employee_number": "1"}
    ).json["id"]
    client.post(
        base + "constraints",
        json={
            "member_id": member,
            "constraint_type": "fixed",
            "day_of_week": 1,
            "is_available": True,
        },
    )
    client.post(
        base + "constraints",
        json={
            "member_id": member,
            "constraint_type": "date",
            "specific_date": "2025-01-06",
            "is_available": False,
        },
    )
    result = client.post(base + "roster/auto-schedule", json={"month": "2025-01"})
    assert result.status_code == 200
    assert (
        next(r for r in result.json["assignments"] if r["date"] == "2025-01-06")[
            "member_id"
        ]
        is None
    )
    assert (
        client.post(
            base + "assignments", json={"member_id": member, "date": "2025-01-06"}
        ).status_code
        == 409
    )
    assert len(client.get(base + "roster?start_date=2025-01-07&days=7").json) == 7
    cal = Calendar.from_ical(
        client.get(base + "export/outlook/month?month=2025-01").data
    )
    events = cal.walk("VEVENT")
    assert len(events) == 30 and events[0]["summary"] == "תורן - A,B"
    client.delete(base + "assignments/2025-01-01")
    with app.app_context():
        assert (
            get_db().execute("SELECT duty_count FROM workload_history").fetchone()[0]
            == 29
        )
    client.delete(base + f"members/{member}")
    assert (
        len(
            client.get(
                base + "assignments?start_date=2025-01-01&end_date=2025-01-31"
            ).json
        )
        == 29
    )
    assert client.get(base + "roster?days=invalid").status_code == 400


def test_atomic_reservation_and_retry(app, client):
    with app.app_context(), get_db() as db:
        db.executemany(
            """INSERT INTO panels(dcim_id,rack,destination,how_many_ports_remain,status,room,interface)
            VALUES (?,?,?,?,'True','X','RJ')""",
            [("p_a", "A", "B", "B: 1"), ("p_b", "B", "C", "C: 1")],
        )

    def body(key, ids):
        return {
            "requestId": key,
            "steps": [
                {"panelId": p, "destination": "C" if p == "p_b" else "B"} for p in ids
            ],
            "count": 1,
        }

    def reserve(payload):
        return app.test_client().post(
            "/panels/reservations",
            json=payload,
            environ_overrides={"REMOTE_USER": "alice"},
        )

    assert reserve(body(str(uuid4()), ["p_a", "missing"])).status_code == 404
    attempts = [body(str(uuid4()), ["p_a", "p_b"]) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(reserve, attempts))
    codes = [r.status_code for r in replies]
    assert sorted(codes) == [200, 409]
    assert reserve(attempts[codes.index(200)]).status_code == 200
    with app.app_context():
        db = get_db()
        assert [
            r[0] for r in db.execute("SELECT how_many_ports_remain FROM panels")
        ] == ["B: 0", "C: 0"]
        assert db.execute("SELECT count(*) FROM panel_sync").fetchone()[0] == 2
        init_db()
        assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 1


def test_route_is_room_scoped_and_sorted_independently(app, client):
    with app.app_context(), get_db() as db:
        for key, room, rack, dest in [
            ("last", "X", "B", "C"),
            ("first", "X", "A", "B"),
            ("other", "Y", "B", "C"),
        ]:
            db.execute(
                """INSERT INTO panels(dcim_id,room,rack,destination,how_many_ports_remain,
                status,interface) VALUES(?,?,?,?,'1','True','RJ')""",
                (key, room, rack, dest),
            )
    data = {
        "startRack": "A",
        "endRack": "C",
        "startRoom": "X",
        "endRoom": "X",
        "minPorts": 1,
        "maxHops": 3,
        "classification": None,
        "interfaceType": "RJ",
    }
    rows = client.post("/panels/find_routes", json=data).json
    assert [[p["panelId"] for p in route] for route in rows] == [["first", "last"]]
    data["endRoom"] = "Y"
    assert client.post("/panels/find_routes", json=data).json == []


def test_panel_edit_revision_and_deferred_sync(app, client, monkeypatch):
    from unittest.mock import Mock

    from omegaApp.panel_ports import deliver

    with app.app_context(), get_db() as db:
        db.execute("INSERT INTO panels(dcim_id,name) VALUES ('p','initial')")
    path = "/panels/p/edit"
    initial = client.get(path).json
    changed = client.post(
        path, json={"revision": initial["revision"], "name": "changed"}
    )
    assert changed.json == {"success": True, "pending": True}
    assert (
        client.post(
            path, json={"revision": initial["revision"], "name": "stale"}
        ).status_code
        == 409
    )
    assert client.get(path).json["name"] == "changed"
    api = Mock()
    api.return_value.json.side_effect = [
        {"id": "p", "name": "initial"},
        {"id": "p", "name": "changed"},
    ]
    api.return_value.headers = {}
    monkeypatch.setattr(app.extensions["dcim_transport"], "asset", api)
    with app.app_context():
        assert deliver("p")
        assert deliver("p")
    assert api.call_count == 3
    assert api.call_args_list[0].args == ("p",)
    api.assert_any_call(
        "p", "PATCH", json=[{"op": "add", "path": "/name", "value": "changed"}]
    )
    api.assert_called_with("p")
