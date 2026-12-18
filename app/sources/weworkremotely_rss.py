"""We Work Remotely RSS adapter (site_id=168)."""

from __future__ import annotations

from typing import Optional

import feedparser
import httpx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.sources.base import BaseSource
from app.storage.cache import HttpCache


class WeWorkRemotelyRSSSource(BaseSource):
    site_id = 168
    site_name = "We Work Remotely"
    docs_url = "https://weworkremotely.com/remote-job-rss-feed"
    required_env = ()
    cache_ttl_hours = 6

    @staticmethod
    def parse_rss(rss_text: str, query: str = "") -> list[JobListing]:
        feed = feedparser.parse(rss_text)
        q_tokens = [t.strip().lower() for t in (query or "").split() if t.strip()]
        listings: list[JobListing] = []
        for entry in feed.entries:
            raw_title = entry.get("title", "")
            # WWR titles often look like "Company: Role Title"
            if ":" in raw_title:
                company, title = [p.strip() for p in raw_title.split(":", 1)]
            else:
                company, title = "", raw_title.strip()
            desc = entry.get("summary") or entry.get("description") or ""
            haystack = f"{title} {desc}".lower()
            if q_tokens and not any(tok in haystack for tok in q_tokens):
                continue
            url = entry.get("link") or ""
            listings.append(
                JobListing(
                    title=title,
                    company=company,
                    location=entry.get("region") or "Remote",
                    url=url,
                    apply_url=url,
                    source_site="We Work Remotely",
                    source_site_id=168,
                    source_url=url,
                    job_id=entry.get("id") or url,
                    posted_date=entry.get("published"),
                    work_mode="remote",
                    snippet=desc[:300],
                    raw_description=desc,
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
        body = await self._cached_get(
            "https://weworkremotely.com/categories/remote-programming-jobs.rss",
            client,
            gate,
            cache,
        )
        return self.parse_rss(body, query=query)
