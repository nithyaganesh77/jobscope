"""NAV Norway public job vacancy feed (pam-stilling-feed) adapter (site_id=77)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class NavNoSource(BaseSource):
    site_id = 77
    site_name = "NAV"
    docs_url = "https://navikt.github.io/pam-stilling-feed/"
    required_env = ()

    @staticmethod
    def parse_payload(payload: dict, query: str = "") -> list[JobListing]:
        items = payload.get("content", []) or payload.get("ads", []) or []
        q_tokens = [t.strip().lower() for t in (query or "").split() if t.strip()]
        listings: list[JobListing] = []
        for item in items:
            title = item.get("title") or ""
            desc = item.get("description") or ""
            haystack = f"{title} {desc}".lower()
            if q_tokens and not any(tok in haystack for tok in q_tokens):
                continue
            emp = item.get("employer") or {}
            locs = item.get("workLocations") or []
            loc_str = "Norway"
            if locs and isinstance(locs, list) and isinstance(locs[0], dict):
                loc_str = locs[0].get("city") or locs[0].get("municipal") or locs[0].get("country") or "Norway"
            uuid = item.get("uuid") or ""
            url = item.get("link") or f"https://arbeidsplassen.nav.no/stillinger/stilling/{uuid}"
            listings.append(
                JobListing(
                    title=title,
                    company=emp.get("name") or "",
                    location=loc_str,
                    country="Norway",
                    url=url,
                    apply_url=url,
                    source_site="NAV",
                    source_site_id=77,
                    source_url=url,
                    job_id=uuid or None,
                    posted_date=item.get("published"),
                    snippet=desc[:300],
                    raw_description=desc,
                    language="no",
                )
            )
        return listings

    async def _search(
        self,
        query: str,
        location: str,
        countries: list[str],
        client: httpx.AsyncClient,
        gate: DomainPolitenessGate,
        cache: Optional[HttpCache],
        settings: Settings,
        max_results: int,
    ) -> list[JobListing]:
        token = (await self._cached_get("https://pam-stilling-feed.nav.no/api/publicToken", client, gate, cache)).strip().strip('"')
        body = await self._cached_get(
            "https://pam-stilling-feed.nav.no/api/v1/feed",
            client,
            gate,
            cache,
            params={"size": min(max_results, 50)},
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        return self.parse_payload(json.loads(body), query=query)
