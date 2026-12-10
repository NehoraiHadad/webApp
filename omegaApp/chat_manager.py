"""Plan assistant actions from the authenticated user's available capabilities."""

import json
from functools import cache
from pathlib import Path

from flask import current_app

from . import chat_actions
from .conversation_state import ConversationState


@cache
def intents():
    path = Path(__file__).with_name("config") / "intents.json"
    return {
        item["name"]: item["description"]
        for item in json.loads(path.read_text("utf-8"))["intents"]
    }


def json_object(response):
    text = response.strip()
    if text.startswith("```"):
        text = text.removeprefix("```").removeprefix("json").removesuffix("```").strip()
    try:
        result = json.loads(text)
    except ValueError:
        return {}
    return result if isinstance(result, dict) else {}


def history_messages(history):
    """Keep the most recent bounded turns as ordinary user/assistant content."""
    remaining = current_app.config.get("CHAT_HISTORY_CHARS", 12000)
    messages = []
    for entry in reversed(history[-50:]):
        if remaining <= 0:
            break
        content = entry["content"][-remaining:]
        remaining -= len(content)
        messages.append(
            {
                "role": "user" if entry["role"] == "user" else "assistant",
                "content": content,
            }
        )
    return list(reversed(messages))


class ChatManager:
    def __init__(self):
        self.conversation_state = ConversationState()

    async def detect_intent(self, message, history):
        supported = {
            name: description
            for name, description in intents().items()
            if name == "chat" or chat_actions.available(name)
        }
        prompt = (
            "Choose one intent for the latest message. Return JSON with name. Supported intents:\n"
            + json.dumps(supported, ensure_ascii=False)
        )
        reply = await current_app.llm_client.generate_response(
            [
                {"role": "system", "content": prompt},
                *history,
                {"role": "user", "content": message},
            ]
        )
        name = json_object(reply).get("name")
        return {"name": name if isinstance(name, str) and name in supported else "chat"}

    async def handle_message(self, message, chat_history):
        state = self.conversation_state
        history = history_messages(chat_history)
        if state.has_pending_questions() and state.current_intent:
            if not chat_actions.available(state.current_intent["name"]):
                state.clear_state()
                return {"type": "error", "message": "הפעולה אינה זמינה לחשבון שלך"}
            if len(message) > 256:
                return {
                    "type": "action",
                    "requires_input": True,
                    "response": "אפשר להזין עד 256 תווים בתשובה זו.",
                    "question": state.pending_questions[0],
                }
            question = state.get_next_question()
            state.update_context(question["context_key"], message)
            if state.has_pending_questions():
                return {
                    "type": "action",
                    "requires_input": True,
                    "question": state.pending_questions[0],
                }
            intent = state.current_intent
        else:
            intent = await self.detect_intent(message, history)
            state.context.clear()
            state.set_current_intent(intent)
        if intent["name"] == "chat":
            state.clear_state()
            reply = await current_app.llm_client.generate_response(
                [*history, {"role": "user", "content": message}]
            )
            return {"type": "chat", "response": reply}
        return await self._handle_action(intent["name"], message, history)

    async def _handle_action(self, intent, message, history):
        available = chat_actions.available(intent)
        if not available:
            return {"type": "error", "message": "הפעולה אינה זמינה לחשבון שלך"}
        schemas = [entry.describe() for entry in available]
        instruction = (
            "Select an action from the supplied catalog. Return a JSON object with endpoint, parameters and response. "
            "To request missing parameters, return requires_more_info=true and missing_params as a list of "
            "objects with param_name and question. Speak Hebrew to the user.\n"
            + json.dumps(schemas, ensure_ascii=False)
        )
        context = self.conversation_state.context
        latest = (
            message
            if not context
            else json.dumps(
                {"message": message, "answers": context}, ensure_ascii=False
            )
        )
        reply = await current_app.llm_client.generate_response(
            [
                {"role": "system", "content": instruction},
                *history,
                {"role": "user", "content": latest},
            ]
        )
        plan = json_object(reply)
        if plan.get("requires_more_info") is True:
            return self._questions(plan, available)
        endpoint = plan.get("endpoint")
        if not isinstance(endpoint, str) or not any(
            entry.endpoint == endpoint for entry in available
        ):
            return {"type": "error", "message": "לא נמצאה פעולה מתאימה לבקשה"}
        result = await self.call_api(endpoint, plan.get("parameters", {}))
        status = result.get("status", "error")
        self.conversation_state.add_action_result(endpoint, {"status": status}, status)
        outcome = result.get("response") or result.get("message")
        if status != "success":
            return {
                "type": "error",
                "message": outcome or "הפעולה לא הושלמה",
                "result": result,
            }
        # A deterministic service receipt survives model outages. Do not send service
        # payloads to a model just to describe an operation it already completed.
        return {
            "type": "action",
            "action": intent,
            "response": outcome or "הפעולה הושלמה",
            "action_steps": [],
            "result": result,
            "next_steps": {},
        }

    def _questions(self, plan, actions):
        field_names = set()
        for action in actions:
            fields = action.schema["properties"]
            field_names.update(fields)
            field_names.update(fields.get("params", {}).get("properties", {}))
        # The display name used by the firmware dialog is also accepted in old turns.
        if "data" in field_names:
            field_names.add("firmware_version")
        pending = []
        seen = set()
        requests = plan.get("missing_params", [])
        for item in requests[:8] if isinstance(requests, list) else []:
            if not isinstance(item, dict):
                continue
            name, question = item.get("param_name"), item.get("question")
            if (
                isinstance(name, str)
                and name in field_names
                and name not in seen
                and isinstance(question, str)
                and question.strip()
            ):
                pending.append({"context_key": name, "text": question.strip()[:512]})
                seen.add(name)
        if not pending:
            return {
                "type": "error",
                "message": "לא זוהו פרטים חסרים. אפשר לנסח את הבקשה מחדש.",
            }
        self.conversation_state.pending_questions = pending
        response = plan.get("response")
        return {
            "type": "action",
            "action": self.conversation_state.current_intent["name"],
            "response": response[:1000] if isinstance(response, str) else "",
            "requires_input": True,
            "question": pending[0],
        }

    async def call_api(self, endpoint, parameters):
        return await chat_actions.execute(
            endpoint, parameters, self.conversation_state.current_intent["name"]
        )
