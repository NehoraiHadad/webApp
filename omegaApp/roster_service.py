from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event
from werkzeug.exceptions import BadRequest


def parse_date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError
        return day
    except (TypeError, ValueError):
        raise BadRequest("Expected date in YYYY-MM-DD format")


def bounded_int(value, maximum):
    try:
        number = int(str(value))
        if 1 <= number <= maximum:
            return number
    except (TypeError, ValueError):
        pass
    raise BadRequest(f"Expected a number between 1 and {maximum}")


def date_range(params, default_days=31):
    first = parse_date(params.get("start_date", date.today().isoformat()))
    try:
        last = (
            parse_date(params["end_date"])
            if params.get("end_date")
            else first + timedelta(days=default_days - 1)
        )
    except OverflowError:
        raise BadRequest("Invalid date range")
    if not 0 <= (last - first).days <= 3660:
        raise BadRequest("Invalid date range")
    return first.isoformat(), last.isoformat()


def month_range(params):
    first = parse_date(str(params.get("month", "")) + "-01")
    count = bounded_int(params.get("months", 1), 24)
    year, month = divmod(first.year * 12 + first.month - 1 + count - 1, 12)
    if year > 9999:
        raise BadRequest("Invalid month range")
    last = date(year, month + 1, monthrange(year, month + 1)[1])
    return first.isoformat(), last.isoformat()


def assignments(db, first, last):
    return [
        dict(r)
        for r in db.execute(
            """SELECT a.*, m.name AS member_name, m.employee_number
        FROM duty_assignments a JOIN team_members m ON a.member_id=m.id
        WHERE a.date BETWEEN ? AND ? ORDER BY a.date""",
            (first, last),
        )
    ]


def candidates(db, day):
    active = {
        r[0] for r in db.execute("SELECT id FROM team_members WHERE status='active'")
    }
    rules = db.execute(
        """SELECT member_id,is_available FROM member_constraints
        WHERE specific_date=? OR (constraint_type='fixed' AND day_of_week=strftime('%w',?))""",
        (day, day),
    )
    positive, negative = set(), set()
    for member, allowed in rules:
        (positive if allowed else negative).add(member)
    available = active - negative
    return available, available & positive


def schedule(db, first, last):
    day = parse_date(first)
    end = parse_date(last)
    result = []
    while day <= end:
        key = day.isoformat()
        if not db.execute(
            "SELECT 1 FROM duty_assignments WHERE date=?", (key,)
        ).fetchone():
            available, preferred = candidates(db, key)
            counts = dict(
                db.execute(
                    """SELECT member_id,count(*) FROM duty_assignments
                WHERE date LIKE ? GROUP BY member_id""",
                    (key[:7] + "%",),
                )
            )
            member = min(
                preferred or available,
                key=lambda m: (counts.get(m, 0), m),
                default=None,
            )
            name = None
            if member is not None:
                db.execute(
                    "INSERT INTO duty_assignments(member_id,date) VALUES (?,?)",
                    (member, key),
                )
                name = db.execute(
                    "SELECT name FROM team_members WHERE id=?", (member,)
                ).fetchone()[0]
            result.append({"date": key, "member_id": member, "member_name": name})
        if day == end:
            break
        day += timedelta(days=1)
    return result


def calendar_bytes(rows, tz_name):
    calendar = Calendar()
    calendar.add("prodid", "-//OmegaApp//Duty Roster//HE")
    calendar.add("version", "2.0")
    zone = ZoneInfo(tz_name)
    for row in rows:
        day = parse_date(row["date"])
        event = Event()
        event.add("uid", f"duty-{day}@omegaapp.local")
        event.add("dtstamp", datetime.now(timezone.utc))
        for field, hour in (("dtstart", 8), ("dtend", 20)):
            event.add(
                field, datetime.combine(day, time(hour), zone).astimezone(timezone.utc)
            )
        event.add("summary", "תורן - " + row["member_name"])
        event.add("description", row["notes"] or "")
        calendar.add_component(event)
    return calendar.to_ical()
