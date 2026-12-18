"""Working Nomads public JSON feed adapter (site_id=172)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class WorkingNomadsSource(BaseSource):
    site_id = 172
    site_name = "Working Nomads"
    docs_url = "https://www.workingnomads.com/api/exposed_jobs/"
    required_env = ()
    cache_ttl_hours = 6

    @staticmethod
    def parse_payload(payload: list[dict], query: str = "") -> list[JobListing]:
        q_tokens = [t.strip().lower() for t in (query or "").split() if t.strip()]
        listings: list[JobListing] = []
        for item in payload or []:
            title = item.get("title") or ""
            desc = item.get("description") or ""
            tags = item.get("tags") or ""
            haystack = f"{title} {tags} {desc}".lower()
            if q_tokens and not any(tok in haystack for tok in q_tokens):
                continue
            url = item.get("url") or ""
            listings.append(
                JobListing(
                    title=title,
                    company=item.get("company_name") or item.get("company") or "",
                    location=item.get("location") or "Remote",
                    url=url,
                    apply_url=url,
                    source_site="Working Nomads",
                    source_site_id=172,
                    source_url=url,
                    posted_date=item.get("pub_date") or item.get("publishedAt"),
                    work_mode="remote",
                    snippet=desc[:300],
                    raw_description=desc,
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
        body = await self._cached_get(
            "https://www.workingnomads.com/api/exposed_jobs/",
            client,
            gate,
            cache,
        )
        return self.parse_payload(json.loads(body), query=query)
