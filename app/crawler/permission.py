"""Runtime permission checking (robots.txt), politeness rate-limiting, and block detection."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import unquote, urlparse

import httpx

from app.config import get_settings


@dataclass
class BlockDetection:
    blocked: bool
    status: str = "ok"
    reason: str = ""


_CAPTCHA_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com",
    "attention required! | cloudflare",
    "just a moment...",
    "verify you are human",
    "g-recaptcha",
    "hcaptcha",
    "are you a robot",
    "bot detection",
    "ddos-guard",
    "perimeterx",
    "px-captcha",
    "enable cookies to continue",
)

_LOGIN_MARKERS = (
    "sign in to view",
    "log in to view",
    "login required",
    "sign in to continue",
    "create an account to view",
    "join now to see",
)


def _visible_text(body: str) -> str:
    stripped = re.sub(r"(?is)<(script|style|noscript|template)\b.*?</\1>", " ", body or "")
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", stripped)).strip()


# A challenge page shows almost nothing else. Ordinary job pages embed reCAPTCHA in their apply form.
_CHALLENGE_PAGE_MAX_TEXT = 1200


def detect_block(
    status_code: Optional[int],
    body: str = "",
    final_url: str = "",
) -> BlockDetection:
    """Detect HTTP auth/rate blocks, login walls, CAPTCHAs, or blocking cookie walls."""
    if status_code == 429:
        return BlockDetection(True, "rate limited", "HTTP 429 Too Many Requests")
    if status_code == 401:
        return BlockDetection(True, "login required", "HTTP 401 Unauthorized")
    if status_code == 403:
        lower_b = (body or "").lower()
        if any(m in lower_b for m in _CAPTCHA_MARKERS):
            return BlockDetection(True, "anti-bot challenge", "HTTP 403 anti-bot/CAPTCHA challenge")
        return BlockDetection(True, "anti-bot challenge", "HTTP 403 Forbidden")

    lower = (body or "").lower()
    url_lower = (final_url or "").lower()

    if any(m in lower for m in _CAPTCHA_MARKERS) and len(_visible_text(body)) < _CHALLENGE_PAGE_MAX_TEXT:
        return BlockDetection(True, "anti-bot challenge", "CAPTCHA / anti-bot verification page detected")

    if any(m in lower for m in _LOGIN_MARKERS) or "/login" in url_lower or "/signin" in url_lower:
        # Avoid false positives on normal pages that simply have a "Sign in" button in the navbar
        if len(lower) < 4000 or "job" not in lower or "/login" in url_lower or "/signin" in url_lower:
            return BlockDetection(True, "login required", "Login wall detected")

    return BlockDetection(False, "ok", "")


class RobotsRules:
    """robots.txt rules (RFC 9309), including the '*' and '$' wildcards that Python's own parser ignores."""

    def __init__(self, text: str = ""):
        self._groups: dict[str, list[tuple[bool, str]]] = {}
        agents: list[str] = []
        in_rules = False
        for raw in text.splitlines():
            key, sep, value = raw.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep:
                continue
            if key == "user-agent":
                if in_rules:
                    agents, in_rules = [], False
                agents.append(value.lower())
                self._groups.setdefault(value.lower(), [])
            elif key in ("allow", "disallow"):
                in_rules = True
                if value:
                    for agent in agents:
                        self._groups[agent].append((key == "allow", unquote(value)))

    def can_fetch(self, user_agent: str, url: str) -> bool:
        name = user_agent.split("/")[0].strip().lower()
        rules = self._groups.get(name, self._groups.get("*", []))
        parsed = urlparse(url)
        target = unquote((parsed.path or "/") + (f"?{parsed.query}" if parsed.query else ""))
        # The longest matching rule wins, and "allow" wins a tie
        hits = [(len(path), allow) for allow, path in rules if self._matches(path, target)]
        return max(hits)[1] if hits else True

    @staticmethod
    def _matches(path: str, target: str) -> bool:
        ends = path.endswith("$")
        pattern = ".*".join(re.escape(part) for part in path.removesuffix("$").split("*"))
        return re.match(pattern + ("$" if ends else ""), target, flags=re.DOTALL) is not None


class DomainPolitenessGate:
    """Coordinates robots.txt checks, global concurrency, and per-domain delays."""

    def __init__(
        self,
        user_agent: Optional[str] = None,
        global_concurrency: int = 6,
        domain_delay_seconds: float = 2.0,
    ):
        cfg = get_settings()
        self.user_agent = user_agent or cfg.USER_AGENT
        self.global_sem = asyncio.Semaphore(global_concurrency)
        self.domain_delay_seconds = domain_delay_seconds
        self._domain_locks: dict[str, asyncio.Lock] = {}
        self._last_request_ts: dict[str, float] = {}
        self._robots_cache: dict[str, Optional[RobotsRules]] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}

    def _get_domain_lock(self, domain: str) -> asyncio.Lock:
        if domain not in self._domain_locks:
            self._domain_locks[domain] = asyncio.Lock()
        return self._domain_locks[domain]

    async def is_allowed_by_robots(
        self,
        url: str,
        client: httpx.AsyncClient,
    ) -> tuple[bool, str]:
        """Fetch and evaluate robots.txt for the exact URL path. Returns (allowed, reason)."""
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False, "invalid URL"
        origin = f"{parsed.scheme}://{parsed.netloc}"
        robots_url = f"{origin}/robots.txt"

        async with self._robots_locks.setdefault(origin, asyncio.Lock()):
            if origin not in self._robots_cache:
                parser: Optional[RobotsRules] = RobotsRules()
                try:
                    resp = await client.get(
                        robots_url,
                        headers={"User-Agent": self.user_agent},
                        timeout=10.0,
                        follow_redirects=True,
                    )
                    if resp.status_code == 200:
                        parser = RobotsRules(resp.text)
                    elif resp.status_code in (401, 403):
                        # Treat forbidden robots.txt conservatively as disallowed? Usually 404 = allow all; 403 on robots.txt = block
                        parser = None
                except Exception:
                    # Network timeout on robots.txt -> assume allowed unless target itself fails
                    pass
                self._robots_cache[origin] = parser

            cached_parser = self._robots_cache[origin]

        if cached_parser is None:
            return False, "blocked by robots.txt (robots.txt returned 401/403)"
        allowed = cached_parser.can_fetch(self.user_agent, url)
        if not allowed:
            return False, "blocked by robots.txt"
        return True, "allowed"

    async def wait_turn(self, url: str) -> None:
        """Enforce max 1 concurrent + domain_delay_seconds between requests per domain."""
        domain = urlparse(url).netloc.lower()
        lock = self._get_domain_lock(domain)
        async with lock:
            last = self._last_request_ts.get(domain)
            if last is not None:
                elapsed = time.monotonic() - last
                wait_for = self.domain_delay_seconds - elapsed
                if wait_for > 0:
                    await asyncio.sleep(wait_for)
            self._last_request_ts[domain] = time.monotonic()
