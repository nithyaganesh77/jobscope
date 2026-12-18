"""Offline mocked tests for LLM extraction (valid, retry on error, non-English)."""

import json
from pathlib import Path

import pytest

from app.llm.base import FakeLLMProvider
from app.pipeline.extract import extract_requirements

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_extract_valid_and_not_mentioned():
    jd = (FIXTURES / "jd_fresher.txt").read_text(encoding="utf-8")
    valid_payload = {
        "company": "NeuralForge India",
        "job_title": "Junior AI Engineer",
        "job_id": None,
        "source_site": "Paste JD",
        "source_url": "",
        "official_url": None,
        "verified_on_employer_site": False,
        "apply_url": "",
        "country": "India",
        "location": ["Bengaluru, India"],
        "work_mode": "hybrid",
        "job_type": "full-time",
        "posted_date": None,
        "application_deadline": None,
        "posting_language": "en",
        "experience": {"min_years": 0, "max_years": 2, "text": "0-2 years", "evidence": "0-2 years (Freshers with strong projects welcome)"},
        "education": {
            "degrees": ["B.E.", "B.Tech"],
            "branches": ["Computer Science", "AI", "Robotics and Automation"],
            "graduation_years": [2027],
            "min_cgpa": None,
            "min_percentage": {"tenth": None, "twelfth": None, "graduation": None},
            "backlogs_allowed": None,
            "gap_allowed": None,
            "evidence": ["B.E. / B.Tech in Computer Science, AI, or Robotics and Automation. 2027 batch eligible."],
        },
        "required_skills": ["Python", "LLMs", "RAG", "FastAPI", "SQL", "Git"],
        "preferred_skills": ["LangGraph", "Docker", "Playwright"],
        "tools_and_frameworks": ["FastAPI", "LangGraph", "Docker"],
        "certifications": [],
        "responsibilities": [],
        "work_authorization": {"visa_sponsorship": "not_mentioned", "relocation_support": "not_mentioned", "citizenship_or_clearance": None, "remote_allowed_countries": [], "evidence": []},
        "language_requirements": [],
        "other_eligibility": [],
        "bond_or_service_agreement": None,
        "compensation": {"min": 10, "max": 14, "currency": "INR", "period": "LPA", "text": "10-14 LPA"},
        "selection_process": ["Online Coding Test", "Technical Interview", "HR Discussion"],
        "how_to_apply": None,
        "not_mentioned": ["min_cgpa", "backlogs_allowed", "application_deadline"],
        "evidence_quotes": [{"field": "experience", "quote": "0-2 years (Freshers with strong projects welcome)", "translation": None}],
        "extraction_confidence": "high",
    }

    fake = FakeLLMProvider(responses=[json.dumps(valid_payload)])
    req = await extract_requirements(jd, llm=fake)
    assert req.extraction_failed is False
    assert req.company == "NeuralForge India"
    assert "min_cgpa" in req.not_mentioned
    assert req.experience.min_years == 0


@pytest.mark.asyncio
async def test_extract_retries_once_on_validation_error():
    jd = (FIXTURES / "jd_fresher.txt").read_text(encoding="utf-8")
    invalid_first = {"company": "NeuralForge", "job_title": "AI", "work_mode": "invalid_mode"}
    valid_second = {
        "company": "NeuralForge",
        "job_title": "Junior AI Engineer",
        "source_site": "Paste JD",
        "source_url": "",
        "apply_url": "",
        "work_mode": "hybrid",
        "not_mentioned": ["min_cgpa"],
        "extraction_confidence": "medium",
    }
    fake = FakeLLMProvider(responses=[invalid_first, valid_second])
    req = await extract_requirements(jd, llm=fake)
    assert len(fake.calls) == 2
    assert "FAILED PYDANTIC VALIDATION" in fake.calls[1][1]
    assert req.extraction_failed is False
    assert req.work_mode == "hybrid"


@pytest.mark.asyncio
async def test_extract_german_jd_preserves_original_quote_and_translation():
    jd = (FIXTURES / "jd_german.txt").read_text(encoding="utf-8")
    german_resp = {
        "company": "RoboWerk GmbH",
        "job_title": "AI Engineer / Robotics Engineer",
        "source_site": "Paste JD",
        "source_url": "",
        "apply_url": "",
        "country": "Germany",
        "location": ["Munich, Germany"],
        "posting_language": "de",
        "experience": {"min_years": 1, "max_years": None, "text": "at least 1 year", "evidence": "mindestens 1 Jahr Berufserfahrung"},
        "required_skills": ["Python", "C++", "ROS 2"],
        "work_authorization": {"visa_sponsorship": "not_offered", "relocation_support": "not_mentioned", "evidence": ["Keine Visum-Unterstützung"]},
        "language_requirements": [{"language": "German", "level": "C1"}],
        "not_mentioned": ["min_cgpa"],
        "evidence_quotes": [
            {
                "field": "language_requirements",
                "quote": "Deutschkenntnisse mindestens C1 erforderlich.",
                "translation": "German proficiency at least C1 required.",
            }
        ],
        "extraction_confidence": "high",
    }
    fake = FakeLLMProvider(responses=[german_resp])
    req = await extract_requirements(jd, llm=fake)
    assert req.posting_language == "de"
    assert req.evidence_quotes[0].quote == "Deutschkenntnisse mindestens C1 erforderlich."
    assert req.evidence_quotes[0].translation == "German proficiency at least C1 required."
