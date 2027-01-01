"""Offline FastAPI endpoint tests."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.base import FakeLLMProvider
from app.main import create_app


def test_api_sites_extract_and_profile(tmp_path: Path):
    fake_llm = FakeLLMProvider(
        responses=[
            {
                "company": "NeuralForge",
                "job_title": "AI Engineer",
                "source_site": "Paste JD",
                "source_url": "",
                "apply_url": "",
                "country": "India",
                "location": ["Bengaluru"],
                "work_mode": "hybrid",
                "experience": {"min_years": 0, "max_years": 2, "text": "0-2 years"},
                "education": {"degrees": ["B.E."], "graduation_years": [2027]},
                "required_skills": ["Python", "LLMs", "FastAPI"],
                "not_mentioned": ["min_cgpa"],
                "evidence_quotes": [{"field": "experience", "quote": "0-2 years", "translation": None}],
                "extraction_confidence": "high",
            }
        ]
    )
    cfg = Settings(
        DB_PATH=tmp_path / "test.db",
        SITES_OVERRIDES_PATH=tmp_path / "sites.overrides.yaml",
        PROFILE_PATH=tmp_path / "profile.yaml",
    )
    app = create_app(settings=cfg, llm_override=fake_llm)

    with TestClient(app) as client:
        sites_resp = client.get("/api/sites")
        assert sites_resp.status_code == 200
        assert len(sites_resp.json()["sites"]) == 210

        extract_resp = client.post(
            "/api/extract",
            json={"text": "NeuralForge hiring AI Engineer in Bengaluru. 0-2 years. B.E. 2027. Skills: Python, LLMs, FastAPI."},
        )
        assert extract_resp.status_code == 200
        body = extract_resp.json()
        assert "requirements" in body
        assert "eligibility" in body
        assert body["requirements"]["company"] == "NeuralForge"
        assert body["eligibility"]["verdict"] == "Eligible"

        prof_resp = client.get("/api/profile")
        assert prof_resp.status_code == 200
        assert prof_resp.json()["home_country"] == "India"


def test_exports_and_cli_sites():
    from typer.testing import CliRunner
    from app.export import export_csv, export_json, export_markdown, export_txt
    from app.models.eligibility import EligibilityResult, Verdict
    from app.models.job import JobRecord, JobRequirements
    from jobscope.__main__ import cli

    rec = JobRecord(
        fingerprint="abc123",
        is_new=True,
        sites_found_on=["Remotive"],
        requirements=JobRequirements(
            company="OpenScale",
            job_title="GenAI Engineer",
            source_site="Remotive",
            source_url="https://remotive.com/1",
            apply_url="https://remotive.com/1",
            location=["Worldwide"],
        ),
        eligibility=EligibilityResult(verdict=Verdict.ELIGIBLE, skills_match_percent=85.0),
    )
    assert "OpenScale" in export_csv([rec])
    assert "OpenScale" in export_json([rec])
    assert "ELIGIBLE" in export_txt([rec])
    assert "| Eligible |" in export_markdown([rec])

    runner = CliRunner()
    res = runner.invoke(cli, ["sites", "--region", "India", "--access", "api,rss,auto"])
    assert res.exit_code == 0
    assert "Freshersworld" in res.stdout

