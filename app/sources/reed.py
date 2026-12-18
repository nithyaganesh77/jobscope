"""Reed UK Jobseeker API adapter (site_id=44)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class ReedSource(BaseSource):
    site_id = 44
    site_name = "Reed"
    docs_url = "https://www.reed.co.uk/developers/jobseeker"
    required_env = ("REED_API_KEY",)

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("results", []) or []:
            url = item.get("jobUrl") or ""
            listings.append(
                JobListing(
                    title=item.get("jobTitle") or "",
                    company=item.get("employerName") or "",
                    location=item.get("locationName") or "United Kingdom",
                    country="United Kingdom",
                    url=url,
                    apply_url=url,
                    source_site="Reed",
                    source_site_id=44,
                    source_url=url,
                    job_id=str(item.get("jobId")) if item.get("jobId") is not None else None,
                    posted_date=item.get("date"),
                    snippet=item.get("jobDescription") or "",
                    raw_description=item.get("jobDescription") or "",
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
        params = {"keywords": query, "resultsToTake": min(max_results, 25)}
        if location:
            params["locationName"] = location
        body = await self._cached_get(
            "https://www.reed.co.uk/api/1.0/search",
            client,
            gate,
            cache,
            params=params,
            auth=(settings.REED_API_KEY, ""),
        )
        return self.parse_payload(json.loads(body))
