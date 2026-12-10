import hashlib
import json
import time
from dataclasses import asdict
from datetime import datetime

from filelock import FileLock, Timeout
from flask import Blueprint, abort, current_app, g, jsonify, request

from ..chat_manager import ChatManager
from ..conversation_state import ActionResult
from ..db import get_db

bp = Blueprint("chat", __name__, url_prefix="/chat")


def conversation_id():
    key = request.headers.get("X-Conversation-Id", "default")
    if not key or len(key) > 128:
        abort(400, "Invalid conversation identifier")
    return key


def lock_for(key):
    slot = hashlib.sha256(f"{g.username}/{key}".encode()).digest()[0] % 64
    return FileLock(f"{current_app.config['DATABASE']}.chat-{slot}.lock", timeout=0)


def manager_for(key):
    manager = ChatManager()
    row = (
        get_db()
        .execute(
            """SELECT state FROM chat_sessions WHERE owner=? AND conversation=?
        AND updated_at>=?""",
            (g.username, key, int(time.time()) - 86400),
        )
        .fetchone()
    )
    if row:
        values = json.loads(row[0])
        for field in (
            "pending_questions",
            "context",
            "current_intent",
            "executed_actions",
        ):
            setattr(manager.conversation_state, field, values[field])
        for name, item in values["action_results"].items():
            item["timestamp"] = datetime.fromisoformat(item["timestamp"])
            manager.conversation_state.action_results[name] = ActionResult(**item)
    return manager


@bp.post("/message")
async def handle_message():
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400, "Invalid request")
    message, history = data.get("message"), data.get("chat_history", [])
    if (
        not isinstance(message, str)
        or not message.strip()
        or len(message) > 16000
        or not isinstance(history, list)
    ):
        abort(400, "Invalid message")
    if any(
        not isinstance(item, dict)
        or item.get("role") not in ("assistant", "bot", "user")
        or not isinstance(item.get("content"), str)
        for item in history
    ):
        abort(400, "Invalid conversation history")
    key = conversation_id()
    try:
        with lock_for(key):
            manager = manager_for(key)
            result = await manager.handle_message(message, history[-50:])
            state = manager.conversation_state
            record = {
                k: getattr(state, k)
                for k in (
                    "pending_questions",
                    "context",
                    "current_intent",
                    "executed_actions",
                )
            }
            record["action_results"] = {
                k: asdict(v) for k, v in state.action_results.items()
            }
            now = int(time.time())
            db = get_db()
            with db:
                db.execute(
                    "DELETE FROM chat_sessions WHERE updated_at<?", (now - 86400,)
                )
                db.execute(
                    "INSERT OR REPLACE INTO chat_sessions VALUES (?,?,?,?)",
                    (
                        g.username,
                        key,
                        json.dumps(record, default=datetime.isoformat),
                        now,
                    ),
                )
            return jsonify({**result, "state_summary": state.get_state_summary()})
    except Timeout:
        abort(409, "A message is already being processed")


@bp.get("/state")
def get_conversation_state():
    return jsonify(
        manager_for(conversation_id()).conversation_state.get_state_summary()
    )


@bp.post("/state/clear")
def clear_conversation_state():
    key = conversation_id()
    try:
        with lock_for(key), get_db() as db:
            db.execute(
                "DELETE FROM chat_sessions WHERE owner=? AND conversation=?",
                (g.username, key),
            )
    except Timeout:
        abort(409, "A message is already being processed")
    return jsonify(status="success")
