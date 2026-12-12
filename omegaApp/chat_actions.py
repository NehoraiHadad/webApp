"""Actions the assistant can propose. The same entries describe and execute them."""

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from inspect import isawaitable
from threading import BoundedSemaphore

from flask import current_app, g

from .modules.automation_catalog import get_firmware_versions, search_server
from .modules.chat_operations import asset_state, open_issues, shift_context
from .modules.dcim_client import AmbiguousAsset, DCIMClient
from .security import allowed


def obj(properties, required=()):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


TEXT = {"type": "string", "minLength": 1, "maxLength": 256}
BOOLEAN = {"type": "boolean"}
PROVIDER = {**TEXT, "enum": ["ucs", "dell"]}


def validate(schema, value):
    kind = schema["type"]
    if kind == "object":
        fields = schema["properties"]
        if (
            not isinstance(value, dict)
            or not set(schema["required"]) <= value.keys() <= fields.keys()
        ):
            raise ValueError("Invalid action fields")
        for key, item in value.items():
            validate(fields[key], item)
    elif kind == "boolean":
        if type(value) is not bool:
            raise ValueError("Expected a boolean")
    elif (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > schema.get("maxLength", 256)
    ):
        raise ValueError("Invalid text field")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Unexpected action parameter")


def search_asset(query, search_type="server", include_details=True):
    try:
        asset = DCIMClient().search_asset(
            {"q": query, "type": search_type}, include_details
        )
    except AmbiguousAsset as error:
        labels = [
            f"{str(item['id'])[:128]} · {str(item['name'])[:128]}"
            if item.get("name")
            else str(item["id"])[:128]
            for item in error.candidates
        ]
        return {
            "status": "ambiguous",
            "response": "יש לדייק את החיפוש לפי הנכס המבוקש. תוצאות אפשריות\n"
            + "\n".join(labels),
        }
    if not asset:
        return {"status": "not_found", "response": "לא נמצא נכס מתאים"}
    return {
        "status": "success",
        "response": f"נמצא הנכס {asset.get('name') or asset.get('id', query)}",
        "data": asset,
    }


def lookup_server(search_type, search_term, provider="ucs"):
    return search_server(search_type, search_term, provider)


def draft_result(draft):
    return {
        "status": "success",
        "data": {
            "instance_id": draft["instance_id"],
            "server_name": draft["server_name"],
        },
        "response": f"נשמרה טיוטת שדרוג עבור {draft['server_name']}. אפשר לבדוק ולאשר אותה במסך האוטומציות.",
    }


def draft(automation_type, params):
    try:
        result = current_app.automationManager.prepare_automation(
            automation_type, params, instance_id=g.get("chat_draft_id")
        )
    except ValueError:
        return {
            "status": "invalid",
            "response": "יש לבדוק את פרטי השרת ואת חבילת הקושחה שנבחרה",
        }
    return draft_result(result)


@dataclass(frozen=True)
class Action:
    endpoint: str
    intent: str
    capability: str
    description: str
    schema: dict
    handler: Callable[..., dict | Awaitable[dict]]
    result_fields: tuple[str, ...]
    read: bool = True

    def describe(self):
        return {
            "endpoint": self.endpoint,
            "description": self.description,
            "parameters": self.schema,
        }


ASSET_FIELDS = ("id", "name", "serialNumber", "modelName")
ACTIONS = {
    action.endpoint: action
    for action in (
        Action(
            "/handoff/",
            "shift_context",
            "app.read",
            "Current duty assignment, open issue count and my pending upgrades.",
            obj({}),
            shift_context,
            (
                "name",
                "date",
                "start",
                "end",
                "active",
                "conflict",
                "open_issues",
                "my_pending_jobs",
            ),
        ),
        Action(
            "/api/assets",
            "asset_state",
            "app.read",
            "Check inventory and lifecycle status by exact serial or Service Tag.",
            obj({"serial": TEXT}, ["serial"]),
            asset_state,
            ("serial", "hostname", "model", "status", "state"),
        ),
        Action(
            "/issues/list",
            "open_issues",
            "app.read",
            "Open issues sorted by priority. Filter by exact serial if specified.",
            obj({"serial": TEXT}),
            open_issues,
            ("id", "server_name", "priority", "status", "jira_key", "total"),
        ),
        Action(
            "/api/dcim/assets/search",
            "find_server",
            "dcim.search",
            "Find an IT Advisor asset.",
            obj(
                {"query": TEXT, "search_type": TEXT, "include_details": BOOLEAN},
                ["query"],
            ),
            search_asset,
            ASSET_FIELDS,
        ),
        Action(
            "/api/dcim/servers/search",
            "find_server",
            "dcim.search",
            "Find an IT Advisor server.",
            obj({"query": TEXT}, ["query"]),
            search_asset,
            ASSET_FIELDS,
        ),
        Action(
            "/api/automations/search_server",
            "upgrade_server",
            "automation.read",
            "Look up a UCS server or a Dell iDRAC alias (name) or Service Tag (serial).",
            obj(
                {
                    "provider": PROVIDER,
                    "search_type": {
                        **TEXT,
                        "enum": ["name", "serial", "serial_number", "id", "location"],
                    },
                    "search_term": TEXT,
                },
                ["search_type", "search_term"],
            ),
            lookup_server,
            ("provider", "name", "serial", "model", "version", "bios_version"),
        ),
        Action(
            "/api/automations/pull-fw-list-package",
            "upgrade_server",
            "automation.read",
            "List firmware packages for UCS (default) or Dell.",
            obj({"provider": PROVIDER}),
            get_firmware_versions,
            (
                "name",
                "blade_bundle_version",
                "rack_bundle_version",
                "model",
                "component",
                "source_version",
                "version",
            ),
        ),
        Action(
            "/api/automations/prepare-automation",
            "upgrade_server",
            "automation.prepare",
            "Create an upgrade draft using a package name in data. Set provider to dell for iDRAC. A separate manual approval is required to run it.",
            obj(
                {
                    "automation_type": {
                        **TEXT,
                        "enum": ["server_upgrade", "dell_upgrade"],
                    },
                    "params": obj(
                        {
                            "provider": PROVIDER,
                            "server_name": TEXT,
                            "serial_number": TEXT,
                            "data": TEXT,
                            "intermediate_version": TEXT,
                        },
                        ["server_name", "serial_number", "data"],
                    ),
                },
                ["automation_type", "params"],
            ),
            draft,
            ("instance_id", "server_name"),
            read=False,
        ),
    )
}


def available(intent):
    return [
        entry
        for entry in ACTIONS.values()
        if entry.intent == intent and allowed(entry.capability)
    ]


# Legacy UCS SDK and requests calls are synchronous. Give them bounded worker
# slots so cancelling a chat deadline does not block Flask's event loop teardown.
_read_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="chat-read")
_read_slots = BoundedSemaphore(4)


async def read_result(action, parameters):
    if not _read_slots.acquire(blocking=False):
        return {"status": "busy", "response": "שירות החיפוש עמוס. אפשר לנסות שוב."}
    app = current_app._get_current_object()
    username, capabilities = g.username, frozenset(g.capabilities)

    def run():
        with app.app_context():
            g.username, g.capabilities = username, capabilities
            value = action.handler(**parameters)
            return asyncio.run(value) if isawaitable(value) else value

    try:
        future = _read_pool.submit(run)
    except RuntimeError:
        _read_slots.release()
        raise
    future.add_done_callback(lambda _: _read_slots.release())
    return await asyncio.wrap_future(future)


async def execute(endpoint, parameters, intent):
    action = ACTIONS.get(endpoint)
    if action is None or action.intent != intent or not allowed(action.capability):
        return {"status": "error", "response": "הפעולה אינה זמינה לשיחה זו"}
    try:
        validate(action.schema, parameters)
    except ValueError:
        return {
            "status": "invalid",
            "response": "חסרים פרטים לפעולה או שאחד הערכים אינו תקין",
        }
    g.chat_action_capability = action.capability
    result = (
        await read_result(action, parameters)
        if action.read
        else action.handler(**parameters)
    )
    if not isinstance(result, dict) or not isinstance(result.get("status"), str):
        raise TypeError("Invalid action result")
    status = result["status"]
    message = result.get("response") or result.get("message")
    data = result.get("data")
    details = {}
    if status == "success":

        def select(row):
            return {
                name: row[name][:256] if isinstance(row[name], str) else row[name]
                for name in action.result_fields
                if isinstance(row.get(name), (str, int, float, bool))
            }

        if isinstance(data, list):
            details["data"] = [
                select(row) for row in data[:50] if isinstance(row, dict)
            ]
        elif isinstance(data, dict):
            details["data"] = select(data)
        if not message:
            matches = details.get("data", [])
            rows = [matches] if isinstance(matches, dict) else matches
            labels = [
                " · ".join(
                    str(row[key])
                    for key in ("name", "serial", "version")
                    if row.get(key)
                )
                for row in rows
            ]
            message = "\n".join(filter(None, labels))
    return {
        "status": status,
        "response": message[:2000]
        if isinstance(message, str)
        else ("הפעולה הושלמה" if status == "success" else "הפעולה לא הושלמה"),
        **details,
    }
