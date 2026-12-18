"""Ashby public posting API adapter."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import polite_fetch
from app.storage.cache import HttpCache


def parse_ashby_payload(payload: dict, org: str) -> list[JobListing]:
    """Parse Ashby posting-api JSON into JobListing objects."""
    jobs = payload.get("jobs", []) or []
    listings: list[JobListing] = []
    for item in jobs:
        loc = item.get("location") or ""
        workplace = (item.get("workplaceType") or "").lower()
        work_mode = "remote" if (item.get("isRemote") or "remote" in workplace) else (
            "hybrid" if "hybrid" in workplace else ("onsite" if "onsite" in workplace else None)
        )
        emp = (item.get("employmentType") or "").lower()
        job_type = "internship" if "intern" in emp else ("contract" if "contract" in emp else ("full-time" if "full" in emp else None))
        job_url = item.get("jobUrl") or f"https://jobs.ashbyhq.com/{org}/{item.get('id', '')}"
        apply_url = item.get("applyUrl") or job_url
        desc = item.get("descriptionHtml") or item.get("descriptionPlain") or ""

        addr = (item.get("address") or {}).get("postalAddress") or {}
        country = addr.get("addressCountry")

        listings.append(
            JobListing(
                title=item.get("title") or "",
                company=org.replace("-", " ").title(),
                location=loc,
                country=country,
                url=job_url,
                apply_url=apply_url,
                official_url=job_url,
                verified_on_employer_site=True,
                source_site=f"Ashby ({org})",
                source_url=job_url,
                job_id=item.get("id"),
                posted_date=item.get("publishedAt"),
                work_mode=work_mode,
                job_type=job_type,
                raw_description=desc,
                snippet=str(item.get("descriptionPlain") or desc)[:300],
            )
        )
    return listings


async def fetch_ashby_jobs(
    org: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> list[JobListing]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true"
    res = await polite_fetch(url, client, gate, cache=cache, ttl_hours=6)
    if res.blocked or res.status_code != 200 or not res.body:
        return []
    payload = json.loads(res.body)
    return parse_ashby_payload(payload, org)
