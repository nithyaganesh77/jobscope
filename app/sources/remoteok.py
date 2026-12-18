"""Remote OK public JSON API adapter (site_id=167)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class RemoteOKSource(BaseSource):
    site_id = 167
    site_name = "Remote OK"
    docs_url = "https://remoteok.com/api"
    required_env = ()
    cache_ttl_hours = 6

    @staticmethod
    def parse_payload(payload: list[dict], query: str = "") -> list[JobListing]:
        listings: list[JobListing] = []
        q_tokens = [t.strip().lower() for t in (query or "").split() if t.strip()]
        for item in payload or []:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            title = item.get("position") or ""
            tags = " ".join(item.get("tags") or [])
            desc = item.get("description") or ""
            haystack = f"{title} {tags} {desc}".lower()
            if q_tokens and not any(tok in haystack for tok in q_tokens):
                continue
            url = item.get("url") or f"https://remoteok.com/remote-jobs/{item.get('id', '')}"
            apply_url = item.get("apply_url") or url
            listings.append(
                JobListing(
                    title=title,
                    company=item.get("company") or "",
                    location=item.get("location") or "Remote",
                    url=url,
                    apply_url=apply_url,
                    source_site="Remote OK",
                    source_site_id=167,
                    source_url=url,
                    job_id=str(item.get("id")) if item.get("id") is not None else None,
                    posted_date=item.get("date"),
                    work_mode="remote",
                    snippet=desc[:300],
                    raw_description=desc,
                    attribution_html='Source: <a href="https://remoteok.com">Remote OK</a>',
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
        body = await self._cached_get("https://remoteok.com/api", client, gate, cache)
        return self.parse_payload(json.loads(body), query=query)
