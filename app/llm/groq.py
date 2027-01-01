"""Groq LLM provider fallback implementation."""

from __future__ import annotations

import json
from typing import Any, Optional, Type, TypeVar

from groq import AsyncGroq
from pydantic import BaseModel

from app.llm.base import LLMProvider, strip_json_fences

T = TypeVar("T", bound=BaseModel)


class GroqProvider(LLMProvider):
    """Groq structured JSON provider."""

    name = "groq"

    def __init__(self, api_key: str, model: str = "openai/gpt-oss-120b"):
        self.api_key = api_key
        self.model = model
        self._client = AsyncGroq(api_key=api_key, max_retries=0)  # FallbackLLMProvider does the waiting

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        resp = await self._client.chat.completions.create(
            model=self.model,
            temperature=0.0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = resp.choices[0].message.content or "{}"
        return json.loads(strip_json_fences(content))
