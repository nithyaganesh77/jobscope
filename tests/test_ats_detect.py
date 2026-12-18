"""Tests for ATS detection and public JSON payload parsing."""

import json
from pathlib import Path

from app.ats.detect import detect_ats
from app.ats.greenhouse import parse_greenhouse_payload
from app.ats.lever import parse_lever_payload
from app.ats.workday import parse_workday_payload

FIXTURES = Path(__file__).parent / "fixtures"


def test_detect_ats_from_urls_and_iframes():
    gh = detect_ats("https://boards.greenhouse.io/acmerobotics")
    assert gh is not None and gh.ats == "greenhouse" and gh.identifier == "acmerobotics"

    lv = detect_ats("https://jobs.lever.co/novabot")
    assert lv is not None and lv.ats == "lever" and lv.identifier == "novabot"

    ab = detect_ats("https://jobs.ashbyhq.com/cohere")
    assert ab is not None and ab.ats == "ashby" and ab.identifier == "cohere"

    sr = detect_ats("https://jobs.smartrecruiters.com/Bosch")
    assert sr is not None and sr.ats == "smartrecruiters" and sr.identifier == "Bosch"

    wd = detect_ats("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")
    assert wd is not None and wd.ats == "workday" and wd.identifier == "nvidia"
    assert wd.extra["site"] == "NVIDIAExternalCareerSite"

    iframe_html = '<html><body><iframe src="https://boards.greenhouse.io/embed/job_board?for=sarvam"></iframe></body></html>'
    embedded = detect_ats("https://example.com/careers", html=iframe_html)
    assert embedded is not None and embedded.ats == "greenhouse" and embedded.identifier == "sarvam"


def test_parse_ats_fixtures():
    gh_data = json.loads((FIXTURES / "greenhouse.json").read_text(encoding="utf-8"))
    gh_jobs = parse_greenhouse_payload(gh_data, "acmerobotics")
    assert len(gh_jobs) == 1
    assert gh_jobs[0].verified_on_employer_site is True
    assert gh_jobs[0].title == "Junior AI Engineer"

    lv_data = json.loads((FIXTURES / "lever.json").read_text(encoding="utf-8"))
    lv_jobs = parse_lever_payload(lv_data, "novabot")
    assert len(lv_jobs) == 1
    assert lv_jobs[0].work_mode == "remote"

    wd_data = json.loads((FIXTURES / "workday.json").read_text(encoding="utf-8"))
    wd_jobs = parse_workday_payload(wd_data, "acme.wd5.myworkdayjobs.com", "acme", "External")
    assert len(wd_jobs) == 1
    assert wd_jobs[0].job_id == "R-1001"
