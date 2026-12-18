"""Tests for eligibility hard checks, skill synonyms, and verdicts."""

import pytest

from app.models.eligibility import CheckStatus, Verdict
from app.models.job import EducationReq, ExperienceReq, JobRequirements, LanguageReq, WorkAuthorizationReq
from app.models.profile import EducationProfile, LanguageProficiency, UserProfile
from app.pipeline.eligibility import evaluate_eligibility


def _base_profile() -> UserProfile:
    return UserProfile(
        name="Nithya Ganesh M",
        home_country="India",
        location="Coimbatore, India",
        open_to_relocate=["Bengaluru", "Chennai", "Remote"],
        open_to_abroad=True,
        needs_visa_sponsorship_abroad=True,
        work_authorization=["India"],
        languages=[
            LanguageProficiency(language="English", level="fluent"),
            LanguageProficiency(language="Tamil", level="native"),
        ],
        education=EducationProfile(
            degree="B.E.",
            branch="Robotics and Automation",
            graduation_year=2027,
            cgpa=None,
            active_backlogs=0,
        ),
        experience_years=2,
        skills=["Python", "FastAPI", "LLMs", "RAG", "ROS 2", "PostgreSQL"],
    )


@pytest.mark.asyncio
async def test_batch_mismatch_returns_not_eligible():
    req = JobRequirements(
        company="CampusCorp",
        job_title="AI Engineer",
        source_site="Test",
        source_url="https://example.com",
        apply_url="https://example.com",
        country="India",
        location=["Bengaluru"],
        education=EducationReq(degrees=["B.E.", "B.Tech"], graduation_years=[2025, 2026]),
        required_skills=["Python", "LLMs"],
    )
    res = await evaluate_eligibility(req, _base_profile())
    assert res.verdict == Verdict.NOT_ELIGIBLE
    batch_check = next(c for c in res.hard_checks if c.check == "graduation_year")
    assert batch_check.status == CheckStatus.FAIL


@pytest.mark.asyncio
async def test_unknown_cgpa_is_unknown_not_fail():
    req = JobRequirements(
        company="TechCorp",
        job_title="AI Engineer",
        source_site="Test",
        source_url="https://example.com",
        apply_url="https://example.com",
        country="India",
        location=["Bengaluru"],
        experience=ExperienceReq(min_years=0),
        education=EducationReq(degrees=["B.E."], min_cgpa=7.5),
        required_skills=["Python", "Large Language Models", "Retrieval-Augmented Generation", "Postgres"],
    )
    res = await evaluate_eligibility(req, _base_profile())
    cgpa_check = next(c for c in res.hard_checks if c.check == "cgpa")
    assert cgpa_check.status == CheckStatus.UNKNOWN
    assert res.skills_match_percent == 100.0
    assert res.verdict == Verdict.ELIGIBLE


@pytest.mark.asyncio
async def test_us_only_remote_fails_for_india_profile():
    req = JobRequirements(
        company="CloudScale US",
        job_title="GenAI Engineer",
        source_site="Test",
        source_url="https://example.com",
        apply_url="https://example.com",
        country="United States",
        work_mode="remote",
        work_authorization=WorkAuthorizationReq(
            visa_sponsorship="not_offered",
            remote_allowed_countries=["United States"],
        ),
        required_skills=["Python", "LLMs"],
    )
    res = await evaluate_eligibility(req, _base_profile())
    assert res.verdict == Verdict.NOT_ELIGIBLE
    remote_check = next(c for c in res.hard_checks if c.check == "remote_country")
    assert remote_check.status == CheckStatus.FAIL


@pytest.mark.asyncio
async def test_germany_no_sponsorship_and_german_c1_fail():
    req = JobRequirements(
        company="RoboWerk GmbH",
        job_title="Robotics Engineer",
        source_site="Test",
        source_url="https://example.com",
        apply_url="https://example.com",
        country="Germany",
        location=["Munich"],
        work_authorization=WorkAuthorizationReq(visa_sponsorship="not_offered"),
        language_requirements=[LanguageReq(language="German", level="C1")],
        required_skills=["Python", "ROS2"],
    )
    res = await evaluate_eligibility(req, _base_profile())
    assert res.verdict == Verdict.NOT_ELIGIBLE
    visa_check = next(c for c in res.hard_checks if c.check == "visa_sponsorship")
    lang_check = next(c for c in res.hard_checks if c.check == "language")
    assert visa_check.status == CheckStatus.FAIL
    assert lang_check.status == CheckStatus.FAIL
