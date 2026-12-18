"""Google Gemini LLM provider implementation."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional, Type, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from app.llm.base import LLMProvider, strip_json_fences

T = TypeVar("T", bound=BaseModel)


class GeminiProvider(LLMProvider):
    """Google Gemini structured JSON provider using google-genai."""

    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self.api_key = api_key
        self.model = model
        self._client = genai.Client(api_key=api_key)

    def _call_sync(self, system_prompt: str, user_prompt: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.0,
            response_mime_type="application/json",
        )
        response = self._client.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config=config,
        )
        return response.text or "{}"

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        raw_text = await asyncio.to_thread(self._call_sync, system_prompt, user_prompt)
        return json.loads(strip_json_fences(raw_text))
