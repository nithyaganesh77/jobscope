"""Generic Playwright crawler for 'auto' sites and unknown company career pages."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

import httpx

from app.ats.detect import detect_ats, fetch_ats_jobs
from app.crawler.link_classifier import CandidateLink, classify_job_links, extract_candidate_links
from app.crawler.permission import DomainPolitenessGate, detect_block
from app.crawler.search_discovery import discover_and_submit_search, get_saved_search_url
from app.llm.base import LLMProvider
from app.models.job import JobListing
from app.pipeline.clean import detect_page_language
from app.storage.cache import HttpCache
from app.storage.db import Database


@dataclass
class CrawlResult:
    listings: list[JobListing] = field(default_factory=list)
    status: str = "ok"
    error: Optional[str] = None
    detected_lang: str = "en"


async def crawl_generic_site(
    url: str,
    site_name: str,
    query: str,
    location: str = "",
    site_id: Optional[int] = None,
    max_pages: int = 3,
    client: Optional[httpx.AsyncClient] = None,
    gate: Optional[DomainPolitenessGate] = None,
    cache: Optional[HttpCache] = None,
    db: Optional[Database] = None,
    llm: Optional[LLMProvider] = None,
    is_employer_site: bool = False,
) -> CrawlResult:
    """Politely crawl an 'auto' job site or unknown company careers page."""
    politeness = gate or DomainPolitenessGate()
    owns_client = client is None
    http_client = client or httpx.AsyncClient(timeout=20.0)

    try:
        saved_url = get_saved_search_url(db, url, query, location)
        target_url = saved_url or url

        allowed, reason = await politeness.is_allowed_by_robots(target_url, http_client)
        if not allowed:
            return CrawlResult(status="blocked by robots.txt", error=reason)

        # Quick static pre-check or Playwright render
        ats_direct = detect_ats(target_url)
        if ats_direct is not None:
            ats_jobs = await fetch_ats_jobs(ats_direct, http_client, politeness, cache=cache, query=query)
            return CrawlResult(listings=ats_jobs, status="ok")

        html = ""
        final_url = target_url
        all_links: list[CandidateLink] = []

        try:
            from playwright.async_api import async_playwright

            async with politeness.global_sem:
                await politeness.wait_turn(target_url)
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(headless=True)
                    context = await browser.new_context(user_agent=politeness.user_agent)
                    page = await context.new_page()
                    resp = await page.goto(target_url, wait_until="networkidle", timeout=20000)
                    status_code = resp.status if resp else 200
                    final_url = page.url
                    html = await page.content()

                    blk = detect_block(status_code, html, final_url)
                    if blk.blocked:
                        await browser.close()
                        return CrawlResult(status=blk.status, error=blk.reason)

                    # Check embedded ATS after JS render
                    embedded_ats = detect_ats(final_url, html)
                    if embedded_ats is not None:
                        await browser.close()
                        ats_jobs = await fetch_ats_jobs(embedded_ats, http_client, politeness, cache=cache, query=query)
                        return CrawlResult(listings=ats_jobs, status="ok")

                    if not saved_url and query:
                        await discover_and_submit_search(page, target_url, query, location, db=db)
                        final_url = page.url
                        html = await page.content()

                    all_links.extend(extract_candidate_links(html, final_url))

                    # Auto-scroll + Load more / Next pagination up to max_pages
                    for _ in range(max(0, max_pages - 1)):
                        try:
                            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                            await page.wait_for_timeout(600)
                            clicked = False
                            for btn_text in ("Load more", "Show more", "Next", "More jobs"):
                                btn = page.get_by_role("button", name=btn_text)
                                if await btn.count() > 0:
                                    await btn.first.click()
                                    await page.wait_for_load_state("networkidle", timeout=5000)
                                    clicked = True
                                    break
                            if not clicked:
                                next_link = page.locator('a:has-text("Next")').first
                                if await next_link.count() > 0:
                                    await next_link.click()
                                    await page.wait_for_load_state("networkidle", timeout=5000)
                            page_html = await page.content()
                            all_links.extend(extract_candidate_links(page_html, page.url))
                        except Exception:
                            break

                    await browser.close()
        except Exception as pw_exc:
            # Fallback to static HTTPX fetch if Playwright fails in a headless-restricted environment
            async with politeness.global_sem:
                await politeness.wait_turn(target_url)
                r = await http_client.get(target_url, headers={"User-Agent": politeness.user_agent}, follow_redirects=True)
                final_url = str(r.url)
                html = r.text
                blk = detect_block(r.status_code, html, final_url)
                if blk.blocked:
                    return CrawlResult(status=blk.status, error=blk.reason)
                embedded_ats = detect_ats(final_url, html)
                if embedded_ats is not None:
                    ats_jobs = await fetch_ats_jobs(embedded_ats, http_client, politeness, cache=cache, query=query)
                    return CrawlResult(listings=ats_jobs, status="ok")
                all_links = extract_candidate_links(html, final_url)
                if not all_links and pw_exc:
                    return CrawlResult(status="error", error=str(pw_exc))

        lang = detect_page_language(html)
        if db is not None:
            db.upsert_site_profile(urlparse(final_url).netloc.lower(), detected_lang=lang)

        # Deduplicate links by URL
        unique_links: list[CandidateLink] = []
        seen_urls: set[str] = set()
        for lk in all_links:
            if lk.url not in seen_urls:
                seen_urls.add(lk.url)
                unique_links.append(lk)

        job_links = await classify_job_links(unique_links, llm=llm)
        listings: list[JobListing] = []
        for lk in job_links:
            listings.append(
                JobListing(
                    title=lk.text,
                    company=site_name if is_employer_site else "",
                    location="",
                    url=lk.url,
                    apply_url=lk.url,
                    official_url=lk.url if is_employer_site else None,
                    verified_on_employer_site=is_employer_site,
                    source_site=site_name,
                    source_site_id=site_id,
                    source_url=lk.url,
                    language=lang,
                )
            )
        return CrawlResult(listings=listings, status="ok", detected_lang=lang)
    finally:
        if owns_client:
            await http_client.aclose()
