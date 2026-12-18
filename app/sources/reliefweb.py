"""ReliefWeb v2 Jobs API adapter (site_id=192)."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class ReliefWebSource(BaseSource):
    site_id = 192
    site_name = "ReliefWeb"
    docs_url = "https://apidoc.reliefweb.int/"
    required_env = ("RELIEFWEB_APPNAME",)

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("data", []) or []:
            fields = item.get("fields") or {}
            sources = fields.get("source") or []
            company = sources[0].get("name", "") if sources and isinstance(sources[0], dict) else ""
            countries = fields.get("country") or []
            country_name = countries[0].get("name", "") if countries and isinstance(countries[0], dict) else ""
            url = fields.get("url") or f"https://reliefweb.int/job/{item.get('id', '')}"
            date_obj = fields.get("date") or {}
            body = fields.get("body") or fields.get("body-html") or ""
            listings.append(
                JobListing(
                    title=fields.get("title") or "",
                    company=company,
                    location=country_name or "International",
                    country=country_name or None,
                    url=url,
                    apply_url=fields.get("how_to_apply") or url,
                    source_site="ReliefWeb",
                    source_site_id=192,
                    source_url=item.get("href") or url,
                    job_id=str(item.get("id")) if item.get("id") is not None else None,
                    posted_date=date_obj.get("created"),
                    snippet=body[:300],
                    raw_description=body,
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
        url = f"https://api.reliefweb.int/v2/jobs?appname={settings.RELIEFWEB_APPNAME}"
        cache_key = f"https://api.reliefweb.int/v2/jobs?_q={query}&limit={max_results}"
        if cache is not None:
            cached = cache.get(cache_key, ttl_hours=self.cache_ttl_hours)
            if cached is not None and cached.status_code == 200:
                return self.parse_payload(json.loads(cached.body))

        async with gate.global_sem:
            await gate.wait_turn(url)
            resp = await client.post(
                url,
                headers={"User-Agent": gate.user_agent, "Content-Type": "application/json"},
                json={"query": {"value": query}, "limit": min(max_results, 20), "profile": "list"},
            )
            resp.raise_for_status()
            body = resp.text

        if cache is not None:
            cache.set(cache_key, 200, body, content_type="application/json", ttl_hours=self.cache_ttl_hours)
        return self.parse_payload(json.loads(body))
