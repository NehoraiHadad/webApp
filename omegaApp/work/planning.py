"""Prepare named or ad hoc steps and bind them to the reviewed parent."""

import json

from flask import abort, current_app
from werkzeug.exceptions import Conflict

from .store import active, encode

MAX_STEPS = 50
DECOMMISSION = (
    "אימות המספר הסידורי, הבעלות ומיקום השרת בארון",
    "אישור חלון השינוי ובדיקת תלות בשירותים ובשרתי גיבוי",
    "אימות גיבוי, פינוי עומסי עבודה ואישור בעל השירות",
    "תיעוד החיבורים, הפאנלים ויציאות הרשת לפני הניתוק",
    "אישור כיבוי, ניתוק ופירוק פיזי בידי הצוות המורשה",
    "עדכון מצאי, פינוי המיקום והיציאות ותיעוד הטיפול במדיה",
    "בדיקת שירותים לאחר השינוי ואישור סופי ב־Jira וב־DCIM",
)


def valid_title(value):
    return (
        isinstance(value, str)
        and 1 <= len(value.strip()) <= 255
        and value.isprintable()
    )


def validate_templates(templates):
    if not isinstance(templates, dict) or any(
        not valid_title(name)
        or name != name.strip()
        or len(name) > 80
        or not isinstance(steps, list)
        or not 1 <= len(steps) <= MAX_STEPS
        or not all(valid_title(step) for step in steps)
        for name, steps in templates.items()
    ):
        raise ValueError("WORK_TEMPLATES must map names to lists of 1–50 task titles")


def plannable(item):
    return bool(
        item["parent_id"] is None
        and item["state"] == "synced"
        and item["status"] != "done"
        and item["jira_id"]
        and item["dcim_id"]
        and item["baseline"]
    )


def can_decommission(db, item):
    return bool(
        item["serial"]
        and active(db, item["serial"])
        and not db.execute(
            "SELECT 1 FROM work_items WHERE parent_id=?", (item["id"],)
        ).fetchone()
    )


def external_children(db, parent_id):
    return [
        r[0]
        for r in db.execute(
            "SELECT id FROM work_items WHERE parent_id=? AND plan_origin IS NULL ORDER BY id",
            (parent_id,),
        )
    ]


def build_plan(db, parent, form):
    if not plannable(parent):
        raise Conflict("אפשר להוסיף שלבים למשימת אב פתוחה ומסונכרנת")
    template = form.get("template", "custom")
    special = template == "decommission"
    if special and not can_decommission(db, parent):
        raise Conflict("תבנית פירוק זמינה לשרת פעיל בהזמנה ללא שלבים קיימים")
    titles = form.getlist("step")
    if template != "custom":
        presets = current_app.config["WORK_TEMPLATES"]
        if special:
            default_steps = DECOMMISSION
        elif template.startswith("shared:") and template[7:] in (
            shared := shared_templates(db)
        ):
            default_steps = shared[template[7:]]["titles"]
            if not titles or not form.getlist("check"):
                abort(400, "יש לאשר את השלבים והבדיקות בתבנית")
        elif template.startswith("site:") and template[5:] in presets:
            default_steps = presets[template[5:]]
        else:
            abort(400, "תבנית המשימות אינה זמינה")
        titles = titles or list(default_steps)
    owners = form.getlist("assignee") or [parent["assignee"]] * len(titles)
    if not 1 <= len(titles) <= MAX_STEPS or len(titles) != len(owners):
        abort(400, f"יש לבחור בין שלב אחד ל־{MAX_STEPS} שלבים ולבדוק את האחראים")
    existing = db.execute(
        "SELECT title,assignee FROM work_items WHERE parent_id=? AND status!='done'",
        (parent["id"],),
    )
    seen = {(r["title"].strip().casefold(), r["assignee"]) for r in existing}
    steps = []
    for title, owner in zip(titles, owners, strict=True):
        title = title.strip()
        if not valid_title(title) or (
            owner and owner not in current_app.config["WORK_ASSIGNEES"]
        ):
            abort(400, "נדרשים שם שלב באורך עד 255 תווים ואחראי ממופה או ללא הקצאה")
        key = (title.casefold(), owner)
        if key in seen:
            raise Conflict("שלב פתוח באותו שם ולאותו אחראי כבר מופיע ברשימה")
        seen.add(key)
        steps.append((title, owner))
    origin = encode(
        {
            "parent": parent["baseline"],
            "external": external_children(db, parent["id"]),
            "requires_asset": special,
        }
    )
    return steps, origin


def approved(db, row, parent):
    if not parent or parent["state"] != "synced" or parent["status"] == "done":
        return False
    origin = json.loads(row["plan_origin"])
    if "parent" not in origin:
        # Existing v6 plans stored a bare baseline and were always server retirements.
        origin = {"parent": row["plan_origin"], "external": [], "requires_asset": True}
    return (
        parent["baseline"] == origin["parent"]
        and (not origin["requires_asset"] or active(db, row["serial"]))
        and external_children(db, parent["id"]) == origin["external"]
    )


def shared_templates(db):
    return {
        row["name"]: json.loads(row["steps"])
        for row in db.execute("SELECT name,steps FROM work_templates ORDER BY name")
    }


def requirements(db, form, steps, actor):
    kinds = form.getlist("check") or [""] * len(steps)
    if len(kinds) != len(steps):
        abort(400, "מספר הבדיקות אינו תואם לשלבים")
    sequential = form.get("sequence") == "yes"
    if sequential and any(not kind for kind in kinds[1:]):
        abort(400, "לתלות בין שלבים יש לבחור אימות לכל שלב מהשני ואילך")
    name = form.get("save_as", "").strip()
    if name:
        if not valid_title(name) or len(name) > 80:
            abort(400, "שם התבנית אינו תקין")
        if (
            name in current_app.config["WORK_TEMPLATES"]
            or db.execute(
                "SELECT 1 FROM work_templates WHERE name=?", (name,)
            ).fetchone()
        ):
            raise Conflict("שם התבנית כבר בשימוש")
        data = {
            "titles": [title for title, _ in steps],
            "checks": kinds,
            "sequence": sequential,
        }
        db.execute(
            "INSERT INTO work_templates(name,steps,actor) VALUES(?,?,?)",
            (name, encode(data), actor),
        )
    return kinds, sequential
