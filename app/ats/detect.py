"""Detect Greenhouse, Lever, Ashby, SmartRecruiters, and Workday from URL/HTML/iframes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup

from app.crawler.permission import DomainPolitenessGate
from app.models.job import JobListing
from app.storage.cache import HttpCache


@dataclass
class ATSMatch:
    ats: str  # greenhouse | lever | ashby | smartrecruiters | workday
    identifier: str
    extra: dict[str, str]


def detect_ats_from_url(url: str) -> Optional[ATSMatch]:
    """Identify an ATS provider and board/company token directly from a URL."""
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    path = parsed.path.strip("/")
    parts = [p for p in path.split("/") if p]

    # Greenhouse: boards.greenhouse.io/{token} or job-boards.greenhouse.io/{token} or embed?for={token}
    if "greenhouse.io" in host:
        qs = parse_qs(parsed.query)
        if "for" in qs and qs["for"]:
            return ATSMatch("greenhouse", qs["for"][0], {"url": url})
        if parts:
            if parts[0] == "v1" and len(parts) >= 3 and parts[1] == "boards":
                return ATSMatch("greenhouse", parts[2], {"url": url})
            if parts[0] not in ("embed", "jobs"):
                return ATSMatch("greenhouse", parts[0], {"url": url})

    # Lever: jobs.lever.co/{company} or api.lever.co/v0/postings/{company}
    if "lever.co" in host:
        if parts:
            if parts[0] == "v0" and len(parts) >= 3 and parts[1] == "postings":
                return ATSMatch("lever", parts[2], {"url": url})
            return ATSMatch("lever", parts[0], {"url": url})

    # Ashby: jobs.ashbyhq.com/{org} or api.ashbyhq.com/posting-api/job-board/{org}
    if "ashbyhq.com" in host:
        if parts:
            if parts[0] == "posting-api" and len(parts) >= 3 and parts[1] == "job-board":
                return ATSMatch("ashby", parts[2], {"url": url})
            return ATSMatch("ashby", parts[0], {"url": url})

    # SmartRecruiters: jobs.smartrecruiters.com/{company} or api.smartrecruiters.com/v1/companies/{company}/postings
    if "smartrecruiters.com" in host:
        if parts:
            if parts[0] == "v1" and len(parts) >= 3 and parts[1] == "companies":
                return ATSMatch("smartrecruiters", parts[2], {"url": url})
            return ATSMatch("smartrecruiters", parts[0], {"url": url})

    # Workday: {tenant}.wd{N}.myworkdayjobs.com/{site} or /en-US/{site}
    if "myworkdayjobs.com" in host:
        tenant = host.split(".")[0]
        site = "External"
        filtered_parts = [p for p in parts if not re.match(r"^[a-z]{2}(-[A-Z]{2})?$", p)]
        if filtered_parts:
            site = filtered_parts[0]
        return ATSMatch(
            "workday",
            tenant,
            {"host": host, "tenant": tenant, "site": site, "url": url},
        )

    return None


def detect_ats(url: str, html: str = "") -> Optional[ATSMatch]:
    """Detect ATS from the URL first, then inspect HTML iframes, scripts, and links."""
    direct = detect_ats_from_url(url)
    if direct:
        return direct
    if not html:
        return None

    soup = BeautifulSoup(html, "lxml")
    candidates: list[str] = []
    for tag in soup.find_all(["iframe", "script", "a"]):
        for attr in ("src", "href"):
            val = tag.get(attr)
            if val:
                candidates.append(str(val))

    for cand in candidates:
        m = detect_ats_from_url(cand)
        if m:
            return m

    # Regex fallback inside inline scripts/HTML
    patterns = [
        ("greenhouse", r"boards(?:-api)?\.greenhouse\.io/(?:embed/job_board\?for=|v1/boards/)?([a-zA-Z0-9_-]+)"),
        ("lever", r"jobs\.lever\.co/([a-zA-Z0-9_.-]+)"),
        ("ashby", r"jobs\.ashbyhq\.com/([a-zA-Z0-9_.-]+)"),
        ("smartrecruiters", r"jobs\.smartrecruiters\.com/([a-zA-Z0-9_.-]+)"),
    ]
    for ats_name, pat in patterns:
        match = re.search(pat, html)
        if match:
            return ATSMatch(ats_name, match.group(1), {"url": url})

    wd = re.search(r"https?://([a-zA-Z0-9_-]+\.wd\d+\.myworkdayjobs\.com)(?:/[a-z]{2}-[A-Z]{2})?/([a-zA-Z0-9_-]+)", html)
    if wd:
        host, site = wd.group(1), wd.group(2)
        tenant = host.split(".")[0]
        return ATSMatch("workday", tenant, {"host": host, "tenant": tenant, "site": site, "url": url})

    return None


async def fetch_ats_jobs(
    match: ATSMatch,
    client: httpx.AsyncClient,
    gate: DomainPolitenessGate,
    cache: Optional[HttpCache] = None,
    query: str = "",
) -> list[JobListing]:
    """Dispatch ATSMatch to its adapter."""
    if match.ats == "greenhouse":
        from app.ats.greenhouse import fetch_greenhouse_jobs

        return await fetch_greenhouse_jobs(match.identifier, client, gate, cache)
    if match.ats == "lever":
        from app.ats.lever import fetch_lever_jobs

        return await fetch_lever_jobs(match.identifier, client, gate, cache)
    if match.ats == "ashby":
        from app.ats.ashby import fetch_ashby_jobs

        return await fetch_ashby_jobs(match.identifier, client, gate, cache)
    if match.ats == "smartrecruiters":
        from app.ats.smartrecruiters import fetch_smartrecruiters_jobs

        return await fetch_smartrecruiters_jobs(match.identifier, client, gate, cache)
    if match.ats == "workday":
        from app.ats.workday import fetch_workday_jobs

        return await fetch_workday_jobs(
            host=match.extra["host"],
            tenant=match.extra["tenant"],
            site=match.extra.get("site", "External"),
            query=query,
            client=client,
            gate=gate,
            cache=cache,
        )
    return []
