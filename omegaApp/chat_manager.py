import inspect
import json
import os
from typing import Dict, Any, List, Callable
from flask import current_app
from .logger_manager import LoggerManager
from .conversation_state import ConversationState

logger = LoggerManager().get_logger()


class ChatManager:
    def __init__(self):
        logger.info("Initializing ChatManager")
        self.intents = self._load_json_config("intents.json")
        self.actions = self._load_json_config("actions.json")
        self.function_registry = self._initialize_function_registry()
        self.conversation_state = ConversationState()

    def _load_json_config(self, filename: str) -> Dict:
        """Load JSON configuration file from config directory"""
        try:
            config_path = os.path.join(os.path.dirname(__file__), "config", filename)
            logger.info(f"Loading config file: {config_path}")
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
                logger.info(f"Successfully loaded {filename}")
                return config
        except Exception as e:
            logger.error(f"Error loading {filename}: {str(e)}")
            return {}

    def _initialize_function_registry(self) -> Dict[str, Callable]:
        """Initialize the function registry by dynamically importing functions from actions.json"""
        registry = {}

        # Iterate through all actions and their sub-actions
        for main_action in self.actions.get("api", {}).get("action", []):
            action_name = main_action.get("name")
            for sub_action in main_action.get("actions", []):
                func_name = sub_action.get("name")
                # The path will be used as the key in the registry
                path = sub_action.get("path")
                if path:
                    registry[path] = {
                        "name": func_name,
                        "description": sub_action.get("description", ""),
                        "parameters": sub_action.get("parameters", {}),
                    }
                    logger.info(
                        f"Registered API endpoint {path} for action {action_name}/{func_name}"
                    )

        return registry

    def _format_chat_history(self, chat_history: List[Dict[str, str]]) -> str:
        """Format chat history for LLM context"""
        return "\n".join(
            [
                f"{'User' if msg['role'] == 'user' else 'Assistant'}: {msg['content']}"
                for msg in chat_history
            ]
        )

    def _clean_json_response(self, response: str) -> dict:
        """Clean and validate JSON from LLM response"""
        try:
            # Remove markdown if present
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0]
            elif "```" in response:
                response = response.split("```")[1].split("```")[0]

            result = json.loads(response.strip())
            return result if isinstance(result, dict) else {}
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse JSON: {str(e)}")
            return {}

    async def detect_intent(
        self, message: str, chat_history: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Detect the user's intent from their message using the language model"""
        try:
            formatted_history = self._format_chat_history(chat_history)
            prompt = f"""Based on the following conversation and intents, determine the most likely intent for the last user message.

Conversation history:
{formatted_history}

Available intents:
{json.dumps(self.intents, indent=2, ensure_ascii=False)}

Return only a JSON object with:
1. name: The intent name if found or unknown
2. confidence: Confidence score between 0-1
3. extracted_params: Any relevant parameters extracted from the message (e.g. server name/id)"""

            response = await current_app.llm_client.generate_response(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": message},
                ]
            )

            result = self._clean_json_response(response)
            return (
                result
                if isinstance(result.get("name"), str)
                else {"name": "chat", "confidence": 1.0, "extracted_params": {}}
            )

        except Exception as e:
            logger.error(f"Error detecting intent: {str(e)}")
            return {"name": "chat", "confidence": 1.0, "extracted_params": {}}

    async def handle_message(
        self, message: str, chat_history: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Main entry point for handling user messages"""

        # Check for pending questions first
        if self.conversation_state.has_pending_questions():
            question = self.conversation_state.get_next_question()
            if question:
                # Use the answer to update context
                self.conversation_state.update_context(
                    question.get("context_key", "last_answer"), message
                )
                # Analyze if we can proceed with the next action
                return await self._continue_action_chain()

        # First detect the intent
        intent = await self.detect_intent(message, chat_history)

        # Set the current intent in conversation state
        self.conversation_state.set_current_intent(intent)

        # If it's a regular chat, handle as conversation
        if intent["name"] == "chat" or intent["name"] == "unknown":
            logger.info("Handling as regular chat")
            self.conversation_state.clear_state()
            return await self._handle_chat(message, chat_history)

        # For process/action intents, let LLM decide how to proceed
        logger.info("Handling as action")
        return await self._handle_action_with_state(intent, message, chat_history)

    async def _handle_chat(
        self, message: str, chat_history: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Handle regular chat messages"""
        formatted_history = self._format_chat_history(chat_history)
        response = await current_app.llm_client.generate_response(
            [
                {
                    "role": "system",
                    "content": f"""Previous conversation:\n{formatted_history}""",
                },
                {"role": "user", "content": message},
            ]
        )
        return {"type": "chat", "response": response}

    async def _handle_action_with_state(
        self, intent: Dict[str, Any], message: str, chat_history: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        try:
            # Find action configuration
            matching_action = None
            for action in self.actions.get("api", {}).get("action", []):
                if action.get("name") == intent["name"]:
                    matching_action = action
                    break

            if not matching_action:
                logger.warning(
                    f"No action found for intent {intent['name']}, falling back to chat"
                )
                return await self._handle_chat(message, chat_history)

            # Get current context
            context = self.conversation_state.get_context_for_next_action()

            # Ask LLM to analyze and decide next steps
            prompt = await self._generate_action_prompt(
                matching_action, message, chat_history, context
            )

            logger.info("Sending action analysis prompt to LLM")
            response = await current_app.llm_client.generate_response(
                [{"role": "system", "content": prompt}]
            )

            result = self._clean_json_response(response)
            if not result:
                logger.error("Failed to parse LLM response for action analysis")
                return {
                    "type": "error",
                    "message": "Could not determine how to proceed",
                }

            # Check if we need more information
            if result.get("requires_more_info", False):
                # Add questions to state
                for question in result.get("missing_params", []):
                    self.conversation_state.add_pending_question(
                        {
                            "text": question["question"],
                            "context_key": question["param_name"],
                        }
                    )

                return {
                    "type": "action",
                    "action": intent["name"],
                    "response": result.get("response"),
                    "requires_input": True,
                    "question": self.conversation_state.pending_questions[0]
                    if self.conversation_state.pending_questions
                    else None,
                }

            # Execute the decided action
            if result.get("endpoint"):
                try:
                    api_result = await self.call_api(
                        result["endpoint"], result.get("parameters", {})
                    )

                    # Store the result in conversation state with success status
                    self.conversation_state.add_action_result(
                        result["endpoint"],
                        api_result,
                        status="success"
                        if api_result.get("status") != "error"
                        else "error",
                        description=result.get("response", ""),
                    )

                    # Analyze results to determine next steps
                    next_steps = await self.analyze_results(api_result)

                    return {
                        "type": "action",
                        "action": intent["name"],
                        "response": result.get("response"),
                        "action_steps": result.get("action_steps", []),
                        "result": api_result,
                        "next_steps": next_steps,
                    }

                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"Error executing action: {error_msg}")
                    self.conversation_state.add_action_result(
                        result["endpoint"],
                        {},
                        status="error",
                        description="Error executing action",
                        error=error_msg,
                    )
                    return {
                        "type": "error",
                        "message": f"Error executing action: {error_msg}",
                    }

            return {
                "type": "error",
                "message": "No endpoint specified in action result",
            }

        except Exception as e:
            logger.error(f"Error handling action: {str(e)}")
            return {
                "type": "error",
                "message": "אירעה שגיאה בביצוע הפעולה. אנא נסה שוב.",
            }

    async def analyze_results(self, results: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze API results and determine next steps"""
        context = self.conversation_state.get_context_for_next_action()

        prompt = f"""Based on these API results and current context, determine what should be done next:

Current Context:
{json.dumps(context, indent=2, ensure_ascii=False)}

Latest API Results:
{json.dumps(results, indent=2, ensure_ascii=False)}

Return a JSON object with:
1. next_action: Next action to take (or "complete" if done)
2. explanation: Why this next action is needed
3. parameters: Any parameters needed for the next action
4. user_message: Message to show to the user about what's happening"""

        response = await current_app.llm_client.generate_response(
            [{"role": "system", "content": prompt}]
        )

        result = self._clean_json_response(response)
        return (
            result
            if result
            else {
                "next_action": "complete",
                "explanation": "Could not determine next steps",
                "parameters": {},
                "user_message": "המשימה הושלמה",
            }
        )

    async def _continue_action_chain(self) -> Dict[str, Any]:
        """Continue executing actions after receiving user input"""
        context = self.conversation_state.get_context_for_next_action()
        current_intent = context["current_intent"]

        if not current_intent:
            logger.error("No current intent found when continuing action chain")
            return {
                "type": "error",
                "message": "Could not continue the process - missing context",
            }

        return await self._handle_action_with_state(
            current_intent,
            "",  # No new message needed as we're continuing existing flow
            [],  # Empty chat history as context is in state
        )

    async def _generate_action_prompt(
        self,
        action_config: Dict[str, Any],
        message: str,
        chat_history: List[Dict[str, str]],
        context: Dict[str, Any],
    ) -> str:
        """Generate a detailed prompt for action analysis"""
        return f"""Based on this action configuration, conversation history, and current context, determine how to proceed:

Previous conversation:
{self._format_chat_history(chat_history)}

Latest message: {message}

Current Context:
{json.dumps(context, indent=2, ensure_ascii=False)}

Action Configuration:
{json.dumps(action_config, indent=2, ensure_ascii=False)}

Available API Endpoints:
{json.dumps([action.get("path") for action in action_config.get("actions", [])], indent=2, ensure_ascii=False)}

Return a JSON object with:
1. endpoint: The API endpoint path to call
2. parameters: Parameters needed for the endpoint based on its required parameters
3. response: Natural language response to show the user explaining what will be done
4. action_steps: Array of steps you'll take to complete this action
5. requires_more_info: true if more information is needed from the user
6. missing_params: array of objects with "param_name" and "question" if requires_more_info is true"""

    async def call_api(self, endpoint, parameters):
        """Dispatch only registered read actions and draft creation, in the user's context."""
        from .routes.dcim_api import search_assets, search_servers
        from .routes.automations_api import (
            get_firmware_versions,
            prepare_automation,
            search_server,
        )
        from flask import g

        handlers = {
            "/api/dcim/assets/search": search_assets,
            "/api/dcim/servers/search": search_servers,
            "/api/automations/search_server": lambda search_type, search_term: (
                search_server(search_type, search_term)
            ),
            "/api/automations/pull-fw-list-package": get_firmware_versions,
            "/api/automations/prepare-automation": prepare_automation,
        }
        if endpoint not in self.function_registry or endpoint not in handlers:
            return {"status": "error", "response": "פעולה לא זמינה"}
        if endpoint.endswith("prepare-automation") and g.role not in {
            "operator",
            "admin",
        }:
            return {"status": "error", "response": "נדרשת הרשאת מפעיל"}
        result = handlers[endpoint](**parameters)
        return await result if inspect.isawaitable(result) else result
