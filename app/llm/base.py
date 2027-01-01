"""Base LLM provider abstraction, JSON helper, and provider selection with fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from typing import Any, Callable, Optional, Type, TypeVar

from pydantic import BaseModel

from app.config import Settings, get_settings

logger = logging.getLogger("jobscope.llm")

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


class LLMUnavailableError(RuntimeError):
    """Every configured provider failed. The message is safe to show to the user."""


def describe_llm_error(exc: BaseException) -> tuple[str, str]:
    """Classify an SDK error as 'rate' | 'quota' | 'config' | 'transient' | 'output', with a short plain reason."""
    text = str(exc)
    low = text.lower()
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(exc, json.JSONDecodeError):
        return "output", "returned text that was not valid JSON"
    if code == 429 or "429" in low or "resource_exhausted" in low or "rate limit" in low:
        if "perday" in low.replace("_", "").replace(" ", "") or "tokens per day" in low or "requests per day" in low:
            return "quota", "daily free limit reached"
        return "rate", "rate limited"
    if code in (401, 403) or "api key not valid" in low or "invalid api key" in low or "permission_denied" in low:
        return "config", "API key was rejected"
    if code == 404 or "decommissioned" in low or "no longer available" in low or "model_not_found" in low or "is not found" in low:
        return "config", "model is retired or unavailable"
    if code == 413 or "request too large" in low:
        return "output", "posting is too long for this model"
    if code == 400:
        return "output", "rejected the request"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "transient", "timed out"
    return "transient", f"request failed ({type(exc).__name__})"


def _retry_delay(exc: BaseException, attempt: int) -> float:
    m = re.search(r"(?:retry(?:delay)?[^0-9]{0,20}|try again in )(\d+(?:\.\d+)?)\s*(ms|s)?", str(exc), flags=re.IGNORECASE)
    if m:
        seconds = float(m.group(1)) / (1000 if (m.group(2) or "").lower() == "ms" else 1)
        return min(max(seconds, 1.0), 60.0)
    return min(5.0 * (2**attempt), 40.0)


class FallbackLLMProvider(LLMProvider):
    """Tries each provider in order, waits out rate limits, and reports why all of them failed."""

    max_rounds = 4
    disable_seconds = 600.0

    def __init__(self, primary: LLMProvider, secondary: Optional[LLMProvider] = None, timeout: float = 90.0):
        self.providers = [p for p in (primary, secondary) if p is not None]
        self.primary = primary
        self.secondary = secondary
        self.name = primary.name
        self.timeout = timeout
        self._disabled: dict[int, tuple[float, str]] = {}

    async def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Optional[Type[T]] = None,
    ) -> dict[str, Any]:
        reasons: dict[str, str] = {}
        for attempt in range(self.max_rounds):
            delays: list[float] = []
            for idx, provider in enumerate(self.providers):
                until, why = self._disabled.get(idx, (0.0, ""))
                if until > time.monotonic():
                    reasons[provider.name] = why
                    continue
                try:
                    return await asyncio.wait_for(
                        provider.generate_json(system_prompt, user_prompt, schema=schema), timeout=self.timeout
                    )
                except Exception as exc:
                    kind, reason = describe_llm_error(exc)
                    reasons[provider.name] = reason
                    logger.warning("%s: %s (%s)", provider.name, reason, kind)
                    if kind in ("config", "quota"):
                        self._disabled[idx] = (time.monotonic() + self.disable_seconds, reason)
                    elif kind in ("rate", "transient"):
                        delays.append(_retry_delay(exc, attempt))
            if not delays or attempt == self.max_rounds - 1:
                break
            await asyncio.sleep(min(delays))
        raise LLMUnavailableError("; ".join(f"{name.title()}: {why}" for name, why in reasons.items()) or "AI unavailable")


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
            return FallbackLLMProvider(groq_p, gemini_p, timeout=cfg.LLM_TIMEOUT_SECONDS)
        if gemini_p:
            return FallbackLLMProvider(gemini_p, timeout=cfg.LLM_TIMEOUT_SECONDS)
    else:
        if gemini_p:
            return FallbackLLMProvider(gemini_p, groq_p, timeout=cfg.LLM_TIMEOUT_SECONDS)
        if groq_p:
            return FallbackLLMProvider(groq_p, timeout=cfg.LLM_TIMEOUT_SECONDS)

    raise LLMConfigurationError(
        "No LLM API key configured. Set GEMINI_API_KEY or GROQ_API_KEY in your .env file."
    )
