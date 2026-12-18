"""Tests for role synonym expansion, title filtering, link classification, and translation caching."""

from pathlib import Path

import pytest

from app.crawler.link_classifier import classify_job_links, extract_candidate_links
from app.llm.base import FakeLLMProvider
from app.models.job import JobListing
from app.models.search import SearchRequest
from app.pipeline.filter import filter_listings
from app.pipeline.translate import expand_role_synonyms, get_translated_keywords
from app.storage.db import Database

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_filter_matches_synonym_and_excludes_senior():
    roles = expand_role_synonyms(["AI Engineer"], include_similar=True)
    assert "Machine Learning Engineer" in roles
    assert "GenAI Engineer" in roles

    req = SearchRequest(roles=["AI Engineer"], include_similar_titles=True)
    listings = [
        JobListing(title="Machine Learning Engineer II", company="Acme", url="https://a.com/1", source_site="Test"),
        JobListing(title="Senior Staff AI Engineer", company="Acme", url="https://a.com/2", source_site="Test"),
        JobListing(title="GenAI Engineer", company="CloudUS", location="Remote (US only)", work_mode="remote", url="https://a.com/3", source_site="Test"),
        JobListing(title="Accountant", company="Acme", url="https://a.com/4", source_site="Test"),
        JobListing(title="NOC Engineer", company="Acme", url="https://a.com/5", source_site="Test"),
        JobListing(title="Full-Stack Developer", company="Acme", url="https://a.com/6", source_site="Test"),
    ]
    kept = await filter_listings(listings, roles, req, home_country="India")
    titles = [j.title for j in kept]
    assert "Machine Learning Engineer II" in titles
    assert "Senior Staff AI Engineer" not in titles
    assert "GenAI Engineer" not in titles
    assert "Accountant" not in titles
    assert "NOC Engineer" not in titles
    assert "Full-Stack Developer" not in titles


@pytest.mark.asyncio
async def test_link_classifier_heuristics_and_llm():
    html = (FIXTURES / "generic_careers.html").read_text(encoding="utf-8")
    links = extract_candidate_links(html, "https://robolab.example.com/careers")
    fake = FakeLLMProvider(responses=[{"job_indexes": [0]}])
    kept = await classify_job_links(links, llm=fake)
    urls = {l.url for l in kept}
    assert "https://robolab.example.com/jobs/ai-engineer-1042" in urls
    assert "https://robolab.example.com/careers/opening/ros2-dev" in urls
    assert "https://robolab.example.com/login" not in urls


@pytest.mark.asyncio
async def test_translation_cached_per_language(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    fake = FakeLLMProvider(responses=[{"translations": ["KI-Ingenieur", "Maschinelles Lernen Ingenieur"]}])

    first = await get_translated_keywords(["AI Engineer"], "de", llm=fake, db=db)
    second = await get_translated_keywords(["AI Engineer"], "de", llm=fake, db=db)

    assert "KI-Ingenieur" in first
    assert "KI-Ingenieur" in second
    assert len(fake.calls) == 1  # second call hit SQLite cache
