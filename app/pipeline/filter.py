"""Listing pre-filtering and post-extraction filtering using rapidfuzz and constraints."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

from rapidfuzz import fuzz

from app.llm.base import LLMProvider
from app.llm.prompts import TITLE_CHECK_SYSTEM_PROMPT
from app.models.job import JobListing, JobRequirements
from app.models.search import ExperienceLevel, SearchRequest, WorkMode
from app.pipeline.geo import explicitly_closed_to, matches_location, normalize_country, open_to_country


def _parse_posted_days(posted_date: Optional[str]) -> Optional[int]:
    if not posted_date:
        return None
    s = posted_date.strip()
    low = s.lower()
    m = re.search(r"(\d+)\+?\s+(day|week|month)", low)
    if m:
        return int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
    if "yesterday" in low:
        return 1
    if "today" in low or "just now" in low or "hour" in low or "minute" in low:
        return 0
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(s)  # RSS dates
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - dt).days)


def _closed_to_home(job: JobListing, home_country: str) -> bool:
    """A remote job whose allowed places leave out the user's country."""
    allowed = open_to_country(job.remote_allowed_countries, home_country)
    if allowed is not None:
        return not allowed
    return explicitly_closed_to(f"{job.location}\n{job.title}", home_country)


def _has_keyword(text: str, keyword: str) -> bool:
    """Whole-word match, so 'intern' does not hit 'International'. Handles keywords like 'C++' and '8+ years'."""
    k = (keyword or "").strip().lower()
    return bool(k) and re.search(rf"(?<!\w){re.escape(k)}(?!\w)", (text or "").lower()) is not None


def _matches_exclude_keywords(text: str, excludes: list[str]) -> bool:
    return any(_has_keyword(text, kw) for kw in excludes)


def _matches_must_keywords(text: str, musts: list[str]) -> bool:
    return all(_has_keyword(text, kw) for kw in musts if kw and kw.strip())


_GENERIC_ROLE_WORDS = {
    "engineer",
    "developer",
    "scientist",
    "intern",
    "specialist",
    "architect",
    "analyst",
    "manager",
    "lead",
    "associate",
    "trainee",
    "consultant",
    "software",
    "senior",
    "junior",
    "staff",
    "principal",
}


def _score_title_against_role(title_low: str, role_low: str) -> float:
    """Compute title match score requiring domain-token overlap when a role uses generic suffixes."""
    # "AI Engineer, Platform": punctuation must not hide a word from the fuzzy match
    title_low = " ".join(re.findall(r"[^\W_]+", title_low))
    role_low = " ".join(re.findall(r"[^\W_]+", role_low))
    title_tokens = set(re.findall(r"[a-z0-9]+", title_low))
    role_tokens = set(re.findall(r"[a-z0-9]+", role_low))
    domain_tokens = role_tokens - _GENERIC_ROLE_WORDS

    if domain_tokens:
        has_domain_hit = any(
            dt in title_tokens or any(fuzz.ratio(dt, tt) >= 88 for tt in title_tokens)
            for dt in domain_tokens
        )
        if not has_domain_hit:
            # Without domain keyword overlap, prevent "NOC Engineer" / "Full-Stack Developer" from scoring 80+
            return min(float(fuzz.token_sort_ratio(title_low, role_low)), 60.0)

    return float(fuzz.token_set_ratio(title_low, role_low))


async def filter_listings(
    listings: list[JobListing],
    role_terms: list[str],
    request: SearchRequest,
    home_country: str = "India",
    llm: Optional[LLMProvider] = None,
    max_keep: Optional[int] = None,
) -> list[JobListing]:
    """Filter raw JobListings before opening full pages."""
    kept_confident: list[JobListing] = []
    borderline: list[JobListing] = []

    wanted_types = request.wanted_job_types()
    role_terms_low = [r.lower() for r in role_terms if r and r.strip()]

    for job in listings:
        title = (job.title or "").strip()
        if not title:
            continue

        # 1. Exclude keywords check
        if _matches_exclude_keywords(title, request.keywords_exclude):
            continue
        # A title alone can't prove a keyword is missing; those jobs are checked again after the page is read
        if job.raw_description and not _matches_must_keywords(f"{title} {job.raw_description}", request.keywords_must):
            continue

        # 2. Metadata filters
        if request.work_mode != WorkMode.ANY and job.work_mode and job.work_mode != request.work_mode.value:
            continue
        if wanted_types and job.job_type and job.job_type not in wanted_types:
            continue
        if request.posted_within_days is not None:
            age = _parse_posted_days(job.posted_date)
            if age is not None and age > request.posted_within_days:
                continue
        if request.remote_open_to_my_country and (job.work_mode == "remote" or "remote" in (job.location or "").lower()):
            if _closed_to_home(job, home_country):
                continue
        if not matches_location(
            job.location, job.country, request.locations, request.countries, is_remote=job.work_mode == "remote"
        ):
            continue

        # 3. Title similarity via rapidfuzz token_set_ratio (with domain alignment check)
        title_low = title.lower()
        best_score = max((_score_title_against_role(title_low, rt) for rt in role_terms_low), default=0.0)
        if best_score >= 80:
            kept_confident.append(job)
        elif best_score >= 65:
            borderline.append(job)

    if borderline and llm is not None:
        try:
            resp = await llm.generate_json(
                TITLE_CHECK_SYSTEM_PROMPT,
                json.dumps(
                    {
                        "target_roles": role_terms,
                        "candidate_titles": [b.title for b in borderline[:30]],
                    },
                    ensure_ascii=False,
                ),
            )
            flags = resp.get("matches") or []
            for job, flag in zip(borderline[:30], flags):
                if flag:
                    kept_confident.append(job)
        except Exception:
            pass

    limit = max_keep if max_keep is not None else request.max_jobs_per_site
    return kept_confident[:limit]


# Lowest and highest years of experience each choice should show
_EXPERIENCE_RANGE = {
    ExperienceLevel.FRESHER: (None, 1),
    ExperienceLevel.MID_JUNIOR: (1, 3),
    ExperienceLevel.MID: (3, 5),
}


def passes_post_extraction_filters(
    req: JobRequirements,
    request: SearchRequest,
    home_country: str = "India",
    raw_text: str = "",
) -> bool:
    """Re-check search filters against full extracted JobRequirements."""
    if _matches_exclude_keywords(req.job_title, request.keywords_exclude):
        return False
    if request.work_mode != WorkMode.ANY and req.work_mode and req.work_mode != request.work_mode.value:
        return False
    wanted_types = request.wanted_job_types()
    if wanted_types and req.job_type and req.job_type not in wanted_types:
        return False
    if raw_text and not _matches_must_keywords(f"{req.job_title} {raw_text}", request.keywords_must):
        return False
    if request.posted_within_days is not None:
        age = _parse_posted_days(req.posted_date)
        if age is not None and age > request.posted_within_days:
            return False
    if not matches_location(
        ", ".join(req.location), req.country, request.locations, request.countries, is_remote=req.work_mode == "remote"
    ):
        return False

    low, high = _EXPERIENCE_RANGE.get(request.experience_level, (None, None))
    if high is not None and req.experience.min_years is not None and req.experience.min_years > high:
        return False
    if low is not None and req.experience.max_years is not None and req.experience.max_years < low:
        return False

    if request.remote_open_to_my_country and req.work_mode == "remote":
        if open_to_country(req.work_authorization.remote_allowed_countries, home_country) is False:
            return False
        if explicitly_closed_to(", ".join(req.location), home_country):
            return False

    if request.visa_sponsorship_required:
        job_country = normalize_country(req.country)
        if job_country and job_country != normalize_country(home_country):
            if req.work_authorization.visa_sponsorship == "not_offered":
                return False

    return True
