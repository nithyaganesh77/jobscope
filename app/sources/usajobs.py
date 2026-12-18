"""USAJOBS official API adapter (site_id=35)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class USAJobsSource(BaseSource):
    site_id = 35
    site_name = "USAJOBS"
    docs_url = "https://developer.usajobs.gov/"
    required_env = ("USAJOBS_API_KEY", "USAJOBS_EMAIL")

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        items = (payload.get("SearchResult") or {}).get("SearchResultItems", []) or []
        listings: list[JobListing] = []
        for item in items:
            desc = item.get("MatchedObjectDescriptor") or {}
            url = desc.get("PositionURI") or ""
            apply_uris = desc.get("ApplyURI") or []
            apply_url = apply_uris[0] if apply_uris else url
            loc = desc.get("PositionLocationDisplay") or ""
            summary = ((desc.get("UserArea") or {}).get("Details") or {}).get("JobSummary") or ""
            listings.append(
                JobListing(
                    title=desc.get("PositionTitle") or "",
                    company=desc.get("OrganizationName") or "US Federal Government",
                    location=loc,
                    country="United States",
                    url=url,
                    apply_url=apply_url,
                    official_url=url,
                    verified_on_employer_site=True,
                    source_site="USAJOBS",
                    source_site_id=35,
                    source_url=url,
                    job_id=str(item.get("MatchedObjectId") or ""),
                    posted_date=desc.get("PublicationStartDate"),
                    snippet=summary[:300],
                    raw_description=summary,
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
        params = {"Keyword": query, "ResultsPerPage": min(max_results, 25)}
        if location:
            params["LocationName"] = location
        headers = {
            "Authorization-Key": settings.USAJOBS_API_KEY,
            "User-Agent": settings.USAJOBS_EMAIL,
            "Host": "data.usajobs.gov",
        }
        body = await self._cached_get(
            "https://data.usajobs.gov/api/search",
            client,
            gate,
            cache,
            params=params,
            headers=headers,
        )
        return self.parse_payload(json.loads(body))
