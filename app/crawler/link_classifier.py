"""Heuristic and batched-LLM job link classifier for generic career pages."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.llm.base import LLMProvider
from app.llm.prompts import LINK_CLASSIFY_SYSTEM_PROMPT

_JOB_URL_HINTS = (
    "/job",
    "/jobs/",
    "/career",
    "/careers/",
    "/position",
    "/opening",
    "/vacanc",
    "/stelle",
    "/offre",
    "/empleo",
    "/vaga",
    "jobid=",
    "gh_jid=",
    "ashby_jid=",
)

_NON_JOB_HINTS = (
    "/login",
    "/signin",
    "/signup",
    "/register",
    "/privacy",
    "/terms",
    "/cookie",
    "/about",
    "/contact",
    "/blog",
    "/news",
    "mailto:",
    "javascript:",
    "#",
)


@dataclass
class CandidateLink:
    url: str
    text: str


def extract_candidate_links(html: str, base_url: str) -> list[CandidateLink]:
    """Collect unique HTTP(S) anchor links with visible text from HTML."""
    soup = BeautifulSoup(html or "", "lxml")
    seen: set[str] = set()
    here = base_url.split("#")[0].rstrip("/")
    out: list[CandidateLink] = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        abs_url = urljoin(base_url, href)
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if abs_url in seen or abs_url.split("#")[0].rstrip("/") == here:
            continue  # a results page's link to itself is not a job
        seen.add(abs_url)
        # When the whole card is one link, its heading is the job title
        label = a.find(["h1", "h2", "h3", "h4", "h5", "h6"]) or a
        text = re.sub(r"\s+", " ", label.get_text(" ", strip=True) or a.get_text(" ", strip=True)).strip()
        if not text or len(text) < 3:
            continue
        out.append(CandidateLink(url=abs_url, text=text[:140]))
    return out


def find_jobs_page(links: list[CandidateLink], base_url: str) -> Optional[str]:
    """The site's own 'Jobs' page, where the search box is when the home page has none."""
    host = urlparse(base_url).netloc.lower()
    for link in links:
        if urlparse(link.url).netloc.lower() == host and re.fullmatch(
            r"(?:(?:find|search|browse|view|see|all)\s+)*(?:jobs|vacancies|openings|job search)", link.text.lower()
        ):
            return link.url
    return None


def _is_likely_job_heuristic(link: CandidateLink) -> Optional[bool]:
    """Return True if clearly a job link, False if clearly non-job, None if ambiguous."""
    u = link.url.lower()
    if any(bad in u for bad in _NON_JOB_HINTS):
        return False
    if any(hint in u for hint in _JOB_URL_HINTS):
        return True
    if re.search(r"/(?:r-\d+|req[-_]?\d+|\d{5,})(?:[/?#]|$)", u):
        return True
    return None


async def classify_job_links(
    links: list[CandidateLink],
    llm: Optional[LLMProvider] = None,
) -> list[CandidateLink]:
    """Keep likely job links using heuristics plus one batched LLM call for ambiguous ones."""
    kept: list[CandidateLink] = []
    ambiguous: list[CandidateLink] = []

    for link in links:
        verdict = _is_likely_job_heuristic(link)
        if verdict is True:
            kept.append(link)
        elif verdict is None and len(link.text.split()) >= 2:
            ambiguous.append(link)

    if ambiguous and llm is not None:
        batch = ambiguous[:40]
        payload = [{"index": i, "text": l.text, "url": l.url} for i, l in enumerate(batch)]
        try:
            resp = await llm.generate_json(
                LINK_CLASSIFY_SYSTEM_PROMPT,
                json.dumps(payload, ensure_ascii=False),
            )
            for idx in resp.get("job_indexes", []) or []:
                if isinstance(idx, int) and 0 <= idx < len(batch):
                    kept.append(batch[idx])
        except Exception:
            pass

    return kept
