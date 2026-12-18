"""Follow aggregator links to the official employer/ATS posting when permitted."""

from __future__ import annotations

from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.ats.detect import detect_ats
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import FetchResult, polite_fetch
from app.storage.cache import HttpCache

_AGGREGATOR_DOMAINS = (
    "adzuna.",
    "jooble.",
    "careerjet.",
    "remoteok.com",
    "remotive.com",
    "weworkremotely.com",
    "workingnomads.com",
    "himalayas.app",
    "reliefweb.int",
    "talent.com",
    "whatjobs.com",
    "reed.co.uk",
)


def _is_aggregator_url(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(agg in host for agg in _AGGREGATOR_DOMAINS)


def _find_outbound_employer_link(html: str, base_url: str) -> Optional[str]:
    soup = BeautifulSoup(html or "", "lxml")
    base_host = urlparse(base_url).netloc.lower()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        abs_url = urljoin(base_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        host = parsed.netloc.lower()
        if not host or host == base_host or _is_aggregator_url(abs_url):
            continue
        text = a.get_text(" ", strip=True).lower()
        if detect_ats(abs_url) or any(w in text for w in ("apply", "company site", "original", "employer", "careers")):
            return abs_url
    return None


async def follow_to_official_posting(
    listing: JobListing,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> tuple[JobListing, str]:
    """Fetch listing page and follow outbound employer/ATS link if permitted.

    Returns (updated_listing, raw_content_for_extraction).
    """
    target_url = listing.apply_url or listing.url
    if not target_url:
        return listing, listing.raw_description or listing.snippet or ""

    # If listing already comes from an ATS or direct employer site and has rich text, still optionally fetch HTML
    if listing.verified_on_employer_site and listing.raw_description and len(listing.raw_description) > 250:
        return listing, listing.raw_description

    res: FetchResult = await polite_fetch(
        target_url,
        client,
        gate,
        cache=cache,
        allow_playwright_fallback=True,
    )

    if res.blocked or res.status_code != 200 or not res.body:
        # Fall back to whatever raw description the API/RSS gave us
        return listing, listing.raw_description or listing.snippet or ""

    final_url = res.final_url or target_url

    # Check if redirected off aggregator onto an employer domain or ATS
    if not _is_aggregator_url(final_url) or detect_ats(final_url, res.body):
        updated = listing.model_copy(
            update={
                "official_url": final_url,
                "verified_on_employer_site": True,
                "apply_url": final_url,
            }
        )
        return updated, res.body

    # Look for outbound employer link on the aggregator page
    outbound = _find_outbound_employer_link(res.body, final_url)
    if outbound:
        out_res = await polite_fetch(outbound, client, gate, cache=cache, allow_playwright_fallback=True)
        if not out_res.blocked and out_res.status_code == 200 and out_res.body:
            off_url = out_res.final_url or outbound
            updated = listing.model_copy(
                update={
                    "official_url": off_url,
                    "verified_on_employer_site": not _is_aggregator_url(off_url),
                    "apply_url": off_url,
                }
            )
            return updated, out_res.body

    # Stayed on aggregator
    return listing, res.body if len(res.body) > len(listing.raw_description or "") else (listing.raw_description or res.body)
