"""Pydantic v2 data models for JobScope."""

from app.models.eligibility import CheckStatus, EligibilityResult, HardCheck, Verdict
from app.models.job import (
    CompensationReq,
    EducationReq,
    EvidenceQuote,
    ExperienceReq,
    JobListing,
    JobRecord,
    JobRequirements,
    LanguageReq,
    MinPercentage,
    WorkAuthorizationReq,
)
from app.models.profile import EducationProfile, LanguageProficiency, UserProfile
from app.models.search import (
    ExperienceLevel,
    JobType,
    ProgressEvent,
    RunSummary,
    SearchRequest,
    SiteHealth,
    WorkMode,
)
from app.models.site import AccessMode, ApiConfig, SiteEntry, SiteOverride, SiteView

__all__ = [
    "AccessMode",
    "ApiConfig",
    "CheckStatus",
    "CompensationReq",
    "EducationProfile",
    "EducationReq",
    "EligibilityResult",
    "EvidenceQuote",
    "ExperienceLevel",
    "ExperienceReq",
    "HardCheck",
    "JobListing",
    "JobRecord",
    "JobRequirements",
    "JobType",
    "LanguageProficiency",
    "LanguageReq",
    "MinPercentage",
    "ProgressEvent",
    "RunSummary",
    "SearchRequest",
    "SiteEntry",
    "SiteHealth",
    "SiteOverride",
    "SiteView",
    "UserProfile",
    "Verdict",
    "WorkAuthorizationReq",
    "WorkMode",
]
