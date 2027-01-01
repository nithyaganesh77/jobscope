"""Job listing, extracted requirements, and combined job record models."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.eligibility import EligibilityResult


class JobListing(BaseModel):
    """Lightweight job listing returned by a source, ATS adapter, or crawler."""

    title: str
    company: str = ""
    location: str = ""
    country: Optional[str] = None
    url: str
    apply_url: Optional[str] = None
    source_site: str
    source_site_id: Optional[int] = None
    source_url: Optional[str] = None
    work_mode: Optional[Literal["onsite", "hybrid", "remote"]] = None
    job_type: Optional[Literal["full-time", "internship", "contract", "part-time", "graduate"]] = None
    posted_date: Optional[str] = None
    job_id: Optional[str] = None
    snippet: str = ""
    raw_description: Optional[str] = None
    verified_on_employer_site: bool = False
    official_url: Optional[str] = None
    attribution_html: Optional[str] = None
    language: Optional[str] = None
    remote_allowed_countries: list[str] = Field(default_factory=list)


class ExperienceReq(BaseModel):
    min_years: Optional[float] = None
    max_years: Optional[float] = None
    text: Optional[str] = None
    evidence: Optional[str] = None


class MinPercentage(BaseModel):
    tenth: Optional[float] = None
    twelfth: Optional[float] = None
    graduation: Optional[float] = None


class EducationReq(BaseModel):
    degrees: list[str] = Field(default_factory=list)
    branches: list[str] = Field(default_factory=list)
    graduation_years: list[int] = Field(default_factory=list)
    min_cgpa: Optional[float] = None
    min_percentage: MinPercentage = Field(default_factory=MinPercentage)
    backlogs_allowed: Optional[bool] = None
    gap_allowed: Optional[bool] = None
    evidence: list[str] = Field(default_factory=list)


class WorkAuthorizationReq(BaseModel):
    visa_sponsorship: Literal["offered", "not_offered", "not_mentioned"] = "not_mentioned"
    relocation_support: Literal["yes", "no", "not_mentioned"] = "not_mentioned"
    citizenship_or_clearance: Optional[str] = None
    remote_allowed_countries: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class LanguageReq(BaseModel):
    language: str
    level: Optional[str] = None


class CompensationReq(BaseModel):
    min: Optional[float] = None
    max: Optional[float] = None
    currency: Optional[str] = None
    period: Optional[str] = None
    text: Optional[str] = None


class EvidenceQuote(BaseModel):
    field: str
    quote: str
    translation: Optional[str] = None


class JobRequirements(BaseModel):
    company: str
    job_title: str
    job_id: Optional[str] = None
    source_site: str
    source_url: str
    official_url: Optional[str] = None
    verified_on_employer_site: bool = False
    apply_url: str
    country: Optional[str] = None
    location: list[str] = Field(default_factory=list)
    work_mode: Optional[Literal["onsite", "hybrid", "remote"]] = None
    job_type: Optional[Literal["full-time", "internship", "contract", "part-time", "graduate"]] = None
    posted_date: Optional[str] = None
    application_deadline: Optional[str] = None
    posting_language: str = "en"
    experience: ExperienceReq = Field(default_factory=ExperienceReq)
    education: EducationReq = Field(default_factory=EducationReq)
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    tools_and_frameworks: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    work_authorization: WorkAuthorizationReq = Field(default_factory=WorkAuthorizationReq)
    language_requirements: list[LanguageReq] = Field(default_factory=list)
    other_eligibility: list[str] = Field(default_factory=list)
    bond_or_service_agreement: Optional[str] = None
    compensation: CompensationReq = Field(default_factory=CompensationReq)
    selection_process: list[str] = Field(default_factory=list)
    how_to_apply: Optional[str] = None
    not_mentioned: list[str] = Field(default_factory=list)
    evidence_quotes: list[EvidenceQuote] = Field(default_factory=list)
    extraction_confidence: Literal["high", "medium", "low"] = "medium"
    scam_indicators: list[str] = Field(default_factory=list)
    extraction_failed: bool = False
    extraction_error: Optional[str] = None
    raw_text_fallback: Optional[str] = None


class JobRecord(BaseModel):
    """Deduplicated job record returned in search runs and exports."""

    fingerprint: str
    is_new: bool = True
    sites_found_on: list[str] = Field(default_factory=list)
    requirements: JobRequirements
    eligibility: EligibilityResult
