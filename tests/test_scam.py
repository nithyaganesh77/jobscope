"""Tests for scam and safety caution detection."""

from pathlib import Path

from app.models.job import CompensationReq, ExperienceReq, JobRequirements
from app.pipeline.scam import detect_scam_rules

FIXTURES = Path(__file__).parent / "fixtures"


def test_scam_fixture_flags_fee_and_whatsapp():
    raw = (FIXTURES / "jd_scam.txt").read_text(encoding="utf-8")
    req = JobRequirements(
        company="Unknown",
        job_title="Data & AI Trainee",
        source_site="Paste JD",
        source_url="",
        apply_url="",
        experience=ExperienceReq(min_years=0),
        compensation=CompensationReq(min=250000, currency="INR", period="month", text="Rs 250000 per month"),
        how_to_apply="Contact HR on WhatsApp only at +91 9876543210 or email hr.careers@gmail.com.",
    )
    flags = detect_scam_rules(req, raw)
    joined = " | ".join(flags).lower()
    assert "fee" in joined
    assert "whatsapp" in joined
    assert "free personal email" in joined
    assert "no verified company name" in joined
    assert "no interview" in joined
    assert "passport" in joined
