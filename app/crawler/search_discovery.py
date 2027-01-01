"""Search form discovery and SQLite site_profiles URL template persistence."""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import quote_plus, urlparse

from app.pipeline.fetch import settle
from app.storage.db import Database


RESULTS_MS = 2500


def build_url_from_template(template: str, query: str, location: str = "") -> str:
    return (
        template.replace("{q}", quote_plus(query or ""))
        .replace("{loc}", quote_plus(location or ""))
    )


def get_saved_search_url(db: Optional[Database], base_url: str, query: str, location: str = "") -> Optional[str]:
    if db is None:
        return None
    domain = urlparse(base_url).netloc.lower()
    prof = db.get_site_profile(domain)
    if prof and prof.get("search_url_template"):
        return build_url_from_template(prof["search_url_template"], query, location)
    return None


async def find_search_box(page: Any) -> Any:
    """The first visible search input, or None."""
    # Only boxes a person can see: hidden fields such as "__RequestVerificationToken" also contain a "q"
    q_selectors = [
        'input[name="q" i]',
        'input[name="query" i]',
        'input[name*="search" i]',
        'input[name*="keyword" i]',
        'input[placeholder*="job" i]',
        'input[placeholder*="role" i]',
        'input[placeholder*="search" i]',
        'input[type="search"]',
    ]
    for sel in q_selectors:
        box = page.locator(f"{sel}:visible").first
        if await box.count() > 0:
            return box
    return None


async def discover_and_submit_search(
    page: Any,
    base_url: str,
    query: str,
    location: str = "",
    db: Optional[Database] = None,
) -> Optional[str]:
    """Attempt to locate a search input, fill query (+ location), submit, and save template."""
    loc_selectors = [
        'input[name*="loc" i]',
        'input[name*="city" i]',
        'input[name*="where" i]',
        'input[placeholder*="location" i]',
        'input[placeholder*="city" i]',
    ]

    q_input = await find_search_box(page)
    if q_input is None:
        return None

    try:
        await q_input.fill(query)
        if location:
            for lsel in loc_selectors:
                l_el = page.locator(f"{lsel}:visible").first
                if await l_el.count() > 0:
                    await l_el.fill(location)
                    break
        before = page.url
        await q_input.press("Enter")
        try:
            await page.wait_for_url(lambda u: u != before, wait_until="domcontentloaded", timeout=6000)
        except Exception:
            pass  # results may be drawn on the same address
        # Sites that change the address by script fetch the results afterwards, when the page already counts as loaded
        await page.wait_for_timeout(RESULTS_MS)
        await settle(page)
    except Exception:
        return None

    result_url = page.url
    if query.lower() in result_url.lower() or quote_plus(query).lower() in result_url.lower():
        template = result_url.replace(quote_plus(query), "{q}").replace(query, "{q}")
        if location:
            template = template.replace(quote_plus(location), "{loc}").replace(location, "{loc}")
        if db is not None:
            domain = urlparse(base_url).netloc.lower()
            db.upsert_site_profile(domain, search_url_template=template)
        return template
    return None
