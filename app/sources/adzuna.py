"""Adzuna official Jobs API adapter (site_id=8)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache

_COUNTRY_CODES = {
    "india": "in",
    "united kingdom": "gb",
    "uk": "gb",
    "united states": "us",
    "usa": "us",
    "germany": "de",
    "australia": "au",
    "canada": "ca",
    "singapore": "sg",
    "france": "fr",
    "netherlands": "nl",
}


class AdzunaSource(BaseSource):
    site_id = 8
    site_name = "Adzuna"
    docs_url = "https://developer.adzuna.com/"
    required_env = ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")

    @staticmethod
    def parse_payload(payload: dict, country_code: str = "in") -> list[JobListing]:
        results = payload.get("results", []) or []
        listings: list[JobListing] = []
        for item in results:
            comp = (item.get("company") or {}).get("display_name", "") if isinstance(item.get("company"), dict) else ""
            loc = (item.get("location") or {}).get("display_name", "") if isinstance(item.get("location"), dict) else ""
            url = item.get("redirect_url") or ""
            contract = (item.get("contract_type") or "").lower()
            job_type = "contract" if "contract" in contract else ("full-time" if "permanent" in contract else None)
            listings.append(
                JobListing(
                    title=item.get("title") or "",
                    company=comp,
                    location=loc,
                    country=country_code.upper(),
                    url=url,
                    apply_url=url,
                    source_site="Adzuna",
                    source_site_id=8,
                    source_url=url,
                    job_id=str(item.get("id")) if item.get("id") is not None else None,
                    posted_date=item.get("created"),
                    job_type=job_type,
                    snippet=item.get("description") or "",
                    raw_description=item.get("description") or "",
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
        codes: list[str] = []
        for c in countries:
            code = _COUNTRY_CODES.get(c.strip().lower())
            if code and code not in codes:
                codes.append(code)
        if not codes:
            codes = ["in"]

        all_listings: list[JobListing] = []
        for code in codes[:2]:
            url = f"https://api.adzuna.com/v1/api/jobs/{code}/search/1"
            params = {
                "app_id": settings.ADZUNA_APP_ID,
                "app_key": settings.ADZUNA_APP_KEY,
                "what": query,
                "results_per_page": min(max_results, 20),
            }
            if location:
                params["where"] = location
            body = await self._cached_get(url, client, gate, cache, params=params)
            all_listings.extend(self.parse_payload(json.loads(body), country_code=code))
        return all_listings
