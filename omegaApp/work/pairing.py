"""Bring existing copies under management without matching by a mutable title."""

from .model import WorkError
from .store import change, event, insert


def ambiguous(db, row):
    """A similar record is a reason to pause, never proof of identity."""
    if bool(row["jira_id"]) == bool(row["dcim_id"]):
        return False
    return db.execute(
        """SELECT 1 FROM work_items WHERE parent_id IS ? AND id<>?
           AND (jira_id IS NULL)<>? AND (dcim_id IS NULL)<>?
           AND trim(title)=trim(?) COLLATE NOCASE AND serial=? COLLATE NOCASE""",
        (
            row["parent_id"],
            row["id"],
            row["jira_id"] is None,
            row["dcim_id"] is None,
            row["title"],
            row["serial"],
        ),
    ).fetchone()


def pair(db, jira, dcim, actor):
    """Pair by two independently checked native IDs, retaining local history."""
    if jira.token or dcim.token or jira.serial.casefold() != dcim.serial.casefold():
        raise WorkError("קישור קודם או מספר סידורי שונה")
    parent_id = None
    if jira.parent or dcim.parent:
        parent = db.execute(
            "SELECT id FROM work_items WHERE jira_id=? AND dcim_id=? AND parent_id IS NULL",
            (jira.parent, dcim.parent),
        ).fetchone()
        if not parent:
            raise WorkError("תחילה יש לקשר את שתי משימות האב")
        parent_id = parent[0]
    existing = db.execute(
        """SELECT * FROM work_items WHERE jira_id=? OR dcim_id=? ORDER BY id""",
        (jira.ref, dcim.ref),
    ).fetchall()
    if any(
        (r["jira_id"] and r["dcim_id"])
        or r["intent"]
        or r["plan_origin"]
        or parent_id != r["parent_id"]
        or r["baseline"]
        for r in existing
    ):
        raise WorkError("קישור קיים או פעולה תלויה ועומדת")
    if existing:
        key = existing[0]["id"]
        if len(existing) == 2:
            # Both rows are unpublished local placeholders. Preserve all events
            # and children before retiring the redundant placeholder.
            old = existing[1]["id"]
            db.execute("UPDATE work_events SET item_id=? WHERE item_id=?", (key, old))
            db.execute(
                "UPDATE work_items SET parent_id=? WHERE parent_id=?", (key, old)
            )
            db.execute("DELETE FROM work_items WHERE id=?", (old,))
    else:
        key = insert(db, title=jira.title, serial=jira.serial, parent_id=parent_id)
    change(
        db,
        key,
        actor=actor,
        jira_id=jira.ref,
        dcim_id=dcim.ref,
        jira_key=jira.key,
        dcim_key=dcim.key,
        state="pending",
        message="ממתין להשוואת הגרסאות",
    )
    event(db, key, f"קישור ידני של {jira.key} אל {dcim.key}", actor)
    return key
