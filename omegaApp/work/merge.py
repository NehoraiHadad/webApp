"""Normalize only the fields owned by the bridge. Never infer users from names."""

import json
from dataclasses import asdict, replace

from .model import Task, WorkError
from .store import encode

SIDES = ("jira", "dcim")
FIELDS = ("title", "assignee", "status", "serial")


class Diverged(WorkError):
    """Both sides changed the same field."""


def snapshot(task):
    return encode(asdict(task)) if task else None


def field_values(row):
    return {key: row[key] for key in FIELDS}


class Directory:
    def __init__(self, users):
        if (
            not isinstance(users, dict)
            or any(
                not isinstance(v, str) or not v.strip()
                for pair in users.items()
                for v in pair
            )
            or len(set(users.values())) != len(users)
        ):
            raise WorkError("מיפוי האחראים חייב להיות חד־ערכי")
        self.users = users
        self.reverse = {v: k for k, v in users.items()}

    def normalize(self, side, task):
        fields = field_values(asdict(task))
        fields["serial"] = task.serial.strip().upper()
        if task.assignee:
            if side == "dcim":
                fields["assignee"] = self.reverse.get(task.assignee)
            if fields["assignee"] not in self.users:
                raise WorkError("חסר מיפוי משתמש בין Jira ל־DCIM")
        return fields

    def desired(self, side, task, fields, row, parent, key):
        who = fields["assignee"]
        if who and who not in self.users:
            raise WorkError("חסר מיפוי משתמש בין Jira ל־DCIM")
        if who and side == "dcim":
            who = self.users[who]
        if not task:
            task = Task(
                "",
                key,
                "",
                "",
                "",
                "",
                parent[side + "_id"] if parent else "",
                row["token"],
                "",
            )
        serial = (
            task.serial
            if task.serial.casefold() == fields["serial"].casefold()
            else fields["serial"]
        )
        return replace(task, **{**fields, "assignee": who, "serial": serial})


def merge(row, both, directory):
    values = {s: directory.normalize(s, t) for s, t in both.items() if t}
    if not values:
        return field_values(row)
    if len(values) == 1:
        return next(iter(values.values()))
    base = json.loads(row["baseline"] or "{}")
    chosen = row["resolution"]
    if chosen and any(row[s + "_snapshot"] != snapshot(both[s]) for s in SIDES):
        raise Diverged("הנתונים השתנו לאחר הבחירה. יש לבדוק שוב את שתי הגרסאות")
    result = {}
    for key in FIELDS:
        left, right = values["jira"][key], values["dcim"][key]
        if left == right or right == base.get(key):
            result[key] = left
        elif left == base.get(key):
            result[key] = right
        elif chosen:
            result[key] = values[chosen][key]
        else:
            raise Diverged("אותו שדה שונה בשתי המערכות. נדרשת בחירת גרסה")
    return result


def conflicts(row):
    if row["state"] != "conflict":
        return []
    from flask import current_app

    directory = Directory(current_app.config["WORK_ASSIGNEES"])
    base = json.loads(row["baseline"] or "{}")
    try:
        left, right = [
            directory.normalize(s, Task(**json.loads(row[s + "_snapshot"])))
            for s in SIDES
        ]
    except (TypeError, WorkError):
        return list(FIELDS)
    return [
        k
        for k in FIELDS
        if left[k] != right[k] and base.get(k) not in (left[k], right[k])
    ]
