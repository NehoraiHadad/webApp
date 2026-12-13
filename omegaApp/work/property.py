"""Bounded IT Advisor asset annotations for sites without a work-order API."""

import json
import re
from dataclasses import dataclass
from hashlib import sha256

import requests

from ..asset_registry import valid_serial
from ..auth import transport
from ..modules.ita_write import _patch_media_type
from ..security import require_integration_write
from .model import Task, WorkError

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
TOKEN = re.compile(r"ow-[0-9a-f]{32}")
FIELDS = {"id", "title", "status", "assignee", "parent", "token"}
MAX_BYTES = 65536


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise WorkError("שדה משימה כפול ב־IT Advisor")
    return result


def _parse(raw, asset, serial):
    """Reject the whole document on invalid data. Never silently drop a field."""
    try:
        if not isinstance(raw, str) or len(raw.encode()) > MAX_BYTES:
            raise WorkError("יש להגדיר מאפיין משימות תקין בגודל המותר")
        rows = json.loads(raw, object_pairs_hook=_unique_keys)
    except (json.JSONDecodeError, RecursionError, UnicodeError) as exc:
        raise WorkError("מבנה JSON לא תקין במאפיין המשימות") from exc
    if not isinstance(rows, list) or len(rows) > 100:
        raise WorkError("רשימת המשימות ב־IT Advisor אינה תקינה")
    tasks = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.keys() - FIELDS
            or any(
                not isinstance(v, str) or not v.isprintable() or v != v.strip()
                for v in row.values()
            )
            or not ID.fullmatch(row.get("id", ""))
            or not 1 <= len(row.get("title", "")) <= 255
            or row.get("status") not in {"open", "in_progress", "done"}
            or len(row.get("assignee", "")) > 255
            or (row.get("token") and not TOKEN.fullmatch(row["token"]))
        ):
            raise WorkError("פרטי משימה לא תקינים ב־IT Advisor")
        ref = asset + ":" + row["id"]
        if ref in tasks:
            raise WorkError("מזהה משימה כפול ב־IT Advisor")
        tasks[ref] = Task(
            ref=ref,
            key=row["id"],
            title=row["title"],
            status=row["status"],
            serial=serial,
            assignee=row.get("assignee", ""),
            parent=asset + ":" + row["parent"] if row.get("parent") else "",
            token=row.get("token", ""),
            revision=sha256(json.dumps(row, sort_keys=True).encode()).hexdigest(),
        )
    for task in tasks.values():
        if task.parent and (task.parent not in tasks or tasks[task.parent].parent):
            raise WorkError("נדרשת משימת אב באותו שרת ב־IT Advisor")
    return rows, tasks


@dataclass
class _Document:
    asset: str
    serial: str
    etag: str
    rows: list
    tasks: dict


class PropertyOrders:
    def __init__(self, config):
        options = config.get("WORK_DCIM")
        if not isinstance(options, dict):
            raise WorkError("הגדרת מאפיין משימות לא תקינה")
        self.name = options.get("property")
        assets = options.get("assets")
        self.writable = options.get("writable") is True
        reserved = [
            config.get("DCIM_FIRMWARE_PROPERTY"),
            *config.get("DCIM_DELL_FIRMWARE_PROPERTIES", {}).values(),
        ]
        if (
            options.keys() - {"property", "assets", "writable"}
            or not isinstance(self.name, str)
            or not 1 <= len(self.name) <= 128
            or not self.name.isprintable()
            or self.name.strip() != self.name
            or self.name.casefold()
            in {name.strip().casefold() for name in reserved if name}
            or not isinstance(assets, list)
            or not 1 <= len(assets) <= 25
            or not all(isinstance(a, str) and ID.fullmatch(a) for a in assets)
            or len({a.casefold() for a in assets}) != len(assets)
        ):
            raise WorkError("יש להגדיר מאפיין ייעודי ומזהי שרתים ייחודיים")
        self.assets = tuple(assets)

    def close(self):
        # Transport sessions belong to the Flask application.
        pass

    def _fetch(self, asset):
        try:
            response = transport().asset(asset)
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise WorkError("קריאת מאפיין המשימות נכשלה") from exc
        if (
            not isinstance(data, dict)
            or data.get("id") != asset
            or data.get("type") != "server"
            or not isinstance(data.get("customProperties"), dict)
        ):
            raise WorkError("השרת או המאפיינים אינם זמינים ב־IT Advisor")
        values = [
            data[k] for k in ("serial", "serialNumber", "serial_number") if k in data
        ]
        if (
            not values
            or not all(valid_serial(v) for v in values)
            or len({v.strip().casefold() for v in values}) != 1
        ):
            raise WorkError("מספר סידורי לא מאומת ב־IT Advisor")
        serial = values[0].strip()
        value = data["customProperties"].get(self.name)
        if isinstance(value, dict):
            value = value.get("value")
        rows, tasks = _parse(value, asset, serial)
        return _Document(asset, serial, response.headers.get("ETag", ""), rows, tasks)

    def _documents(self):
        documents = {}
        tokens = set()
        for asset in self.assets:
            doc = self._fetch(asset)
            serial = doc.serial.casefold()
            if serial in documents:
                raise WorkError("מספר סידורי כפול ברשימת השרתים")
            for task in doc.tasks.values():
                if task.token:
                    if task.token in tokens:
                        raise WorkError("מזהה סנכרון כפול ב־IT Advisor")
                    tokens.add(task.token)
            documents[serial] = doc
        return documents

    def scan(self):
        return [t for doc in self._documents().values() for t in doc.tasks.values()]

    def read(self, ref):
        asset, _, _ = ref.partition(":")
        if asset not in self.assets:
            raise WorkError("מזהה שרת מחוץ לרשימה המאושרת")
        task = self._fetch(asset).tasks.get(ref)
        if not task:
            raise WorkError("משימה לא זמינה ב־IT Advisor")
        return task

    def before_write(self):
        """The engine binds a durable intent callback before each operation."""

    def _write(self, doc, ref):
        if not re.fullmatch(r'"[!#-~]+"', doc.etag):
            raise WorkError("נדרש ETag חזק מ־IT Advisor")
        raw = json.dumps(doc.rows, ensure_ascii=False, separators=(",", ":"))
        _, expected = _parse(raw, doc.asset, doc.serial)
        pointer = "/customProperty/" + self.name.replace("~", "~0").replace("/", "~1")
        self.before_write()
        try:
            transport().asset(
                doc.asset,
                "PATCH",
                headers={"Content-Type": _patch_media_type(), "If-Match": doc.etag},
                json=[{"op": "add", "path": pointer, "value": raw}],
            )
        except (requests.RequestException, ValueError) as exc:
            if (
                isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code in (409, 412)
            ):
                raise WorkError("רשימת המשימות השתנתה במהלך הסנכרון") from exc
            raise WorkError("לא ניתן לאמת כתיבה למאפיין המשימות") from exc
        observed = self._fetch(doc.asset)
        if observed.serial != doc.serial or observed.tasks != expected:
            raise WorkError("לא ניתן לאמת את רשימת המשימות לאחר כתיבה")
        return observed.tasks[ref]

    def _target(self, task):
        if not self.writable:
            raise WorkError("מאפיין המשימות מוגדר לקריאה בלבד")
        require_integration_write("dcim")
        if not valid_serial(task.serial):
            raise WorkError("מספר סידורי נדרש לשיוך המשימה לשרת")
        docs = self._documents()
        doc = docs.get(task.serial.strip().casefold())
        if not doc or (task.parent and task.parent not in doc.tasks):
            raise WorkError("לא נמצאה התאמה לשרת או למשימת האב")
        return doc, docs

    def create(self, task):
        if not TOKEN.fullmatch(task.token):
            raise WorkError("נדרש מזהה סנכרון תקין")
        doc, docs = self._target(task)
        for other in docs.values():
            for item in other.tasks.values():
                if item.token == task.token:
                    if other is not doc or item.parent != task.parent:
                        raise WorkError("מזהה הסנכרון משויך למשימה אחרת")
                    return item
        key = task.key or task.token
        ref = doc.asset + ":" + key
        if ref in doc.tasks:
            raise WorkError("מזהה המשימה כבר בשימוש")
        doc.rows.append(
            {
                "id": key,
                "title": task.title,
                "status": task.status,
                "assignee": task.assignee,
                "parent": task.parent.partition(":")[2],
                "token": task.token,
            }
        )
        return self._write(doc, ref)

    def update(self, before, desired):
        doc, _ = self._target(desired)
        if (
            doc.tasks.get(before.ref) != before
            or desired.ref != before.ref
            or desired.parent != before.parent
            or desired.token != before.token
        ):
            raise WorkError("מאפיין המשימות השתנה מאז הקריאה האחרונה")
        for row in doc.rows:
            if row["id"] == before.key:
                row.update(
                    title=desired.title,
                    status=desired.status,
                    assignee=desired.assignee,
                )
        return self._write(doc, before.ref)
