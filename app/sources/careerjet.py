"""Careerjet Partner API v4 adapter (site_id=5)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache

_LOCALE_MAP = {
    "india": "en_IN",
    "united states": "en_US",
    "united kingdom": "en_GB",
    "germany": "de_DE",
    "france": "fr_FR",
    "canada": "en_CA",
    "australia": "en_AU",
    "singapore": "en_SG",
}


class CareerjetSource(BaseSource):
    site_id = 5
    site_name = "Careerjet"
    docs_url = "https://www.careerjet.com/partners/api/"
    required_env = ("CAREERJET_AFFID",)

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("jobs", []) or []:
            url = item.get("url") or ""
            listings.append(
                JobListing(
                    title=item.get("title") or "",
                    company=item.get("company") or "",
                    location=item.get("locations") or "",
                    url=url,
                    apply_url=url,
                    source_site="Careerjet",
                    source_site_id=5,
                    source_url=url,
                    posted_date=item.get("date"),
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
        locale = "en_IN"
        for c in countries:
            mapped = _LOCALE_MAP.get(c.strip().lower())
            if mapped:
                locale = mapped
                break
        url = "https://search.api.careerjet.net/v4/query"
        params = {
            "keywords": query,
            "location": location or "",
            "locale_code": locale,
            "affid": settings.CAREERJET_AFFID,
            "page_size": min(max_results, 20),
            "user_ip": "127.0.0.1",
            "user_agent": gate.user_agent,
        }
        headers = {"Referer": "https://jobscope.local/"}
        body = await self._cached_get(
            url,
            client,
            gate,
            cache,
            params=params,
            headers=headers,
            auth=(settings.CAREERJET_AFFID, ""),
        )
        return self.parse_payload(json.loads(body))
