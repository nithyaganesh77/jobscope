"""Listing pre-filtering and post-extraction filtering using rapidfuzz and constraints."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from rapidfuzz import fuzz

from app.llm.base import LLMProvider
from app.llm.prompts import TITLE_CHECK_SYSTEM_PROMPT
from app.models.job import JobListing, JobRequirements
from app.models.search import ExperienceLevel, JobType, SearchRequest, WorkMode


def _parse_posted_days(posted_date: Optional[str]) -> Optional[int]:
    if not posted_date:
        return None
    s = posted_date.strip()
    m = re.search(r"(\d+)\s+day", s.lower())
    if m:
        return int(m.group(1))
    if "today" in s.lower() or "just now" in s.lower() or "hour" in s.lower():
        return 0
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0, (datetime.now(timezone.utc) - dt).days)
    except Exception:
        return None


def _is_remote_restricted_other_country(location_text: str, home_country: str) -> bool:
    """Detect explicit remote restrictions like 'US only' or 'EU only'."""
    low = (location_text or "").lower()
    home = (home_country or "india").lower()
    if any(w in low for w in ("worldwide", "anywhere", "global", home)):
        return False
    restriction_patterns = (
        r"\bus\s+only\b",
        r"\busa\s+only\b",
        r"\bunited states\s+only\b",
        r"\beu\s+only\b",
        r"\beurope\s+only\b",
        r"\buk\s+only\b",
        r"\bcanada\s+only\b",
        r"\bnorth america\s+only\b",
        r"\bemea\s+only\b",
        r"\blatam\s+only\b",
        r"\bapac\s+only\b",
    )
    if any(re.search(pat, low) for pat in restriction_patterns):
        if "apac" in low and home in ("india", "singapore", "australia", "japan"):
            return False
        return True
    return False


def _matches_exclude_keywords(text: str, excludes: list[str]) -> bool:
    low = (text or "").lower()
    for kw in excludes:
        k = (kw or "").strip().lower()
        if not k:
            continue
        if re.search(rf"\b{re.escape(k)}\b", low) or k in low:
            return True
    return False


def _matches_must_keywords(text: str, musts: list[str]) -> bool:
    if not musts:
        return True
    low = (text or "").lower()
    return all((kw or "").strip().lower() in low for kw in musts if kw and kw.strip())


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

    role_terms_low = [r.lower() for r in role_terms if r and r.strip()]

    for job in listings:
        title = (job.title or "").strip()
        if not title:
            continue

        # 1. Exclude keywords check
        combined_meta = f"{title} {job.snippet or ''}"
        if _matches_exclude_keywords(title, request.keywords_exclude):
            continue
        if request.keywords_must and not _matches_must_keywords(combined_meta, request.keywords_must):
            continue

        # 2. Metadata filters
        if request.work_mode != WorkMode.ANY and job.work_mode and job.work_mode != request.work_mode.value:
            continue
        if request.job_type != JobType.ANY and job.job_type and job.job_type != request.job_type.value:
            continue
        if request.posted_within_days is not None:
            age = _parse_posted_days(job.posted_date)
            if age is not None and age > request.posted_within_days:
                continue
        if request.remote_open_to_my_country and (job.work_mode == "remote" or "remote" in (job.location or "").lower()):
            if _is_remote_restricted_other_country(f"{job.location} {job.title} {job.snippet}", home_country):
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


def passes_post_extraction_filters(
    req: JobRequirements,
    request: SearchRequest,
    home_country: str = "India",
) -> bool:
    """Re-check search filters against full extracted JobRequirements."""
    if _matches_exclude_keywords(req.job_title, request.keywords_exclude):
        return False
    if request.work_mode != WorkMode.ANY and req.work_mode and req.work_mode != request.work_mode.value:
        return False
    if request.job_type != JobType.ANY and req.job_type and req.job_type != request.job_type.value:
        return False

    if request.experience_level != ExperienceLevel.ANY and req.experience.min_years is not None:
        if request.experience_level == ExperienceLevel.FRESHER and req.experience.min_years > 2:
            return False
        if request.experience_level == ExperienceLevel.MID_JUNIOR and req.experience.min_years > 4:
            return False

    if request.remote_open_to_my_country and req.work_mode == "remote":
        allowed = [c.lower() for c in req.work_authorization.remote_allowed_countries]
        if allowed and not any(tok in allowed for tok in ("worldwide", "global", "anywhere", home_country.lower())):
            return False

    if request.visa_sponsorship_required:
        job_country = (req.country or "").strip().lower()
        if job_country and job_country != home_country.lower():
            if req.work_authorization.visa_sponsorship == "not_offered":
                return False

    return True
