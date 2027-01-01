"""Remotive public Remote Jobs API adapter (site_id=169)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class RemotiveSource(BaseSource):
    site_id = 169
    site_name = "Remotive"
    docs_url = "https://remotive.com/api-documentation"
    required_env = ()
    cache_ttl_hours = 6

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("jobs", []) or []:
            url = item.get("url") or ""
            jtype_raw = (item.get("job_type") or "").lower()
            job_type = "full-time" if "full" in jtype_raw else ("contract" if "contract" in jtype_raw else None)
            listings.append(
                JobListing(
                    title=item.get("title") or "",
                    company=item.get("company_name") or "",
                    location=item.get("candidate_required_location") or "Worldwide",
                    remote_allowed_countries=[item["candidate_required_location"]] if item.get("candidate_required_location") else [],
                    url=url,
                    apply_url=url,
                    source_site="Remotive",
                    source_site_id=169,
                    source_url=url,
                    job_id=str(item.get("id")) if item.get("id") is not None else None,
                    posted_date=item.get("publication_date"),
                    work_mode="remote",
                    job_type=job_type,
                    snippet=(item.get("description") or "")[:300],
                    raw_description=item.get("description") or "",
                    attribution_html='Source: <a href="https://remotive.com">Remotive</a>',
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
        params = {"search": query, "limit": min(max_results, 50)}
        body = await self._cached_get("https://remotive.com/api/remote-jobs", client, gate, cache, params=params)
        return self.parse_payload(json.loads(body))
