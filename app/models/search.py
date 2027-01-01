"""Search request, progress, and run summary models."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class WorkMode(str, Enum):
    ANY = "any"
    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"


class JobType(str, Enum):
    ANY = "any"
    FULL_TIME = "full-time"
    INTERNSHIP = "internship"
    CONTRACT = "contract"
    PART_TIME = "part-time"
    GRADUATE = "graduate"


class ExperienceLevel(str, Enum):
    ANY = "any"
    FRESHER = "fresher"  # 0-1
    MID_JUNIOR = "1-3"
    MID = "3-5"


DEFAULT_EXCLUDE_KEYWORDS = [
    "Senior",
    "Sr",
    "Lead",
    "Principal",
    "Staff",
    "Director",
    "8+ years",
    "10+ years",
]


class SearchRequest(BaseModel):
    sites: list[int] = Field(default_factory=list)
    preset: Optional[str] = None
    custom_urls: list[str] = Field(default_factory=list)
    roles: list[str] = Field(min_length=1)
    include_similar_titles: bool = True
    translate_keywords: bool = True
    locations: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    work_mode: WorkMode = WorkMode.ANY
    remote_open_to_my_country: bool = True
    visa_sponsorship_required: bool = False
    job_type: JobType = JobType.ANY
    job_types: list[JobType] = Field(default_factory=list)
    experience_level: ExperienceLevel = ExperienceLevel.ANY
    posted_within_days: Optional[int] = None
    keywords_must: list[str] = Field(default_factory=list)
    keywords_exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE_KEYWORDS))
    max_jobs_total: int = Field(default=60, ge=1, le=500)
    max_jobs_per_site: int = Field(default=10, ge=1, le=100)
    max_pages_per_site: int = Field(default=3, ge=1, le=10)
    use_profile: bool = True

    def wanted_job_types(self) -> set[str]:
        """Selected job types as plain strings; an empty set means any type."""
        chosen = {t.value for t in (*self.job_types, self.job_type)}
        chosen.discard(JobType.ANY.value)
        return chosen


class SiteHealth(BaseModel):
    site_id: Optional[int] = None
    site_name: str
    url: str
    access: str
    status: str  # ok | needs API key (...) | blocked by robots.txt | manual | login required | anti-bot challenge | rate limited | error
    found: int = 0
    matched: int = 0
    error: Optional[str] = None
    deep_link: Optional[str] = None


class ProgressEvent(BaseModel):
    run_id: str
    stage: str  # init | site | extract | dedupe | done | error
    message: str
    current: int = 0
    total: int = 0
    site_health: Optional[SiteHealth] = None
    payload: dict[str, Any] = Field(default_factory=dict)


class RunSummary(BaseModel):
    run_id: str
    created_at: datetime
    status: str  # running | completed | cancelled | failed
    error: Optional[str] = None
    extraction_failures: int = 0
    roles: list[str] = Field(default_factory=list)
    preset: Optional[str] = None
    total_found: int = 0
    total_matched: int = 0
    total_deduped: int = 0
    new_jobs_count: int = 0
    site_health: list[SiteHealth] = Field(default_factory=list)
    manual_links: list[dict[str, Any]] = Field(default_factory=list)
    request: Optional[SearchRequest] = None
