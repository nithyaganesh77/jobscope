"""Himalayas public remote jobs API adapter (site_id=173)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


def _iso_date(epoch: Any) -> Optional[str]:
    """The API gives dates as Unix seconds."""
    if not isinstance(epoch, (int, float)) or epoch <= 0:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


class HimalayasSource(BaseSource):
    site_id = 173
    site_name = "Himalayas"
    docs_url = "https://himalayas.app/api"
    required_env = ()
    cache_ttl_hours = 6

    @staticmethod
    def parse_payload(payload: dict) -> list[JobListing]:
        listings: list[JobListing] = []
        for item in payload.get("jobs", []) or []:
            restrictions = item.get("locationRestrictions") or []
            loc_names = [
                r.get("name") if isinstance(r, dict) else str(r)
                for r in restrictions
                if r
            ]
            loc = "Worldwide" if item.get("isWorldwide") else (", ".join(loc_names) or "Remote")
            app_link = item.get("applicationLink") or ""
            guid = item.get("guid") or ""
            url = guid if str(guid).startswith("http") else (app_link or "https://himalayas.app/jobs")
            emp = (item.get("employmentType") or "").lower()
            job_type = "full-time" if "full" in emp else ("contract" if "contract" in emp else ("internship" if "intern" in emp else None))

            listings.append(
                JobListing(
                    title=item.get("title") or "",
                    company=item.get("companyName") or "",
                    location=loc,
                    remote_allowed_countries=[] if item.get("isWorldwide") else [n for n in loc_names if n],
                    url=url,
                    apply_url=app_link or url,
                    source_site="Himalayas",
                    source_site_id=173,
                    source_url=url,
                    job_id=str(guid) if guid else None,
                    posted_date=_iso_date(item.get("pubDate")),
                    work_mode="remote",
                    job_type=job_type,
                    snippet=item.get("excerpt") or "",
                    raw_description=item.get("description") or item.get("excerpt") or "",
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
        params = {"q": query, "page": 1}
        try:
            body = await self._cached_get(
                "https://himalayas.app/jobs/api/search",
                client,
                gate,
                cache,
                params=params,
            )
        except httpx.HTTPStatusError:
            body = await self._cached_get(
                "https://himalayas.app/jobs/api",
                client,
                gate,
                cache,
                params={"limit": min(max_results, 20)},
            )
        return self.parse_payload(json.loads(body))
