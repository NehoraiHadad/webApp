"""Reconcile scoped snapshots. Never retry an unconfirmed create by guessing."""

import json
import time
from contextlib import ExitStack, contextmanager
from dataclasses import asdict

from filelock import FileLock, Timeout
from flask import current_app

from ..db import get_db
from ..modules.firmware import fingerprint
from ..security import integration_write_allowed
from .dcim import DcimOrders
from .jira import JiraOrders
from .merge import SIDES, Directory, Diverged, field_values, merge, snapshot
from .model import Task, WorkError
from .pairing import ambiguous
from .property import PropertyOrders
from .store import active, change, encode, event, get, insert


def lock():
    return FileLock(current_app.config["DATABASE"] + ".orders.lock", timeout=0)


def scope(config):
    # Never replay source IDs or pending requests against another tenant.
    jira = config["WORK_JIRA"]
    dcim = config["WORK_DCIM"]
    return fingerprint(
        [
            config.get("JIRA_SERVER"),
            config.get("JIRA_DEPLOYMENT"),
            [jira.get(k) for k in ("project", "type", "subtask_type", "serial_field")],
            config.get("DCIM_BASE_URL"),
            [
                dcim.get(k)
                for k in ("orders", "tasks", "scope", "property", "fields", "states")
            ],
        ]
    )


def collect(db, adapters):
    """Require two complete scans before importing anything or making a write."""
    index = {}
    for side, adapter in adapters.items():
        found = {}
        markers = set()
        for task in adapter.scan():
            if not task.ref or task.ref in found or task.token in markers:
                raise WorkError("מזהה משימה או סימן קישור כפול")
            found[task.ref] = task
            if task.token:
                markers.add(task.token)
        index[side] = found
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE work_control SET site=? WHERE id=1", (scope(current_app.config),)
        )
        for side, tasks in index.items():
            for task in sorted(tasks.values(), key=lambda t: bool(t.parent)):
                if task.parent and (
                    task.parent not in tasks or tasks[task.parent].parent
                ):
                    # Never demote an orphan subtask to a root record.
                    raise WorkError("משימת אב אינה זמינה בתחום הסנכרון")
                row = db.execute(
                    f"SELECT * FROM work_items WHERE {side}_id=?", (task.ref,)
                ).fetchone()
                token_row = (
                    db.execute(
                        "SELECT * FROM work_items WHERE token=?", (task.token,)
                    ).fetchone()
                    if task.token
                    else None
                )
                if row:
                    if task.token and (not token_row or row["id"] != token_row["id"]):
                        raise WorkError("השתנה סימן הקישור של משימה")
                    continue
                parent = None
                if task.parent:
                    parent = db.execute(
                        f"SELECT id,parent_id FROM work_items WHERE {side}_id=?",
                        (task.parent,),
                    ).fetchone()
                    if parent and parent["parent_id"]:
                        raise WorkError("התקבלו יותר משתי רמות משימות")
                if token_row:
                    intent = json.loads(token_row["intent"] or "{}")
                    if (
                        token_row[side + "_id"]
                        or intent.get("side") != side
                        or intent.get("operation") != "create"
                        or (parent and parent["id"]) != token_row["parent_id"]
                    ):
                        raise WorkError("לא ניתן לקשר משימה למזהה שכבר נמצא בשימוש")
                    change(
                        db,
                        token_row["id"],
                        audit="אותרה תוצאה של יצירה קודמת",
                        **{side + "_id": task.ref, side + "_key": task.key},
                    )
                else:
                    item = insert(
                        db,
                        title=task.title,
                        token=task.token or None,
                        parent_id=parent["id"] if parent else None,
                        serial=task.serial,
                        status=task.status,
                        **{side + "_id": task.ref, side + "_key": task.key},
                    )
                    event(db, item, "התקבלה משימה מ־" + side.upper())
    return index


def write(db, adapter, row, side, before, desired):
    """Log the intent before the network boundary, even for an interrupted POST."""
    intent = encode(
        {
            "side": side,
            "operation": "update" if before else "create",
            "desired": asdict(desired),
        }
    )

    def dispatching():
        with db:
            change(
                db,
                row["id"],
                state="uncertain",
                intent=intent,
                message="ממתינים לאימות כתיבה ל־" + side.upper(),
            )

    original = adapter.before_write
    adapter.before_write = dispatching
    try:
        result = adapter.update(before, desired) if before else adapter.create(desired)
    finally:
        adapter.before_write = original
    if (
        not result.ref
        or (before and result.ref != before.ref)
        or result.token != desired.token
        or result.parent != desired.parent
    ):
        raise WorkError("זהות המשימה המוחזרת לא אומתה")
    with db:
        change(
            db,
            row["id"],
            intent=None,
            state="pending",
            audit="התקבל אישור כתיבה מ־" + side.upper(),
            **{side + "_id": result.ref, side + "_key": result.key},
        )
    return result


def recover(db, row, both):
    intent = json.loads(row["intent"])
    desired = Task(**intent["desired"])
    observed = both[intent["side"]]
    if (
        not observed
        or observed.token != desired.token
        or observed.parent != desired.parent
        or field_values(asdict(observed)) != field_values(asdict(desired))
    ):
        raise WorkError("תוצאת הכתיבה לא אומתה. נדרש בירור לפני ניסיון נוסף")
    with db:
        change(
            db,
            row["id"],
            intent=None,
            state="pending",
            audit="הכתיבה הקודמת אומתה בקריאה חוזרת",
        )


def safe_parent(db, row, both):
    parent = get(db, row["parent_id"]) if row["parent_id"] else None
    for side, t in both.items():
        if t and t.parent != (parent[side + "_id"] if parent else ""):
            raise WorkError("משימת האב חסרה או שהקישור אליה השתנה")
        old = json.loads(row[side + "_snapshot"] or "{}")
        if t and old.get("token") and old["token"] != t.token:
            raise WorkError("סימן הקישור למשימה הוסר")
    if parent and (
        not all(parent[s + "_id"] for s in SIDES)
        or parent["state"] in {"missing", "uncertain", "conflict"}
    ):
        raise WorkError("ממתינים לאימות משימת האב")
    return parent


def unfinished(db, row, index):
    for child in db.execute("SELECT * FROM work_items WHERE parent_id=?", (row["id"],)):
        if child["state"] != "synced" or child["status"] != "done":
            return True
        for side in SIDES:
            task = index[side].get(child[side + "_id"])
            if not task or task.parent != row[side + "_id"] or task.status != "done":
                return True
    return False


def reconcile(db, adapters, directory, row, both, index):
    if row["intent"]:
        recover(db, row, both)
    if any(row[s + "_id"] and not both[s] for s in SIDES):
        return "missing", "המשימה חסרה בסריקה. לא בוצעה מחיקה או יצירה חוזרת", {}
    if ambiguous(db, row):
        raise WorkError("נמצאו משימות דומות ללא קישור. יש לאמת את המזהים ולקשר ידנית")
    parent = safe_parent(db, row, both)
    if (
        not row["baseline"]
        and not row["intent"]
        and not row["plan_origin"]
        and any(t and t.token for t in both.values())
        and not all(both.values())
    ):
        raise WorkError("נמצא קישור קודם ללא זיהוי שני הצדדים. נדרש בירור")
    fields = merge(row, both, directory)
    if parent and parent["serial"] and not fields["serial"] and not row["baseline"]:
        fields["serial"] = parent["serial"]
    if row["serial"] and fields["serial"].casefold() != row["serial"].casefold():
        raise WorkError("שיוך השרת השתנה. יש לבדוק את המספר הסידורי")
    if (
        parent
        and parent["serial"]
        and fields["serial"]
        and parent["serial"].casefold() != fields["serial"].casefold()
    ):
        raise WorkError("המספר הסידורי שונה מזה של משימת האב")
    if (
        row["plan_origin"]
        and not all(both.values())
        and (
            not parent
            or parent["state"] != "synced"
            or parent["status"] == "done"
            or parent["baseline"] != row["plan_origin"]
            or not active(db, fields["serial"])
            or db.execute(
                "SELECT 1 FROM work_items WHERE parent_id=? AND plan_origin IS NULL",
                (parent["id"],),
            ).fetchone()
        )
    ):
        raise WorkError("נדרש אימות משימת האב והאחראי לפני פרסום התוכנית")
    waiting = fields["status"] == "done" and unfinished(db, row, index)
    if waiting and all(both.values()):
        raise WorkError("לא ניתן לסגור הזמנה כשיש תתי־משימות פתוחות או לא מאומתות")
    if waiting:
        # Bootstrap the missing parent as open so its children can be paired.
        # Preserve the actual source status and retry closure after the children.
        fields["status"] = "open"
    for side, adapter in adapters.items():
        before = both[side]
        if waiting and before:
            continue
        other = both["dcim" if side == "jira" else "jira"]
        desired = directory.desired(
            side, before, fields, row, parent, other.key if other else ""
        )
        if desired == before:
            continue
        if (
            side == "jira"
            and fields["serial"]
            and not current_app.config["WORK_JIRA"].get("serial_field")
            and (not before or before.serial != fields["serial"])
        ):
            raise WorkError("לא הוגדר שדה מספר סידורי ב־Jira")
        if (
            side == "dcim"
            and current_app.config["WORK_DCIM"].get("property")
            and not fields["serial"]
        ):
            raise WorkError("נדרש מספר סידורי לשיקוף בכרטיס השרת")
        if not integration_write_allowed(side) or (
            side == "dcim"
            and current_app.config["WORK_DCIM"].get("writable") is not True
        ):
            raise WorkError("הכתיבה ל־" + side.upper() + " אינה מופעלת")
        if (
            other
            and adapters["dcim" if side == "jira" else "jira"].read(other.ref) != other
        ):
            raise WorkError("משימת המקור השתנתה במהלך הסנכרון")
        if before is None:
            both[side] = write(db, adapter, row, side, None, desired)
            before = both[side]
            # Jira creates in its workflow's initial state. Move only via an
            # explicitly configured transition, after validating other fields.
            actual = directory.normalize(side, before)
            if any(actual[k] != fields[k] for k in ("assignee", "serial", "title")):
                raise WorkError("המשימה שנוצרה שונה מהתוכנית")
            desired = directory.desired(side, before, fields, row, parent, "")
        if before != desired:
            both[side] = write(db, adapter, row, side, before, desired)
        if directory.normalize(side, both[side]) != fields:
            raise WorkError("לא ניתן לאמת את פרטי המשימה")
    if waiting:
        return (
            "blocked",
            "ממתינים להשלמת כל תתי־המשימות",
            dict(**fields, baseline=encode(fields)),
        )
    return (
        "synced",
        "המשימה תואמת בשתי המערכות",
        dict(**fields, baseline=encode(fields)),
    )


def run(db, adapters, directory):
    index = collect(db, adapters)
    counters = {}
    rows = db.execute(
        "SELECT * FROM work_items ORDER BY parent_id IS NOT NULL,id"
    ).fetchall()
    for row in rows:
        both = {s: index[s].get(row[s + "_id"]) for s in SIDES}
        try:
            state, message, values = reconcile(
                db, adapters, directory, row, both, index
            )
        except Diverged as exc:
            state, message, values = "conflict", str(exc), {}
        except Exception as exc:  # noqa: BLE001 - isolate provider failures per item
            current_app.logger.warning(
                "Work sync item %s: %s", row["id"], type(exc).__name__
            )
            state = "uncertain" if get(db, row["id"])["intent"] else "blocked"
            message = (
                str(exc)
                if isinstance(exc, WorkError)
                else "תקלה בחיבור. נדרשת בדיקה של מצב המשימה"
            )
            values = {}
            # Keep an assigned task visible in a read-only installation.
            if not row["baseline"] and sum(t is not None for t in both.values()) == 1:
                side, source = next((s, t) for s, t in both.items() if t)
                try:
                    current = directory.normalize(side, source)
                    if (
                        not row["serial"]
                        or row["serial"].casefold() == current["serial"].casefold()
                    ):
                        values.update(current)
                except WorkError:
                    pass
        for side, task in both.items():
            if task:
                values[side + "_snapshot"] = snapshot(task)
                values[side + "_key"] = task.key
        with db:
            change(
                db, row["id"], state=state, message=message, resolution=None, **values
            )
        counters[state] = counters.get(state, 0) + 1
    return counters


@contextmanager
def connections():
    config = current_app.config
    directory = Directory(config["WORK_ASSIGNEES"])
    with ExitStack() as stack:
        jira = JiraOrders(config)
        stack.callback(jira.close)
        dcim_type = (
            PropertyOrders if config["WORK_DCIM"].get("property") else DcimOrders
        )
        dcim = dcim_type(config)
        stack.callback(dcim.close)
        yield {"jira": jira, "dcim": dcim}, directory


def synchronize():
    config = current_app.config
    if not config.get("WORK_SYNC_ENABLED"):
        raise WorkError("סנכרון הזמנות עבודה כבוי")
    db = get_db()
    try:
        with lock():
            with db:
                db.execute("UPDATE work_control SET requested=0 WHERE id=1")
            try:
                site = scope(config)
                if db.execute("SELECT site FROM work_control").fetchone()[0] not in (
                    None,
                    site,
                ):
                    raise WorkError("יעד הסנכרון השתנה. יש לבדוק את שיוך המשימות")
                with connections() as (adapters, directory):
                    counts = run(db, adapters, directory)
                good = counts.get("synced", 0)
                message = (
                    f"{good} משימות מסונכרנות · {sum(counts.values()) - good} לבירור"
                )
            except Exception:
                with db:
                    db.execute(
                        "UPDATE work_control SET finished_at=?,message=?",
                        (
                            int(time.time()),
                            "הסריקה לא הושלמה. יש לבדוק את החיבורים והמיפוי",
                        ),
                    )
                raise
            with db:
                db.execute(
                    "UPDATE work_control SET finished_at=?,message=?",
                    (int(time.time()), message),
                )
            return counts
    except Timeout as exc:
        raise WorkError("סנכרון משימות כבר מתבצע") from exc
