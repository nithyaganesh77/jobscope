"""JobTech Dev JobSearch API adapter for Arbetsförmedlingen Sweden (site_id=75)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class JobTechSESource(BaseSource):
    site_id = 75
    site_name = "Arbetsformedlingen"
    docs_url = "https://jobsearch.api.jobtechdev.se/"
    required_env = ()

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for hit in payload.get("hits", []) or []:
            emp = hit.get("employer") or {}
            addr = hit.get("workplace_address") or {}
            apply_data = hit.get("apply_data") or {}
            desc_obj = hit.get("description") or {}
            jid = str(hit.get("id") or "")
            url = hit.get("webpage_url") or apply_data.get("url") or f"https://arbetsformedlingen.se/platsbanken/annonser/{jid}"
            loc_parts = [p for p in (addr.get("city"), addr.get("country") or "Sweden") if p]
            desc = desc_obj.get("text_formatted") or desc_obj.get("text") or ""
            listings.append(
                JobListing(
                    title=hit.get("headline") or "",
                    company=emp.get("name") or "",
                    location=", ".join(loc_parts),
                    country="Sweden",
                    url=url,
                    apply_url=apply_data.get("url") or url,
                    source_site="Arbetsformedlingen",
                    source_site_id=75,
                    source_url=url,
                    job_id=jid or None,
                    posted_date=hit.get("publication_date"),
                    work_mode="remote" if hit.get("remote_work") else None,
                    snippet=desc[:300],
                    raw_description=desc,
                    language="sv",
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
        q_str = f"{query} {location}".strip()
        body = await self._cached_get(
            "https://jobsearch.api.jobtechdev.se/search",
            client,
            gate,
            cache,
            params={"q": q_str, "limit": min(max_results, 25), "offset": 0},
            headers={"Accept": "application/json"},
        )
        return self.parse_payload(json.loads(body))
