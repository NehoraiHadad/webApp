"""Server history and operator-maintained lifecycle revisions."""

from datetime import UTC, date, datetime

from flask import Blueprint, abort, g, jsonify, render_template, request
from werkzeug.exceptions import BadRequest, Conflict

from ..asset_registry import lookup, refresh_inventory
from ..db import get_db
from ..security import allowed

asset_detail = Blueprint("asset_detail", __name__)
STATES = {
    "onboarding": "בקליטה",
    "active": "בשירות",
    "maintenance": "בתחזוקה",
    "retired": "יצא משירות",
}
LABELS = {
    "serial": "מספר סידורי",
    "mgmt_ip": "כתובת ניהול",
    "hostname": "שם השרת",
    "location": "מיקום",
    "vendor": "יצרן",
    "model": "דגם",
    "dcim_id": "מזהה DCIM",
    "ucs_dn": "מזהה UCS",
    "dell_tag": "Service Tag",
    "status": "מצב במלאי",
    "state": "מחזור חיים",
    "warranty_end": "תום אחריות",
    "eol": "סוף חיי מוצר",
    "onboarded_on": "כניסה לשירות",
    "retired_on": "יציאה משירות",
}
SOURCES = {
    "inventory": "מלאי שרתים",
    "dcim": "DCIM",
    "dell": "Dell iDRAC",
    "ucs": "Cisco UCS",
}
DATES = ("warranty_end", "eol", "onboarded_on", "retired_on")


def migrate(db, schema):
    db.execute("""CREATE TABLE IF NOT EXISTS asset_lifecycle (
        asset_id TEXT NOT NULL REFERENCES assets(asset_id),
        revision INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('onboarding','active','maintenance','retired')),
        warranty_end TEXT, eol TEXT, onboarded_on TEXT, retired_on TEXT,
        note TEXT NOT NULL, actor TEXT NOT NULL,
        recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(asset_id, revision)
    )""")


def lifecycle(db, asset_id):
    row = db.execute(
        """SELECT * FROM asset_lifecycle WHERE asset_id=? ORDER BY revision DESC LIMIT 1""",
        (asset_id,),
    ).fetchone()
    return dict(row) if row else {"revision": 0, "state": None, **dict.fromkeys(DATES)}


def checked_date(value):
    if value is None or value == "":
        return None
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise BadRequest("תאריך לא תקין") from None
    if parsed.isoformat() != value:
        raise BadRequest("יש להזין תאריך מלא")
    return value


def validate_revision(data, previous):
    if not isinstance(data, dict) or set(data) != {"revision", "state", "note", *DATES}:
        raise BadRequest("נדרשים כל שדות מחזור החיים")
    if type(data["revision"]) is not int or data["revision"] != previous["revision"]:
        raise Conflict("הרשומה השתנתה. יש לרענן ולבדוק את הנתונים לפני שמירה.")
    state, note = data["state"], data["note"]
    if not isinstance(state, str) or state not in STATES:
        raise BadRequest("מצב לא תקין")
    if not isinstance(note, str) or len(note) > 500:
        raise BadRequest("ניתן להזין הערה באורך של עד 500 תווים")
    dates = {key: checked_date(data[key]) for key in DATES}
    start, end = dates["onboarded_on"], dates["retired_on"]
    if bool(end) != (state == "retired"):
        raise BadRequest("תאריך יציאה משירות נדרש רק לשרת שיצא משירות")
    if start and end and start > end:
        raise BadRequest("תאריך יציאה משירות קודם לתאריך הקליטה")
    today = datetime.now(UTC).date().isoformat()
    if (start and start > today) or (end and end > today):
        raise BadRequest("מועד כניסה או יציאה משירות אינו יכול להיות עתידי")
    if (
        state != previous["state"]
        and "retired" in (state, previous["state"])
        and not note.strip()
    ):
        raise BadRequest("יש לציין סיבה להוצאה משירות או להחזרה לשירות")
    return {"state": state, "note": note.strip(), **dates}


@asset_detail.post("/api/assets/<path:key>/lifecycle")
def update_lifecycle(key):
    data = request.get_json(silent=True)
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        asset = lookup(db, key)
        if not asset:
            abort(404)
        if asset["status"] == "conflict":
            raise Conflict("יש לפתור את הסתירה בזיהוי השרת לפני עריכה.")
        asset_id = asset["asset_id"]
        previous = lifecycle(db, asset_id)
        values = validate_revision(data, previous)
        if (
            values["state"] == "retired"
            and db.execute(
                """SELECT 1 FROM automations WHERE trim(serial_number)=? COLLATE NOCASE
               AND status IN ('queued','running','stopping','recovery_required') LIMIT 1""",
                (asset["serial"],),
            ).fetchone()
        ):
            raise Conflict("יש לסיים את הטיפול בשדרוג הפעיל לפני הוצאה משירות.")
        db.execute(
            """INSERT INTO asset_lifecycle
               (asset_id, revision, state, warranty_end, eol, onboarded_on, retired_on, note, actor)
               VALUES (:id,:rev,:state,:warranty_end,:eol,:onboarded_on,:retired_on,:note,:actor)""",
            dict(values, id=asset_id, rev=previous["revision"] + 1, actor=g.username),
        )
        result = lifecycle(db, asset_id)
    return jsonify(result)


def timeline(db, asset):
    events = []
    previous = {}
    for revision in db.execute(
        "SELECT * FROM asset_lifecycle WHERE asset_id=? ORDER BY revision DESC LIMIT 31",
        (asset["asset_id"],),
    ).fetchall()[::-1]:
        changes = {
            key: {"old": previous.get(key), "new": revision[key]}
            for key in ("state", *DATES)
            if previous.get(key) != revision[key]
        }
        if previous or revision["revision"] == 1:
            events.append(
                {
                    "time": revision["recorded_at"],
                    "title": "מחזור חיים · " + revision["actor"],
                    "detail": revision["note"],
                    "changes": changes,
                }
            )
        previous = dict(revision)
    for item in asset["history"][:30]:
        events.append(
            {
                "time": item["observed_at"],
                "title": SOURCES.get(item["source"], item["source"]),
                "changes": {k: v for k, v in item["changes"].items() if k in LABELS},
            }
        )
    for issue in db.execute(
        """SELECT id, jira_task_id, description, status, CAST(created_at AS TEXT) AS created,
                  CAST(resolved_at AS TEXT) AS resolved
           FROM issues WHERE trim(serial_number)=? COLLATE NOCASE
           ORDER BY created_at DESC, id DESC LIMIT 30""",
        (asset["serial"],),
    ):
        reference = issue["jira_task_id"] or "#" + str(issue["id"])
        events.append(
            {
                "time": issue["created"],
                "title": "פתיחת תקלה · " + reference,
                "detail": issue["description"][:200],
                "issue": issue["id"],
            }
        )
        if issue["resolved"]:
            events.append(
                {
                    "time": issue["resolved"],
                    "title": "פתרון תקלה · " + reference,
                    "issue": issue["id"],
                }
            )
    if allowed("automation.read"):
        for job in db.execute(
            """SELECT a.created_at, a.data, a.status, f.status AS sync_status
               FROM automations a LEFT JOIN firmware_sync f USING(instance_id)
               WHERE a.user_id=? AND trim(a.serial_number)=? COLLATE NOCASE
               ORDER BY a.created_at DESC LIMIT 30""",
            (g.username, asset["serial"]),
        ):
            text = f"{job['data']} · {job['status']}"
            if job["sync_status"]:
                text += " · DCIM " + job["sync_status"]
            events.append(
                {"time": job["created_at"], "title": "תכנית שדרוג", "detail": text}
            )
    return sorted(
        events, key=lambda event: event["time"].replace("T", " "), reverse=True
    )[:30]


def deadline(value):
    if not value:
        return "", ""
    remaining = (date.fromisoformat(value) - datetime.now(UTC).date()).days
    if remaining < 0:
        return "expired", "התאריך חלף"
    if remaining == 0:
        return "soon", "היום"
    return "soon" if remaining <= 90 else "", f"בעוד {remaining} ימים"


@asset_detail.get("/assets/<path:key>")
def detail(key):
    refresh_inventory()
    db = get_db()
    asset = lookup(db, key)
    if not asset:
        return render_template("assets/detail.html", asset=None, key=key), 404
    identity = " ".join(
        str(asset.get(field) or "") for field in ("model", "vendor")
    ).lower()
    dell = asset.get("dell_tag") or "dell" in identity or "poweredge" in identity
    cisco = asset.get("ucs_dn") or "cisco" in identity or "ucs" in identity
    provider = None
    if bool(dell) != bool(cisco):
        provider = "dell" if dell else "ucs"
    return render_template(
        "assets/detail.html",
        asset=asset,
        provider=provider,
        lifecycle=lifecycle(db, asset["asset_id"]),
        events=timeline(db, asset),
        states=STATES,
        fields=DATES,
        labels=LABELS,
        deadline=deadline,
    )
