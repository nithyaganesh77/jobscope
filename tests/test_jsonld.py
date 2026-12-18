"""Tests for schema.org/JobPosting JSON-LD extraction and HTML cleaning."""

from pathlib import Path

from app.pipeline.clean import clean_html_to_text
from app.pipeline.jsonld import parse_job_posting_jsonld

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_job_posting_jsonld():
    html = (FIXTURES / "job_with_jsonld.html").read_text(encoding="utf-8")
    parsed = parse_job_posting_jsonld(html, base_url="https://horizonlabs.ai/jobs/1")
    assert parsed is not None
    assert parsed["title"] == "AI Engineer"
    assert parsed["company"] == "Horizon Labs"
    assert parsed["jobLocationType"] == "TELECOMMUTE"
    assert "India" in parsed["applicantLocationRequirements"]
    assert "United States" in parsed["applicantLocationRequirements"]
    assert parsed["baseSalary"]["currency"] == "INR"
    assert parsed["baseSalary"]["min"] == 1200000


def test_clean_html_drops_nav_and_footer():
    html = (FIXTURES / "job_with_jsonld.html").read_text(encoding="utf-8")
    text = clean_html_to_text(html)
    assert "Home | Careers" not in text
    assert "Copyright Horizon Labs" not in text
    assert "## AI Engineer" in text
    assert "- Required: Python, LLMs, RAG, FastAPI" in text
