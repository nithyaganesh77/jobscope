"""SmartRecruiters public Posting API adapter."""

from __future__ import annotations

import json
from typing import Optional

import httpx

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.pipeline.fetch import polite_fetch
from app.storage.cache import HttpCache


def parse_smartrecruiters_payload(payload: dict, company: str) -> list[JobListing]:
    """Parse SmartRecruiters postings list JSON into JobListing objects."""
    items = payload.get("content", []) or []
    listings: list[JobListing] = []
    for item in items:
        pid = str(item.get("id") or "")
        comp_obj = item.get("company") or {}
        comp_name = comp_obj.get("name") or company.replace("-", " ").title()
        loc_obj = item.get("location") or {}
        loc_parts = [p for p in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")) if p]
        loc_str = ", ".join(loc_parts)
        work_mode = "remote" if loc_obj.get("remote") else None
        public_url = f"https://jobs.smartrecruiters.com/{company}/{pid}" if pid else f"https://jobs.smartrecruiters.com/{company}"
        listings.append(
            JobListing(
                title=item.get("name") or "",
                company=comp_name,
                location=loc_str,
                country=loc_obj.get("country"),
                url=public_url,
                apply_url=public_url,
                official_url=public_url,
                verified_on_employer_site=True,
                source_site=f"SmartRecruiters ({company})",
                source_url=item.get("ref") or public_url,
                job_id=pid or None,
                posted_date=item.get("releasedDate"),
                work_mode=work_mode,
            )
        )
    return listings


async def fetch_smartrecruiters_jobs(
    company: str,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
) -> list[JobListing]:
    url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=50"
    res = await polite_fetch(url, client, gate, cache=cache, ttl_hours=6)
    if res.blocked or res.status_code != 200 or not res.body:
        return []
    payload = json.loads(res.body)
    listings = parse_smartrecruiters_payload(payload, company)

    # Fetch detail JSON for top items to populate jobAd sections
    for job in listings[:15]:
        if not job.job_id:
            continue
        detail_url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job.job_id}"
        dres = await polite_fetch(detail_url, client, gate, cache=cache, ttl_hours=6)
        if not dres.blocked and dres.status_code == 200 and dres.body:
            try:
                detail = json.loads(dres.body)
                sections = (detail.get("jobAd") or {}).get("sections") or {}
                html_parts = [
                    f"<h3>{sec.get('title', '')}</h3>{sec.get('text', '')}"
                    for sec in sections.values()
                    if isinstance(sec, dict) and sec.get("text")
                ]
                if html_parts:
                    job.raw_description = "\n".join(html_parts)
                if detail.get("applyUrl"):
                    job.apply_url = detail["applyUrl"]
            except Exception:
                pass
    return listings
