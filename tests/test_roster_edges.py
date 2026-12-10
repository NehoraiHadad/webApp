from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from omegaApp import duty_roster
from omegaApp.db import get_db

API = "/duty-roster/api/"


def member(client, name):
    return client.post(
        API + "members", json={"name": name, "employee_number": name}
    ).json["id"]


def test_manual_assignment_can_override_preference_but_respects_unavailability(client):
    first, second = member(client, "A"), member(client, "B")
    rule = {
        "member_id": first,
        "constraint_type": "fixed",
        "day_of_week": 1,
        "is_available": True,
    }
    assert client.post(API + "constraints", json=rule).status_code == 201
    existing = {"date": "2027-03-01", "member_id": first}
    assert client.post(API + "assignments", json=existing).status_code == 201
    replacement = {**existing, "member_id": second, "notes": "approved change"}
    assert client.post(API + "assignments", json=replacement).status_code == 200
    result = client.post(API + "roster/auto-schedule", json={"month": "2027-03"})
    assert result.status_code == 200
    rows = client.get(
        API + "assignments?start_date=2027-03-01&end_date=2027-03-08"
    ).json
    assert (rows[0]["member_id"], rows[0]["notes"]) == (second, "approved change")
    assert rows[-1]["member_id"] == first
    assert (
        client.post(
            API + "constraints",
            json={**rule, "member_id": second, "is_available": False},
        ).status_code
        == 201
    )
    assert client.post(API + "assignments", json=replacement).status_code == 409


def test_rule_uses_only_its_own_date_selector(client, app):
    worker = member(client, "A")
    rule = {
        "member_id": worker,
        "constraint_type": "fixed",
        "day_of_week": 1,
        "specific_date": "2027-03-02",
        "is_available": False,
    }
    assert client.post(API + "constraints", json=rule).status_code == 201
    assert client.get(API + "constraints").json[0]["specific_date"] is None
    # Older records can contain values for both selectors.
    with app.app_context(), get_db() as db:
        db.execute("UPDATE member_constraints SET specific_date='2027-03-02'")
    assert (
        client.post(
            API + "assignments", json={"date": "2027-03-02", "member_id": worker}
        ).status_code
        == 201
    )
    assert (
        client.post(
            API + "assignments", json={"date": "2027-03-01", "member_id": worker}
        ).status_code
        == 409
    )
    assert (
        client.post(API + "constraints", json={**rule, "day_of_week": True}).status_code
        == 400
    )
    assert client.post(API + "roster/auto-schedule", json=[]).status_code == 400


def test_deactivation_preserves_current_duty_in_roster_time_zone(
    client, app, monkeypatch
):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 3, 1, 23, 30, tzinfo=ZoneInfo("UTC")).astimezone(tz)

    monkeypatch.setattr(duty_roster, "datetime", Clock)
    worker = member(client, "A")
    for day in ("2027-03-01", "2027-03-02", "2027-03-03"):
        assert (
            client.post(
                API + "assignments", json={"member_id": worker, "date": day}
            ).status_code
            == 201
        )
    assert client.delete(API + f"members/{worker}").status_code == 200
    rows = client.get(API + "roster?days=2").json
    assert [(r["date"], r["member_name"]) for r in rows] == [("2027-03-02", "A")]


def test_new_constraint_reports_conflicts_without_changing_saved_assignments(client):
    assigned, replacement = member(client, "A"), member(client, "B")
    day = "2027-03-01"
    assert (
        client.post(
            API + "assignments",
            json={"member_id": assigned, "date": day, "notes": "original"},
        ).status_code
        == 201
    )
    body = {
        "member_id": assigned,
        "constraint_type": "fixed",
        "day_of_week": 1,
        "is_available": False,
    }
    response = client.post(API + "constraints", json=body)
    assert response.json["conflicts"] == {"total": 1, "dates": [day]}
    lookup = API + f"assignments?start_date={day}&end_date={day}"
    original = client.get(lookup).json[0]
    assert original["has_conflict"] and original["notes"] == "original"
    assert (
        client.post(API + "roster/auto-schedule", json={"month": "2027-03"}).status_code
        == 200
    )
    assert client.get(lookup).json == [original]
    assert (
        client.post(
            API + "assignments", json={"member_id": replacement, "date": day}
        ).status_code
        == 200
    )
    updated = client.get(lookup).json[0]
    assert updated["id"] == original["id"]
    assert updated["member_id"] == replacement and not updated["has_conflict"]


def test_schedule_prefetches_monthly_load_and_rules(app, client):
    from omegaApp import roster_service

    a, b = member(client, "A"), member(client, "B")
    with app.app_context(), get_db() as db:
        db.executemany(
            "INSERT INTO duty_assignments(member_id,date) VALUES(?,?)",
            [(a, "2027-01-01"), (a, "2027-02-28")],
        )
        statements = []
        db.set_trace_callback(statements.append)
        result = roster_service.schedule(db, "2027-01-31", "2027-02-02")
        db.set_trace_callback(None)
        assert [r["member_id"] for r in result] == [b, b, a]
        assert (
            len([s for s in statements if s.lstrip().upper().startswith("SELECT ")])
            == 3
        )


def test_calendar_identity_hours_and_overnight_dst_transition(client, app):

    from icalendar import Calendar

    worker = member(client, "A")
    day = "2027-03-27"
    app.config.update(
        ROSTER_SHIFT_START="22:30", ROSTER_SHIFT_END="06:15", ROSTER_TZ="Europe/Berlin"
    )
    body = {"date": day, "member_id": worker}
    assert client.post(API + "assignments", json=body).status_code == 201

    def exported():
        response = client.get(API + f"export/outlook?start_date={day}&end_date={day}")
        assert response.status_code == 200
        return Calendar.from_ical(response.data).walk("VEVENT")[0]

    event = exported()
    assert event.decoded("dtstart") == datetime(2027, 3, 27, 21, 30, tzinfo=UTC)
    assert event.decoded("dtend") == datetime(2027, 3, 28, 4, 15, tzinfo=UTC)
    assert (
        client.post(API + "assignments", json={**body, "notes": "updated"}).status_code
        == 200
    )
    assert exported()["uid"] == event["uid"]
    with app.app_context():
        board_id = (
            get_db()
            .execute("SELECT value FROM roster_settings WHERE key='calendar_id'")
            .fetchone()[0]
        )
    app.config["ROSTER_CALENDAR_ID"] = board_id
    assert exported()["uid"] == event["uid"]
    app.config["ROSTER_CALENDAR_ID"] = "second-board"
    assert exported()["uid"] != event["uid"]


def test_invalid_roster_settings_fail_validation():
    import pytest

    from omegaApp.roster_service import validate_roster_config

    for name, value in (
        ("ROSTER_TZ", "Unknown/Test"),
        ("ROSTER_SHIFT_START", "24:00"),
        ("ROSTER_SHIFT_END", "08:00"),
        ("ROSTER_CALENDAR_ID", []),
    ):
        with pytest.raises(ValueError, match=name):
            validate_roster_config({name: value})
