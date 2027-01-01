"""Greenhouse public job board API adapter."""

from __future__ import annotations

import html
import json
from typing import Optional

import httpx

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import polite_fetch
from app.storage.cache import HttpCache


def parse_greenhouse_payload(payload: dict, board_token: str) -> list[JobListing]:
    """Parse Greenhouse boards-api JSON into JobListing objects."""
    jobs = payload.get("jobs", []) or []
    listings: list[JobListing] = []
    for item in jobs:
        loc = (item.get("location") or {}).get("name", "") if isinstance(item.get("location"), dict) else ""
        abs_url = item.get("absolute_url") or f"https://boards.greenhouse.io/{board_token}/jobs/{item.get('id', '')}"
        company_name = item.get("company_name") or board_token.replace("-", " ").title()
        content = html.unescape(item.get("content") or "")  # the API returns escaped HTML
        work_mode = "remote" if "remote" in loc.lower() else None
        listings.append(
            JobListing(
                title=item.get("title") or "",
                company=company_name,
                location=loc,
                url=abs_url,
                apply_url=abs_url,
                official_url=abs_url,
                verified_on_employer_site=True,
                source_site=f"Greenhouse ({board_token})",
                source_url=abs_url,
                job_id=str(item.get("id")) if item.get("id") is not None else None,
                posted_date=item.get("updated_at"),
                work_mode=work_mode,
                raw_description=content,
                snippet=content[:300],
            )
        )
    return listings


async def fetch_greenhouse_jobs(
    board_token: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> list[JobListing]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    res = await polite_fetch(url, client, gate, cache=cache, ttl_hours=6)
    if res.blocked or res.status_code != 200 or not res.body:
        return []
    payload = json.loads(res.body)
    return parse_greenhouse_payload(payload, board_token)
