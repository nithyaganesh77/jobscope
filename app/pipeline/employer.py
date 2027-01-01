"""Decide whether a page really belongs to the employer, rather than to a job board."""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlparse

import yaml

from app.ats.detect import detect_ats_from_url
from app.config import get_settings

# Boards that are not in config/sites.yaml, or that use extra domains
_EXTRA_BOARD_DOMAINS = (
    "adzuna.", "jooble.", "careerjet.", "indeed.", "glassdoor.", "linkedin.com", "naukri.com", "foundit.", "monster.",
    "talent.com", "whatjobs.com", "ziprecruiter.", "remoteok.com", "remotive.com", "weworkremotely.com",
    "workingnomads.com", "himalayas.app", "reliefweb.int", "reed.co.uk", "arbeitsagentur.de",
)

# Hosted career pages: each subdomain or path belongs to one employer
_HOSTED_CAREER_DOMAINS = (
    "breezy.hr", "careers-page.com", "workable.com", "bamboohr.com", "recruitee.com", "teamtailor.com",
    "personio.com", "personio.de", "icims.com", "taleo.net", "successfactors.com", "successfactors.eu", "jobvite.com",
    "zohorecruit.com", "zohorecruit.in", "keka.com", "darwinbox.in", "freshteam.com", "rippling.com", "pinpointhq.com",
    "oraclecloud.com", "eightfold.ai", "applytojob.com", "jazz.co",
)

_COMPANY_NOISE = {
    "inc", "llc", "ltd", "limited", "pvt", "private", "gmbh", "ag", "corp", "corporation", "company", "co", "plc",
    "the", "group", "technologies", "technology", "solutions", "labs", "global", "international", "india", "services",
    "systems", "software", "ai",
}


def _host(url: str) -> str:
    return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


@lru_cache(maxsize=1)
def _registry_hosts() -> frozenset[str]:
    path = get_settings().SITES_YAML_PATH
    if not path.exists():
        return frozenset()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return frozenset(h for h in (_host(s.get("url", "")) for s in raw.get("sites", [])) if h)


def is_job_board_url(url: str) -> bool:
    host = _host(url)
    if any(host.startswith(d) or f".{d}" in f".{host}" for d in _EXTRA_BOARD_DOMAINS):
        return True
    return any(host == h or host.endswith(f".{h}") for h in _registry_hosts())


def is_employer_url(url: str, company: str = "") -> bool:
    """True only with positive evidence: a known careers platform, or a domain that carries the company's name."""
    host = _host(url)
    if not host:
        return False
    if detect_ats_from_url(url) is not None or any(host.endswith(d) for d in _HOSTED_CAREER_DOMAINS):
        return True
    if is_job_board_url(url):
        return False
    words = re.findall(r"[a-z0-9]+", (company or "").lower())
    labels = re.sub(r"[^a-z0-9.]", "", host)
    if words and len("".join(words)) >= 3 and "".join(words) in labels.replace(".", ""):
        return True
    key = [w for w in words if w not in _COMPANY_NOISE]
    return bool(key) and len(key[0]) >= 4 and key[0] in labels
