"""Lever public postings API adapter."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import polite_fetch
from app.storage.cache import HttpCache


def parse_lever_payload(payload: list[dict], company: str) -> list[JobListing]:
    """Parse Lever v0 postings JSON list into JobListing objects."""
    listings: list[JobListing] = []
    for item in payload or []:
        cats = item.get("categories") or {}
        loc = cats.get("location") or ""
        commitment = (cats.get("commitment") or "").lower()
        workplace = (item.get("workplaceType") or "").lower()
        work_mode = None
        if "remote" in workplace or "remote" in loc.lower():
            work_mode = "remote"
        elif "hybrid" in workplace:
            work_mode = "hybrid"
        elif "on-site" in workplace or "onsite" in workplace:
            work_mode = "onsite"

        job_type = None
        if "intern" in commitment:
            job_type = "internship"
        elif "contract" in commitment:
            job_type = "contract"
        elif "part" in commitment:
            job_type = "part-time"
        elif "full" in commitment:
            job_type = "full-time"

        hosted_url = item.get("hostedUrl") or f"https://jobs.lever.co/{company}/{item.get('id', '')}"
        apply_url = item.get("applyUrl") or hosted_url
        desc = item.get("description") or item.get("descriptionPlain") or ""
        lists_html = "".join(
            f"<h3>{sec.get('text', '')}</h3>{sec.get('content', '')}"
            for sec in (item.get("lists") or [])
            if isinstance(sec, dict)
        )
        full_desc = f"{desc}\n{lists_html}\n{item.get('additional', '')}".strip()

        listings.append(
            JobListing(
                title=item.get("text") or "",
                company=company.replace("-", " ").title(),
                location=loc,
                url=hosted_url,
                apply_url=apply_url,
                official_url=hosted_url,
                verified_on_employer_site=True,
                source_site=f"Lever ({company})",
                source_url=hosted_url,
                job_id=item.get("id"),
                work_mode=work_mode,
                job_type=job_type,
                raw_description=full_desc,
                snippet=str(item.get("descriptionPlain") or full_desc)[:300],
            )
        )
    return listings


async def fetch_lever_jobs(
    company: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> list[JobListing]:
    url = f"https://api.lever.co/v0/postings/{company}?mode=json"
    res = await polite_fetch(url, client, gate, cache=cache, ttl_hours=6)
    if res.blocked or res.status_code != 200 or not res.body:
        return []
    payload = json.loads(res.body)
    return parse_lever_payload(payload, company)
