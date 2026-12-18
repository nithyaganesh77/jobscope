"""Eligibility evaluation models."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class Verdict(str, Enum):
    ELIGIBLE = "Eligible"
    PARTIALLY_ELIGIBLE = "Partially eligible"
    NOT_ELIGIBLE = "Not eligible"
    UNKNOWN = "Unknown"


class CheckStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class HardCheck(BaseModel):
    check: str
    status: CheckStatus
    reason: str


class EligibilityResult(BaseModel):
    verdict: Verdict
    hard_checks: list[HardCheck] = Field(default_factory=list)
    skills_match_percent: float = 0.0
    matched_skills: list[str] = Field(default_factory=list)
    missing_required_skills: list[str] = Field(default_factory=list)
    missing_preferred_skills: list[str] = Field(default_factory=list)
    resume_keywords_to_add: list[str] = Field(default_factory=list)
    learn_first: list[str] = Field(default_factory=list)
    prep_tips: list[str] = Field(default_factory=list)
    caution_flags: list[str] = Field(default_factory=list)
    safety_notice: str = "Confirm on the employer's official careers page. Never pay a fee for a job."
