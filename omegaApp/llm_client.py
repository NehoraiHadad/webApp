"""Client for the explicitly configured OpenAI-compatible model service."""

import aiohttp
from flask import current_app


class LLMClient:
    def __init__(self, api_key, model_name):
        self.api_key = api_key
        self.model_name = model_name

    async def generate_response(self, messages, temperature=0.7):
        base = (current_app.config.get("MODEL_URL") or "").rstrip("/")
        if not base or not self.model_name:
            raise ValueError("Model service is not configured")
        url = base + (
            "/chat/completions" if base.endswith("/v1") else "/v1/chat/completions"
        )
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with (
            aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(
                    total=current_app.config.get("CHAT_TIMEOUT_SECONDS", 45)
                )
            ) as session,
            session.post(
                url,
                headers=headers,
                json={
                    "model": self.model_name,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": current_app.config.get("MODEL_MAX_TOKENS", 1024),
                },
            ) as response,
        ):
            response.raise_for_status()
            data = await response.json()
        return data["choices"][0]["message"]["content"].strip()
