"""Workday CXS public JSON endpoint adapter."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import polite_fetch
from app.storage.cache import HttpCache


def parse_workday_payload(payload: dict, host: str, tenant: str, site: str) -> list[JobListing]:
    """Parse Workday CXS jobs response JSON into JobListing objects."""
    postings = payload.get("jobPostings", []) or []
    listings: list[JobListing] = []
    for item in postings:
        ext_path = item.get("externalPath") or ""
        public_url = f"https://{host}/{site}{ext_path}" if ext_path else f"https://{host}/{site}"
        bullets = item.get("bulletFields") or []
        job_id = str(bullets[0]) if bullets else None
        rtype = (item.get("remoteType") or "").lower()
        work_mode = "remote" if "remote" in rtype else ("hybrid" if "hybrid" in rtype else ("onsite" if "onsite" in rtype else None))

        listings.append(
            JobListing(
                title=item.get("title") or "",
                company=tenant.replace("-", " ").title(),
                location=item.get("locationsText") or "",
                url=public_url,
                apply_url=public_url,
                official_url=public_url,
                verified_on_employer_site=True,
                source_site=f"Workday ({tenant})",
                source_url=f"https://{host}/wday/cxs/{tenant}/{site}{ext_path}",
                job_id=job_id,
                posted_date=item.get("postedOn"),
                work_mode=work_mode,
            )
        )
    return listings


async def fetch_workday_jobs(
    host: str,
    tenant: str,
    site: str,
    query: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> list[JobListing]:
    search_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    allowed, _ = await gate.is_allowed_by_robots(search_url, client)
    if not allowed:
        return []

    async with gate.global_sem:
        await gate.wait_turn(search_url)
        try:
            resp = await client.post(
                search_url,
                headers={
                    "User-Agent": gate.user_agent,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json={
                    "appliedFacets": {},
                    "limit": 20,
                    "offset": 0,
                    "searchText": query or "",
                },
                timeout=20.0,
            )
        except Exception:
            return []

    if resp.status_code != 200:
        return []
    payload = resp.json()
    listings = parse_workday_payload(payload, host, tenant, site)

    for job in listings[:15]:
        if job.source_url and job.source_url != search_url:
            dres = await polite_fetch(job.source_url, client, gate, cache=cache, ttl_hours=6)
            if not dres.blocked and dres.status_code == 200 and dres.body:
                try:
                    detail = json.loads(dres.body)
                    info = detail.get("jobPostingInfo") or {}
                    if info.get("jobDescription"):
                        job.raw_description = info["jobDescription"]
                    if info.get("externalUrl"):
                        job.apply_url = info["externalUrl"]
                except Exception:
                    pass
    return listings
