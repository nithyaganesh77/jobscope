"""Base LLM provider abstraction, JSON helper, and provider selection with fallback."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any, Callable, Optional, Type, TypeVar

from pydantic import BaseModel

from app.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)


class LLMConfigurationError(RuntimeError):
    """Raised when neither Gemini nor Groq API key is configured."""


def strip_json_fences(text: str) -> str:
    """Remove markdown ```json code fences if present."""
    cleaned = (text or "").strip()
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return cleaned


class LLMProvider(ABC):
    """Abstract interface for JSON-structured LLM calls."""

    name: str = "base"

    @abstractmethod
    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        """Generate a JSON object parsed into a dict."""


class FakeLLMProvider(LLMProvider):
    """Deterministic fake LLM provider for offline tests."""

    name = "fake"

    def __init__(
        self,
        responses: Optional[list[str | dict[str, Any]]] = None,
        handler: Optional[Callable[[str, str], str | dict[str, Any]]] = None,
    ):
        self._responses = list(responses or [])
        self._handler = handler
        self.calls: list[tuple[str, str]] = []

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        self.calls.append((system_prompt, user_prompt))
        if self._handler is not None:
            raw = self._handler(system_prompt, user_prompt)
        elif self._responses:
            raw = self._responses.pop(0)
        else:
            raw = {}
        if isinstance(raw, dict):
            return raw
        return json.loads(strip_json_fences(raw))


class FallbackLLMProvider(LLMProvider):
    """Calls primary provider and falls back to secondary on runtime API failure."""

    def __init__(self, primary: LLMProvider, secondary: Optional[LLMProvider] = None):
        self.primary = primary
        self.secondary = secondary
        self.name = primary.name

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        try:
            return await self.primary.generate_json(system_prompt, user_prompt, schema=schema)
        except Exception:
            if self.secondary is not None:
                return await self.secondary.generate_json(system_prompt, user_prompt, schema=schema)
            raise


def get_llm_provider(settings: Optional[Settings] = None) -> LLMProvider:
    """Return configured Gemini or Groq provider, falling back if one key is missing or fails."""
    cfg = settings or get_settings()
    preferred = (cfg.LLM_PROVIDER or "gemini").strip().lower()
    has_gemini = bool((cfg.GEMINI_API_KEY or "").strip())
    has_groq = bool((cfg.GROQ_API_KEY or "").strip())

    gemini_p = None
    groq_p = None
    if has_gemini:
        from app.llm.gemini import GeminiProvider

        gemini_p = GeminiProvider(api_key=cfg.GEMINI_API_KEY.strip(), model=cfg.LLM_MODEL)
    if has_groq:
        from app.llm.groq import GroqProvider

        groq_p = GroqProvider(api_key=cfg.GROQ_API_KEY.strip(), model=cfg.GROQ_MODEL)

    if preferred == "groq":
        if groq_p:
            return FallbackLLMProvider(groq_p, gemini_p)
        if gemini_p:
            return gemini_p
    else:
        if gemini_p:
            return FallbackLLMProvider(gemini_p, groq_p)
        if groq_p:
            return groq_p

    raise LLMConfigurationError(
        "No LLM API key configured. Set GEMINI_API_KEY or GROQ_API_KEY in your .env file."
    )
