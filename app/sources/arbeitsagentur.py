"""Bundesagentur für Arbeit Jobsuche API adapter (site_id=60)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class ArbeitsagenturSource(BaseSource):
    site_id = 60
    site_name = "Federal Employment Agency"
    docs_url = "https://jobsuche.api.bund.dev/"
    required_env = ()

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("stellenangebote", []) or []:
            refnr = item.get("refnr") or ""
            loc_obj = item.get("arbeitsort") or {}
            loc_parts = [p for p in (loc_obj.get("ort"), loc_obj.get("region"), loc_obj.get("land")) if p]
            url = item.get("externeUrl") or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
            listings.append(
                JobListing(
                    title=item.get("titel") or item.get("beruf") or "",
                    company=item.get("arbeitgeber") or "",
                    location=", ".join(loc_parts) or "Germany",
                    country="Germany",
                    url=url,
                    apply_url=url,
                    source_site="Federal Employment Agency",
                    source_site_id=60,
                    source_url=url,
                    job_id=refnr or None,
                    posted_date=item.get("aktuelleVeroeffentlichungsdatum"),
                    language="de",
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
        headers = {"X-API-Key": "jobboerse-jobsuche"}
        params = {"was": query, "page": 1, "size": min(max_results, 25)}
        if location:
            params["wo"] = location
        try:
            body = await self._cached_get(
                "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs",
                client,
                gate,
                cache,
                params=params,
                headers=headers,
            )
        except httpx.HTTPStatusError:
            body = await self._cached_get(
                "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs",
                client,
                gate,
                cache,
                params=params,
                headers=headers,
            )
        return self.parse_payload(json.loads(body))
