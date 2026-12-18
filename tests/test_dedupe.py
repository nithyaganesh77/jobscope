"""Tests for deduplication, employer-verified preference, and NEW job detection."""

from app.models.eligibility import EligibilityResult, Verdict
from app.models.job import JobRecord, JobRequirements
from app.pipeline.dedupe import compute_fingerprint, dedupe_records


def test_dedupe_prefers_employer_verified_and_lists_both_sites():
    fp = compute_fingerprint("Acme Robotics", "AI Engineer", "Bengaluru, India")
    adzuna_rec = JobRecord(
        fingerprint=fp,
        sites_found_on=["Adzuna"],
        requirements=JobRequirements(
            company="Acme Robotics",
            job_title="AI Engineer",
            source_site="Adzuna",
            source_url="https://adzuna.in/job/1",
            apply_url="https://adzuna.in/job/1",
            verified_on_employer_site=False,
            location=["Bengaluru, India"],
            required_skills=["Python"],
            extraction_confidence="medium",
        ),
        eligibility=EligibilityResult(verdict=Verdict.ELIGIBLE, skills_match_percent=80.0),
    )
    greenhouse_rec = JobRecord(
        fingerprint=fp,
        sites_found_on=["Greenhouse (acmerobotics)"],
        requirements=JobRequirements(
            company="Acme Robotics",
            job_title="AI Engineer",
            source_site="Greenhouse (acmerobotics)",
            source_url="https://boards.greenhouse.io/acmerobotics/jobs/9001",
            official_url="https://boards.greenhouse.io/acmerobotics/jobs/9001",
            apply_url="https://boards.greenhouse.io/acmerobotics/jobs/9001",
            verified_on_employer_site=True,
            location=["Bengaluru, India"],
            required_skills=["Python", "FastAPI"],
            extraction_confidence="high",
        ),
        eligibility=EligibilityResult(verdict=Verdict.ELIGIBLE, skills_match_percent=100.0),
    )

    merged = dedupe_records([adzuna_rec, greenhouse_rec], seen_fingerprints=set())
    assert len(merged) == 1
    assert merged[0].requirements.verified_on_employer_site is True
    assert merged[0].is_new is True
    assert set(merged[0].sites_found_on) == {"Adzuna", "Greenhouse (acmerobotics)"}

    # Second run with same fingerprint should mark is_new=False
    second_run = dedupe_records([greenhouse_rec], seen_fingerprints={fp})
    assert second_run[0].is_new is False
