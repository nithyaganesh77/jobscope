"""Tests for robots.txt permission checks, block/CAPTCHA detection, and manual guard."""

from pathlib import Path

import httpx
import pytest
import respx

from app.crawler.permission import DomainPolitenessGate, detect_block
from app.pipeline.fetch import polite_fetch

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_robots_disallow_blocks_without_fetching():
    robots_txt = (FIXTURES / "robots_disallow.txt").read_text(encoding="utf-8")
    gate = DomainPolitenessGate(domain_delay_seconds=0.0)

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://example.com/robots.txt").mock(return_value=httpx.Response(200, text=robots_txt))
        job_route = mock.get("https://example.com/jobs/ai-engineer").mock(
            return_value=httpx.Response(200, text="should not fetch")
        )

        async with httpx.AsyncClient() as client:
            res = await polite_fetch("https://example.com/jobs/ai-engineer", client, gate)

    assert res.blocked is not None
    assert res.blocked.status == "blocked by robots.txt"
    assert not job_route.called


def test_detect_block_403_and_captcha():
    captcha_html = (FIXTURES / "captcha_page.html").read_text(encoding="utf-8")
    blk_403 = detect_block(403, "Forbidden", "https://example.com/jobs")
    assert blk_403.blocked
    assert blk_403.status == "anti-bot challenge"

    blk_captcha = detect_block(200, captcha_html, "https://example.com/jobs")
    assert blk_captcha.blocked
    assert blk_captcha.status == "anti-bot challenge"

    blk_429 = detect_block(429, "Too many requests", "https://example.com/jobs")
    assert blk_429.blocked
    assert blk_429.status == "rate limited"

    blk_401 = detect_block(401, "Unauthorized", "https://example.com/jobs")
    assert blk_401.blocked
    assert blk_401.status == "login required"
