import re
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from icalendar import Calendar, Event
from werkzeug.exceptions import BadRequest


def validate_roster_config(config):
    try:
        ZoneInfo(config.get("ROSTER_TZ", "Asia/Jerusalem"))
    except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
        raise ValueError("ROSTER_TZ must be a valid IANA time zone") from error
    start = config.get("ROSTER_SHIFT_START", "08:00")
    end = config.get("ROSTER_SHIFT_END", "20:00")
    for setting, value in (("ROSTER_SHIFT_START", start), ("ROSTER_SHIFT_END", end)):
        if not isinstance(value, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value
        ):
            raise ValueError(f"{setting} must be a local time in HH:MM format")
    if start == end:
        raise ValueError("ROSTER_SHIFT_END must differ from ROSTER_SHIFT_START")
    calendar_id = config.get("ROSTER_CALENDAR_ID")
    if calendar_id is not None and (
        not isinstance(calendar_id, str) or not calendar_id.strip()
    ):
        raise ValueError("ROSTER_CALENDAR_ID must be a nonempty string when set")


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


def date_range(params, default_days=31, *, today=None):
    first = parse_date(params.get("start_date", (today or date.today()).isoformat()))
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
    rows = db.execute(
        """SELECT a.*, m.name AS member_name, m.employee_number,
                  EXISTS (SELECT 1 FROM member_constraints c
                      WHERE c.member_id=a.member_id AND c.is_available=0
                        AND ((c.constraint_type='date' AND c.specific_date=a.date)
                          OR (c.constraint_type='fixed' AND c.day_of_week=CAST(strftime('%w',a.date) AS INTEGER))))
                  AS has_conflict
           FROM duty_assignments a JOIN team_members m ON m.id=a.member_id
           WHERE a.date BETWEEN ? AND ? ORDER BY a.date""",
        (first, last),
    )
    return [{**row, "has_conflict": bool(row["has_conflict"])} for row in rows]


def constraint_conflicts(db, constraint_id):
    """Return a bounded sample plus the full count, including earlier assignments."""
    rows = db.execute(
        """SELECT a.date, COUNT(*) OVER () AS total
           FROM duty_assignments a JOIN member_constraints c ON c.member_id=a.member_id
           WHERE c.id=? AND c.is_available=0
             AND ((c.constraint_type='date' AND c.specific_date=a.date)
               OR (c.constraint_type='fixed' AND c.day_of_week=CAST(strftime('%w',a.date) AS INTEGER)))
           ORDER BY a.date LIMIT 10""",
        (constraint_id,),
    ).fetchall()
    return {
        "total": rows[0]["total"] if rows else 0,
        "dates": [r["date"] for r in rows],
    }


def load_eligibility(db, first, last):
    members = dict(db.execute("SELECT id,name FROM team_members WHERE status='active'"))
    rules = defaultdict(set)
    for member, kind, weekday, day, allowed in db.execute(
        """SELECT member_id,constraint_type,day_of_week,specific_date,is_available
           FROM member_constraints WHERE constraint_type='fixed'
              OR (constraint_type='date' AND specific_date BETWEEN ? AND ?)""",
        (first, last),
    ):
        selector = weekday if kind == "fixed" else day
        rules[selector, bool(allowed)].add(member)
    return members, rules


def eligible_on(members, rules, day):
    weekday = (day.weekday() + 1) % 7
    specific = day.isoformat()
    excluded = rules[weekday, False] | rules[specific, False]
    available = members.keys() - excluded
    preferred = available & (rules[weekday, True] | rules[specific, True])
    return available, preferred


def candidates(db, day):
    return eligible_on(*load_eligibility(db, day, day), parse_date(day))


def schedule(db, first, last):
    start, end = parse_date(first), parse_date(last)
    members, rules = load_eligibility(db, first, last)
    # Counts include earlier and later assignments in each affected calendar month.
    existing = dict(
        db.execute(
            "SELECT date,member_id FROM duty_assignments WHERE date BETWEEN ? AND ?",
            (
                start.replace(day=1).isoformat(),
                end.replace(day=monthrange(end.year, end.month)[1]).isoformat(),
            ),
        )
    )
    counts = Counter((day[:7], member) for day, member in existing.items())
    result, inserts = [], []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        key = day.isoformat()
        if key in existing:
            continue
        available, preferred = eligible_on(members, rules, day)
        month = key[:7]
        member = min(
            preferred or available, key=lambda m: (counts[month, m], m), default=None
        )
        if member is not None:
            counts[month, member] += 1
            inserts.append((member, key))
        result.append(
            {"date": key, "member_id": member, "member_name": members.get(member)}
        )
    db.executemany("INSERT INTO duty_assignments(member_id,date) VALUES (?,?)", inserts)
    return result


def calendar_bytes(rows, tz_name, calendar_id, shift_start, shift_end):
    calendar = Calendar()
    calendar.add("prodid", "-//OmegaApp//Duty Roster//HE")
    calendar.add("version", "2.0")
    zone = ZoneInfo(tz_name)
    start, end = time.fromisoformat(shift_start), time.fromisoformat(shift_end)
    calendar_namespace = uuid5(NAMESPACE_URL, "omega-duty-roster:" + calendar_id)
    for row in rows:
        day = parse_date(row["date"])
        end_day = day + timedelta(days=end <= start)
        event = Event()
        event.add(
            "uid", str(uuid5(calendar_namespace, day.isoformat())) + "@omegaapp.local"
        )
        event.add("dtstamp", datetime.now(UTC))
        event.add("dtstart", datetime.combine(day, start, zone).astimezone(UTC))
        event.add("dtend", datetime.combine(end_day, end, zone).astimezone(UTC))
        event.add("summary", "תורן - " + row["member_name"])
        event.add("description", row["notes"] or "")
        calendar.add_component(event)
    return calendar.to_ical()
