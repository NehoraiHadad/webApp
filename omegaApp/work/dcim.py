"""Scoped administrative work records on a site-verified IT Advisor REST contract."""

import json
import re
from pathlib import Path

import requests

from ..asset_registry import valid_serial
from ..auth import transport
from ..security import require_integration_write
from .model import Task, WorkError

MAX_RECORDS = 2000
MAX_PAGES = 100
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,95}")
_PATH = re.compile(
    r"(?:/[A-Za-z0-9_-]+)*/(?:work[-_]?)?(?:orders|tasks)", re.IGNORECASE
)
_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,159}")
_TOKEN = re.compile(r"ow-[a-f0-9]{32}")
_FIELDS = {
    "ref",
    "key",
    "title",
    "status",
    "serial",
    "assignee",
    "parent",
    "token",
    "revision",
}
_CONTRACT = "מיפוי פקודות העבודה אינו תואם למפרט המקומי של IT Advisor"
_INVALID = "זהות או שדות פקודת העבודה ב־DCIM אינם תקינים"


def _require(condition, message=_CONTRACT):
    if not condition:
        raise WorkError(message)


def _text(value, *, optional=False, maximum=255):
    if optional and value in ("", None):
        return ""
    if type(value) is int:
        value = str(value)
    _require(
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and value == value.strip()
        and value.isprintable(),
        _INVALID,
    )
    return value


def _identifier(value):
    _require(isinstance(value, str) and _ID.fullmatch(value), _INVALID)
    return value


def _json_operation(spec, operation):
    media = operation.get("requestBody", {}).get("content") or operation.get(
        "consumes", spec.get("consumes", [])
    )
    _require(isinstance(media, (dict, list)) and "application/json" in media)


def _route(spec, path, scope, paging, writable):
    _require(isinstance(path, str) and _PATH.fullmatch(path))
    paths = spec["paths"]
    route = paths[path]
    params = {}
    for item in route.get("parameters", []) + route["get"].get("parameters", []):
        if "$ref" in item:
            ref = item["$ref"]
            _require(ref.startswith("#/"))
            item = spec
            for part in ref[2:].split("/"):
                item = item[part.replace("~1", "/").replace("~0", "~")]
        if item.get("in") == "query":
            params[item["name"]] = item
    query = {*scope, paging["offset"], paging["limit"]}
    _require(query <= params.keys())
    _require(all(k in query or not p.get("required") for k, p in params.items()))
    details = [
        operation
        for name, operation in paths.items()
        if re.fullmatch(re.escape(path) + r"/\{[\w-]+\}", name) and "get" in operation
    ]
    _require(len(details) == 1 and isinstance(details[0]["get"], dict))
    if writable:
        _json_operation(spec, route["post"])
        _json_operation(spec, details[0]["patch"])
    offset, limit = (params[paging[key]] for key in ("offset", "limit"))
    start, count = (param.get("schema", param) for param in (offset, limit))
    _require(all(item.get("type", "integer") == "integer" for item in (start, count)))
    maximum = count.get("maximum", 100)
    _require(type(maximum) is int and maximum > 0 and start.get("minimum", 0) <= 0)
    size = min(100, maximum)
    _require(count.get("minimum", 1) <= size)
    return size


class DcimOrders:
    """Accept only an explicit, scoped administrative work collection."""

    def __init__(self, config):
        try:
            options = config["WORK_DCIM"]
            spec = json.loads(
                Path(config["DCIM_OPENAPI_FILE"]).read_text(encoding="utf-8-sig")
            )
            self.orders = options["orders"]
            self.children = options.get("tasks")
            self.scope = options["scope"]
            self.fields = options["fields"]
            self.states = options["states"]
            self.writable = options.get("writable") is True
            self.paging = {
                "limit": "limit",
                "offset": "offset",
                "items": "items",
                "total": "total",
                **options.get("pagination", {}),
            }
            _require(set(self.paging) == {"items", "total", "limit", "offset"})
            _require(
                isinstance(self.scope, dict)
                and self.scope
                and all(_text(value) for value in self.scope.values())
            )
            _require(
                set(self.fields) == _FIELDS
                and len(set(self.fields.values())) == len(_FIELDS)
            )
            _require(
                set(self.states) == {"open", "in_progress", "done"}
                and len(set(self.states.values())) == 3
            )
            _require(
                all(
                    isinstance(state, str) and _text(state)
                    for state in self.states.values()
                )
            )
            names = [*self.scope, *self.fields.values(), *self.paging.values()]
            _require(
                all(_NAME.fullmatch(name) for name in names)
                and len({name.casefold() for name in names}) == len(names)
            )
            self.statuses = {value: key for key, value in self.states.items()}
            self.limits = {
                self.orders: _route(
                    spec, self.orders, self.scope, self.paging, self.writable
                )
            }
            if self.children is not None:
                _require(self.children.casefold() != self.orders.casefold())
                self.limits[self.children] = _route(
                    spec, self.children, self.scope, self.paging, self.writable
                )
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise WorkError(_CONTRACT) from exc

    def close(self):
        """The application owns the shared thread-local DCIM transport."""

    def _external(self, native, child):
        native = _identifier(_text(native))
        if self.children:
            return ("task:" if child else "order:") + native
        return native

    def _native(self, ref):
        _require(isinstance(ref, str), _INVALID)
        if not self.children:
            return self.orders, _identifier(ref)
        kind, _, native = ref.partition(":")
        _require(kind in {"order", "task"}, _INVALID)
        return (self.orders if kind == "order" else self.children), _identifier(native)

    def _parse(self, row, path):
        _require(
            isinstance(row, dict)
            and all(row.get(k) == v for k, v in self.scope.items()),
            "פקודת העבודה חורגת מתחום הסנכרון שהוגדר",
        )

        # Absent projections must not masquerade as explicit unassignment or
        # detach a subtask in the destination. Require explicit null values.
        required = ["assignee", "serial", "token"]
        if path != self.orders or not self.children:
            required.append("parent")
        _require(all(self.fields[key] in row for key in required), _INVALID)

        def field(name, optional=True):
            return _text(row.get(self.fields[name]), optional=optional)

        ident = field("ref", False)
        status = self.statuses.get(field("status", False))
        _require(status, "סטטוס פקודת העבודה ב־DCIM לא מופה")
        parent = field("parent")
        if self.children:
            _require(bool(parent) == (path == self.children), _INVALID)
        token = field("token")
        _require(not token or _TOKEN.fullmatch(token), _INVALID)
        result = Task(
            self._external(ident, path == self.children),
            field("key") or ident,
            field("title", False),
            status,
            field("serial"),
            field("assignee"),
            self._external(parent, False) if parent else "",
            token,
            field("revision", False),
        )
        _require(result.ref != result.parent, _INVALID)
        _require(not result.serial or valid_serial(result.serial), _INVALID)
        return result

    def before_write(self):
        """The engine binds a durable intent callback before each operation."""

    def _request(self,method, path, **kwargs):
        if method in ("POST","PATCH"):
            self.before_write()
        try:
            response = transport().request(method, path, **kwargs)
            if method == "PATCH":
                return None, None
            return response.json(), response.headers.get("ETag")
        except (requests.RequestException, ValueError) as exc:
            raise WorkError("לא ניתן לאמת את פקודת העבודה מול DCIM") from exc

    def scan(self):
        result = {}
        keys = self.paging
        for path in (self.orders, self.children):
            if not path:
                continue
            offset = 0
            total = None
            for _ in range(MAX_PAGES):
                params = {
                    **self.scope,
                    keys["offset"]: offset,
                    keys["limit"]: self.limits[path],
                }
                page, _etag = self._request("GET", path, params=params)
                _require(isinstance(page, dict), _INVALID)
                items = page.get(keys["items"])
                count = page.get(keys["total"])
                _require(
                    type(count) is int
                    and 0 <= count <= MAX_RECORDS
                    and isinstance(items, list)
                    and (total is None or count == total)
                    and offset + len(items) <= count,
                    "דפדוף לא תקין בפקודות העבודה",
                )
                total = count
                for row in items:
                    task = self._parse(row, path)
                    _require(task.ref not in result, "מזהה פקודת עבודה כפול ב־DCIM")
                    result[task.ref] = task
                offset += len(items)
                if offset == total:
                    break
                _require(items, "תשובה חלקית מ־DCIM")
            else:
                raise WorkError("מספר עמודי פקודות העבודה חורג מהמגבלה")
        return list(result.values())

    def _detail(self, ref):
        path, ident = self._native(ref)
        row, etag = self._request("GET", path + "/" + ident)
        task = self._parse(row, path)
        _require(task.ref == ref, _INVALID)
        return task, etag

    def read(self, ref):
        return self._detail(ref)[0]

    def _payload(self, task):
        require_integration_write("dcim")
        _require(self.writable, "החיבור לפקודות עבודה ב־DCIM מוגדר לקריאה בלבד")
        _require(task.status in self.states, _INVALID)
        _require(not task.serial or valid_serial(task.serial), _INVALID)
        values = {
            "title": _text(task.title),
            "status": self.states[task.status],
            "assignee": _text(task.assignee, optional=True) or None,
            "serial": _text(task.serial, optional=True) or None,
        }
        return {self.fields[name]: value for name, value in values.items()}

    def create(self, task):
        data = self._payload(task)
        _require(isinstance(task.token, str) and _TOKEN.fullmatch(task.token), _INVALID)
        path = self.orders
        if task.parent:
            parent = self.read(task.parent)
            _require(not parent.parent, _INVALID)
            data[self.fields["parent"]] = self._native(task.parent)[1]
            path = self.children or self.orders
        elif not self.children:
            data[self.fields["parent"]] = None
        data.update(self.scope)
        data[self.fields["token"]] = task.token
        created, _ = self._request("POST", path, json=data)
        _require(isinstance(created, dict), _INVALID)
        ref = self._external(created.get(self.fields["ref"]), path == self.children)
        observed = self.read(ref)
        _require(
            observed.token == task.token and observed.parent == task.parent,
            "לא ניתן לאמת את קישור פקודת העבודה שנוצרה",
        )
        return observed

    def update(self, before, desired):
        data = self._payload(desired)
        _require(
            (before.ref, before.parent, before.token)
            == (desired.ref, desired.parent, desired.token),
            _INVALID,
        )
        old = self._payload(before)
        changes = {k: v for k, v in data.items() if old[k] != v}
        current, etag = self._detail(before.ref)
        _require(current == before, "פקודת העבודה השתנתה ב־DCIM מאז הסריקה")
        if not changes:
            return current
        _require(
            etag and re.fullmatch(r'"[^"\r\n]+"', etag),
            "נדרש ETag מ־DCIM לפני שינוי פקודת עבודה",
        )
        path, ident = self._native(before.ref)
        self._request(
            "PATCH", path + "/" + ident, json=changes, headers={"If-Match": etag}
        )
        observed = self.read(before.ref)
        _require(
            observed.parent == before.parent
            and observed.token == before.token
            and self._payload(observed) == data,
            "לא ניתן לאמת את עדכון פקודת העבודה",
        )
        return observed
