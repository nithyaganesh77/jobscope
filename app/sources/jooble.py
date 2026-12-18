"""Jooble official REST API adapter (site_id=6)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class JoobleSource(BaseSource):
    site_id = 6
    site_name = "Jooble"
    docs_url = "https://jooble.org/api/about"
    required_env = ("JOOBLE_API_KEY",)

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("jobs", []) or []:
            url = item.get("link") or ""
            listings.append(
                JobListing(
                    title=item.get("title") or "",
                    company=item.get("company") or "",
                    location=item.get("location") or "",
                    url=url,
                    apply_url=url,
                    source_site="Jooble",
                    source_site_id=6,
                    source_url=url,
                    job_id=str(item.get("id")) if item.get("id") is not None else None,
                    posted_date=item.get("updated"),
                    snippet=item.get("snippet") or "",
                    raw_description=item.get("snippet") or "",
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
        url = f"https://jooble.org/api/{settings.JOOBLE_API_KEY}"
        cache_key = f"https://jooble.org/api/_cached?q={query}&loc={location}"
        if cache is not None:
            cached = cache.get(cache_key, ttl_hours=self.cache_ttl_hours)
            if cached is not None and cached.status_code == 200:
                return self.parse_payload(json.loads(cached.body))

        async with gate.global_sem:
            await gate.wait_turn(url)
            resp = await client.post(
                url,
                headers={"User-Agent": gate.user_agent, "Content-Type": "application/json"},
                json={"keywords": query, "location": location or "", "page": "1"},
            )
            resp.raise_for_status()
            body = resp.text

        if cache is not None:
            cache.set(cache_key, 200, body, content_type="application/json", ttl_hours=self.cache_ttl_hours)
        return self.parse_payload(json.loads(body))
