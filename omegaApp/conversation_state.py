from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .logger_manager import LoggerManager

logger = LoggerManager().get_logger()


@dataclass
class ActionResult:
    """Represents the result of an executed action"""

    action_name: str
    result: dict[str, Any]
    status: str
    timestamp: datetime = field(default_factory=datetime.now)
    description: str = ""
    error: str = ""


class ConversationState:
    """Manages the state of a conversation including actions and their results"""

    def __init__(self):
        self.current_intent: dict[str, Any] | None = None
        self.executed_actions: list[str] = []
        self.executed_actions_count = 0
        self.action_results: dict[str, ActionResult] = {}
        self.pending_questions: list[dict[str, Any]] = []
        self.context: dict[str, Any] = {}
        self.logger = LoggerManager().get_logger()

    def set_current_intent(self, intent: dict[str, Any]) -> None:
        """Set the current active intent"""
        self.current_intent = intent

    def add_action_result(
        self,
        action_name: str,
        result: dict[str, Any],
        status: str,
        description: str = "",
        error: str = "",
    ) -> None:
        """Add a result for an executed action"""
        self.action_results[action_name] = ActionResult(
            action_name=action_name,
            result=result,
            status=status,
            description=description,
            error=error,
        )
        self.executed_actions_count += 1
        self.executed_actions.append(action_name)
        del self.executed_actions[:-50]

    def get_action_result(self, action_name: str) -> ActionResult | None:
        """Get the result of a specific action"""
        return self.action_results.get(action_name)

    def add_pending_question(self, question: dict[str, Any]) -> None:
        """Add a question that needs to be answered by the user"""
        self.pending_questions.append(question)

    def has_pending_questions(self) -> bool:
        """Check if there are any pending questions"""
        return len(self.pending_questions) > 0

    def get_next_question(self) -> dict[str, Any] | None:
        """Get the next question to ask the user"""
        return self.pending_questions.pop(0) if self.pending_questions else None

    def update_context(self, key: str, value: Any) -> None:
        """Update the conversation context with new information"""
        self.context[key] = value

    def get_context_for_next_action(self) -> dict[str, Any]:
        """Get context information for the next action"""
        return {
            "current_intent": self.current_intent,
            "executed_actions": self.executed_actions,
            "additional_context": self.context,
        }

    def get_state_summary(self) -> dict[str, Any]:
        """Get a summary of the current state"""
        return {
            "intent": self.current_intent["name"] if self.current_intent else None,
            "executed_actions_count": self.executed_actions_count,
            "pending_questions_count": len(self.pending_questions),
            "context_keys": list(self.context.keys()),
        }

    def clear_state(self) -> None:
        """Clear all state information"""
        self.current_intent = None
        self.executed_actions.clear()
        self.executed_actions_count = 0
        self.action_results.clear()
        self.pending_questions.clear()
        self.context.clear()
        self.logger.debug("Cleared conversation state")
