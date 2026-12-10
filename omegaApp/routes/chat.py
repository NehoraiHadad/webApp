"""Conversation state and idempotent receipts for individual chat turns."""

import asyncio
import hashlib
import json
import time
from dataclasses import asdict
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from filelock import FileLock, Timeout
from flask import Blueprint, abort, current_app, g, jsonify, request

from ..chat_actions import draft_result
from ..chat_manager import ChatManager
from ..conversation_state import ActionResult
from ..db import get_db
from ..security import allowed

bp = Blueprint("chat", __name__, url_prefix="/chat")
RETENTION = 86400
STATE_FIELDS = ("pending_questions", "context", "current_intent", "executed_actions")


def conversation_id():
    key = request.headers.get("X-Conversation-Id", "default")
    if not key or len(key) > 128:
        abort(400, "Invalid conversation identifier")
    return key


def lock_for(key):
    scope = json.dumps([g.username, key], ensure_ascii=False)
    digest = hashlib.sha256(scope.encode()).hexdigest()
    return FileLock(f"{current_app.config['DATABASE']}.chat-{digest}.lock", timeout=0)


def manager_for(key):
    manager = ChatManager()
    row = (
        get_db()
        .execute(
            "SELECT state FROM chat_sessions WHERE owner=? AND conversation=? AND updated_at>=?",
            (g.username, key, int(time.time()) - RETENTION),
        )
        .fetchone()
    )
    if row:
        values = json.loads(row[0])
        state = manager.conversation_state
        for field in STATE_FIELDS:
            setattr(state, field, values[field])
        state.executed_actions_count = values.get(
            "executed_actions_count", len(state.executed_actions)
        )
        state.executed_actions = state.executed_actions[-50:]
        for name, item in values["action_results"].items():
            # Older sessions can contain complete infrastructure responses. Retain
            # the action status for compatibility without carrying those payloads on.
            item["description"] = item["error"] = ""
            item["result"] = {"status": item["status"]}
            item["timestamp"] = datetime.fromisoformat(item["timestamp"])
            state.action_results[name] = ActionResult(**item)
    return manager


def save_state(db, key, state, now):
    record = {field: getattr(state, field) for field in STATE_FIELDS}
    record["executed_actions_count"] = state.executed_actions_count
    record["action_results"] = {k: asdict(v) for k, v in state.action_results.items()}
    db.execute(
        """INSERT OR REPLACE INTO chat_sessions(owner,conversation,state,updated_at)
        VALUES (?,?,?,?)""",
        (g.username, key, json.dumps(record, default=datetime.isoformat), now),
    )


def request_id():
    raw = request.headers.get("Idempotency-Key")
    if raw is None:
        return str(uuid4())
    try:
        return str(UUID(raw))
    except ValueError:
        abort(400, "Invalid chat request identifier")


def saved_response(receipt):
    status, body, capability = json.loads(receipt)
    if capability and not allowed(capability):
        abort(403, "אין הרשאה לצפות בתוצאת הפעולה")
    return jsonify(body), status


def recover_draft():
    if not allowed("automation.prepare"):
        return None
    row = (
        get_db()
        .execute(
            "SELECT instance_id, server_name FROM automations WHERE instance_id=? AND user_id=?",
            (g.chat_draft_id, g.username),
        )
        .fetchone()
    )
    if row is None:
        return None
    result = draft_result(row)
    return {
        "type": "action",
        "action": "upgrade_server",
        "response": result["response"],
        "result": result,
        "delivery": "recovered",
    }


def store_receipt(db, scope, body, status, capability):
    db.execute(
        "UPDATE chat_requests SET response=? WHERE owner=? AND conversation=? AND request_id=?",
        (json.dumps([status, body, capability], ensure_ascii=False), *scope),
    )


async def run_turn(key, turn_id, message, history):
    scope = (g.username, key, turn_id)
    g.chat_draft_id = str(uuid5(NAMESPACE_URL, "omega:chat-draft:" + json.dumps(scope)))
    fingerprint = hashlib.sha256(
        json.dumps([message, history], sort_keys=True).encode()
    ).hexdigest()
    db = get_db()
    now = int(time.time())
    with db:
        db.execute("DELETE FROM chat_requests WHERE created_at<?", (now - RETENTION,))
        db.execute("DELETE FROM chat_sessions WHERE updated_at<?", (now - RETENTION,))
        prior = db.execute(
            "SELECT fingerprint,response FROM chat_requests WHERE owner=? AND conversation=? AND request_id=?",
            scope,
        ).fetchone()
        if prior:
            if prior["fingerprint"] != fingerprint:
                abort(409, "מזהה ההודעה כבר משויך לתוכן אחר")
            if prior["response"] is not None:
                return saved_response(prior["response"])
            recovered = recover_draft()
            if recovered:
                recovered["request_id"] = turn_id
                store_receipt(db, scope, recovered, 200, "automation.prepare")
                return jsonify(recovered)
            return jsonify(
                type="error",
                delivery="interrupted",
                request_id=turn_id,
                message="הטיפול בהודעה קודמת נקטע. ניתן לבדוק את מצב הפעולה במסך האוטומציות.",
            ), 409
        db.execute(
            """INSERT INTO chat_requests(owner,conversation,request_id,fingerprint,created_at)
                   VALUES (?,?,?,?,?)""",
            (*scope, fingerprint, now),
        )

    manager = manager_for(key)
    try:
        async with asyncio.timeout(current_app.config.get("CHAT_TIMEOUT_SECONDS", 45)):
            result = await manager.handle_message(message, history)
        result = {
            **result,
            "state_summary": manager.conversation_state.get_state_summary(),
        }
        status = 200
    except TimeoutError:
        result = {
            "type": "error",
            "delivery": "timeout",
            "message": "הבקשה חרגה מהזמן שהוקצב. אפשר לשלוח את ההודעה שוב.",
        }
        status = 504
    except Exception as error:  # noqa: BLE001 - Recover a committed draft on any unexpected turn failure.
        current_app.logger.warning(
            "Chat turn %s failed (%s)", turn_id, type(error).__name__
        )
        result = {
            "type": "error",
            "delivery": "unavailable",
            "message": "שירות השיחה אינו זמין כרגע. אפשר לנסות שוב.",
        }
        status = 502
    capability = g.get("chat_action_capability")
    if status != 200:
        recovered = recover_draft()
        if recovered:
            result, status, capability = recovered, 200, "automation.prepare"
    result["request_id"] = turn_id
    with db:
        if status == 200:
            save_state(db, key, manager.conversation_state, int(time.time()))
        store_receipt(db, scope, result, status, capability)
    return jsonify(result), status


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
    key, turn_id = conversation_id(), request_id()
    try:
        with lock_for(key):
            return await run_turn(key, turn_id, message, history[-50:])
    except Timeout:
        return jsonify(
            type="error",
            delivery="in_progress",
            request_id=turn_id,
            message="הודעה בשיחה זו עדיין בטיפול. אפשר לבדוק שוב בעוד רגע.",
        ), 409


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
            # Keep request IDs as tombstones so a network retry cannot recreate a cleared action.
            db.execute(
                "UPDATE chat_requests SET response=? WHERE owner=? AND conversation=?",
                (
                    json.dumps(
                        [
                            410,
                            {
                                "type": "error",
                                "delivery": "cleared",
                                "message": "השיחה נוקתה.",
                            },
                            None,
                        ]
                    ),
                    g.username,
                    key,
                ),
            )
    except Timeout:
        abort(409, "A message is already being processed")
    return jsonify(status="success")
