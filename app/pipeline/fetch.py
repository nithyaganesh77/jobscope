"""Polite HTTP and Playwright page fetcher with SQLite caching and retry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings
from app.crawler.permission import BlockDetection, DomainPolitenessGate, detect_block
from app.storage.cache import HttpCache


SETTLE_MS = 8000


@dataclass
class FetchResult:
    url: str
    final_url: str
    status_code: int
    content_type: str
    body: str
    from_cache: bool = False
    blocked: Optional[BlockDetection] = None
    error: Optional[str] = None


class TransientFetchError(RuntimeError):
    """Retryable HTTP/network error."""


async def polite_fetch(
    url: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
    ttl_hours: Optional[int] = None,
    allow_playwright_fallback: bool = False,
) -> FetchResult:
    """Fetch a URL politely after checking cache, robots.txt, and rate limits."""
    cfg = get_settings()
    if cache is not None:
        cached = cache.get(url, ttl_hours=ttl_hours)
        if cached is not None:
            blk = detect_block(cached.status_code, cached.body, cached.url)
            return FetchResult(
                url=url,
                final_url=cached.url,
                status_code=cached.status_code,
                content_type=cached.content_type,
                body=cached.body,
                from_cache=True,
                blocked=blk if blk.blocked else None,
            )

    allowed, reason = await gate.is_allowed_by_robots(url, client)
    if not allowed:
        return FetchResult(
            url=url,
            final_url=url,
            status_code=0,
            content_type="",
            body="",
            blocked=BlockDetection(True, "blocked by robots.txt", reason),
            error=reason,
        )

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),  # initial + 2 retries
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type(TransientFetchError),
    )
    async def _do_get() -> httpx.Response:
        async with gate.global_sem:
            await gate.wait_turn(url)
            try:
                resp = await client.get(
                    url,
                    headers={"User-Agent": gate.user_agent},
                    timeout=cfg.HTTP_TIMEOUT_SECONDS,
                    follow_redirects=True,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise TransientFetchError(str(exc)) from exc
            if resp.status_code >= 500:
                raise TransientFetchError(f"HTTP {resp.status_code}")
            return resp

    try:
        resp = await _do_get()
    except Exception as exc:
        return FetchResult(
            url=url,
            final_url=url,
            status_code=0,
            content_type="",
            body="",
            error=str(exc),
        )

    body = resp.text
    ctype = resp.headers.get("content-type", "text/html")
    final_url = str(resp.url)
    blk = detect_block(resp.status_code, body, final_url)

    if not blk.blocked and allow_playwright_fallback and _looks_js_shell(body, ctype):
        pw_body = await _fetch_with_playwright(final_url, gate)
        if pw_body:
            body = pw_body
            blk = detect_block(200, body, final_url)

    if cache is not None and not blk.blocked and resp.status_code == 200:
        cache.set(url, resp.status_code, body, content_type=ctype, ttl_hours=ttl_hours, final_url=final_url)

    return FetchResult(
        url=url,
        final_url=final_url,
        status_code=resp.status_code,
        content_type=ctype,
        body=body,
        blocked=blk if blk.blocked else None,
    )


def _looks_js_shell(body: str, content_type: str) -> bool:
    if "html" not in content_type.lower():
        return False
    lower = (body or "").lower()
    if len(lower) < 1200 and ("<div id=\"root\"" in lower or "<div id=\"app\"" in lower or "__next" in lower):
        return True
    if "enable javascript" in lower and len(lower) < 4000:
        return True
    return False


async def open_page(page: Any, url: str) -> Any:
    """Load a page and give its scripts time to draw. Pages with constant background traffic never go idle, so that is not an error."""
    resp = await page.goto(url, wait_until="domcontentloaded", timeout=20000)
    await settle(page)
    return resp


async def settle(page: Any) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
    except Exception as exc:
        if type(exc).__name__ != "TimeoutError":
            raise


async def _fetch_with_playwright(url: str, gate: DomainPolitenessGate) -> str:
    """Render JS-heavy page via Playwright Chromium when allowed."""
    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(user_agent=gate.user_agent)
            page = await context.new_page()
            await open_page(page, url)
            html = await page.content()
            await browser.close()
            return html
    except Exception:
        return ""
