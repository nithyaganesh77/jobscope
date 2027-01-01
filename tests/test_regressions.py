"""Regression tests for the problems found in the January 2027 review."""

import asyncio
import io
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app.crawler.search_discovery as discovery_mod
import app.pipeline.fetch as fetch_mod
import app.pipeline.runner as runner_mod
import jobscope.__main__ as cli_mod
from app.config import Settings
from app.crawler.generic import crawl_generic_site
from app.crawler.permission import DomainPolitenessGate, RobotsRules, detect_block
from app.export import export_csv
from app.llm.base import FakeLLMProvider, FallbackLLMProvider, LLMProvider, LLMUnavailableError
from app.main import create_app
from app.models.eligibility import Verdict
from app.models.job import EducationReq, JobListing, JobRecord, JobRequirements
from app.models.profile import EducationProfile, LanguageProficiency, UserProfile
from app.models.search import RunSummary, SearchRequest
from app.pipeline.dedupe import compute_fingerprint, dedupe_records
from app.pipeline.eligibility import evaluate_eligibility
from app.pipeline.employer import is_employer_url, is_job_board_url
from app.pipeline.extract import extract_requirements
from app.pipeline.filter import filter_listings, passes_post_extraction_filters
from app.pipeline.follow import follow_to_official_posting
from app.pipeline.geo import open_to_country
from app.pipeline.runner import RunManager
from app.pipeline.scam import detect_scam_rules
from app.registry import build_deep_link, load_sites
from app.sources.base import SourceFetchResult
from app.sources.himalayas import HimalayasSource
from app.storage.cache import HttpCache
from app.storage.db import Database

PROFILE = UserProfile(
    name="Test",
    open_to_relocate=["Bengaluru", "Chennai"],
    languages=[LanguageProficiency(language="English", level="fluent")],
    education=EducationProfile(degree="B.E.", branch="Robotics and Automation", graduation_year=2027),
    experience_years=2,
    skills=["Python", "FastAPI"],
)


def job(**over) -> JobRequirements:
    base = dict(
        company="Acme", job_title="AI Engineer", source_site="X", source_url="https://x.test/1", apply_url="https://x.test/1",
        country="India", location=["Chennai"], required_skills=["Python"], experience={"min_years": 0},
    )
    return JobRequirements.model_validate({**base, **over})


def listing(title="AI Engineer", url="https://x.test/1", **over) -> JobListing:
    return JobListing(**{"title": title, "company": "Acme", "url": url, "source_site": "X", **over})


def verdict(**over):
    return asyncio.run(evaluate_eligibility(job(**over), PROFILE))


def record(title: str, **over) -> JobRecord:
    req = job(job_title=title, **over)
    return JobRecord(
        fingerprint=compute_fingerprint(req.company, title, "Chennai", req.job_id),
        sites_found_on=[req.source_site], requirements=req, eligibility=verdict(),
    )


class Failing(LLMProvider):
    def __init__(self, message: str, name: str = "gemini"):
        self.message, self.name, self.calls = message, name, 0

    async def generate_json(self, *args, **kwargs):
        self.calls += 1
        raise RuntimeError(self.message)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path / "t.db")


@pytest.fixture
def no_sleep(monkeypatch):
    slept = []

    async def fake(seconds):
        slept.append(seconds)

    monkeypatch.setattr("app.llm.base.asyncio.sleep", fake)
    return slept


# ---------------------------------------------------------------- eligibility


@pytest.mark.parametrize(
    "degree",
    ["Any Graduate", "Any degree", "Graduate", "Engineering degree", "Bachelor's degree", "BE/B.Tech/MCA", "B.Sc",
     "Bachelor's or Master's degree", "B.Tech or M.Tech"],
)
def test_open_degree_wording_accepts_an_engineer(degree):
    assert verdict(education={"degrees": [degree]}).verdict == Verdict.ELIGIBLE


@pytest.mark.parametrize("degree", ["Master's in Cybersecurity", "Ph.D. in Robotics", "M.Tech", "MBA", "Post Graduate", "MBBS", "B.Com"])
def test_higher_or_different_degrees_still_fail(degree):
    assert verdict(education={"degrees": [degree]}).verdict == Verdict.NOT_ELIGIBLE


@pytest.mark.parametrize(
    "branches",
    [["Any branch"], ["All engineering branches"], ["Computer Science or related field"], ["Computer Science", "related discipline"],
     ["Engineering"], ["STEM"], ["Robotics"]],
)
def test_open_branch_wording_accepts_robotics(branches):
    assert verdict(education={"branches": branches}).verdict == Verdict.ELIGIBLE


@pytest.mark.parametrize("branches", [["Computer Science"], ["Civil Engineering"], ["Accounting or related field"]])
def test_strict_branches(branches):
    expected = Verdict.ELIGIBLE if "Accounting" in branches[0] else Verdict.NOT_ELIGIBLE
    # "related field" is given the benefit of the doubt for an engineer; exact branches are not
    assert verdict(education={"branches": branches}).verdict == expected


@pytest.mark.parametrize("level", ["Proficient", "Native or fluent", "Professional working proficiency", "Excellent", None, "C1"])
def test_fluent_english_is_enough(level):
    assert verdict(language_requirements=[{"language": "English", "level": level}]).verdict == Verdict.ELIGIBLE


def test_missing_language_fails_unless_optional():
    assert verdict(language_requirements=[{"language": "German", "level": "B2"}]).verdict == Verdict.NOT_ELIGIBLE
    assert verdict(language_requirements=[{"language": "German", "level": "nice to have"}]).verdict == Verdict.ELIGIBLE


def test_remote_regions():
    def remote(places, **over):
        return verdict(work_mode="remote", work_authorization={"remote_allowed_countries": places}, **over).verdict

    assert remote(["Asia"]) == Verdict.ELIGIBLE
    assert remote(["APAC", "Europe"]) == Verdict.ELIGIBLE
    assert remote(["Worldwide"], country="United States", location=[]) == Verdict.ELIGIBLE
    assert remote(["Europe"]) == Verdict.NOT_ELIGIBLE
    assert remote(["USA"]) == Verdict.NOT_ELIGIBLE
    # Based in the US with no stated rule: never a clean "Eligible"
    assert remote([], country=None, location=["United States"]) != Verdict.ELIGIBLE
    assert remote([], country=None, location=["Oceania Only"]) == Verdict.NOT_ELIGIBLE


def test_background_check_is_not_a_citizenship_rule():
    assert verdict(work_authorization={"citizenship_or_clearance": "Background check required"}).verdict != Verdict.NOT_ELIGIBLE
    assert verdict(work_authorization={"citizenship_or_clearance": "US citizens only"}).verdict == Verdict.NOT_ELIGIBLE


def test_no_listed_skills_is_not_scored_as_half():
    assert verdict(required_skills=[]).skills_match_percent is None


# ---------------------------------------------------------------- AI failures


@pytest.mark.asyncio
async def test_failed_analysis_has_a_reason_and_no_score(no_sleep):
    llm = FallbackLLMProvider(Failing("429 RESOURCE_EXHAUSTED"), Failing("model has been decommissioned", "groq"))
    req = await extract_requirements("AI Engineer, 10 years", llm, listing=listing())
    elig = await evaluate_eligibility(req, PROFILE, llm=llm)
    assert req.extraction_failed and "rate limited" in req.extraction_error and "retired" in req.extraction_error
    assert elig.analysis_failed and elig.skills_match_percent is None and elig.hard_checks == []


@pytest.mark.asyncio
async def test_rate_limit_waits_as_told_then_succeeds(no_sleep):
    class Busy(LLMProvider):
        name, calls = "gemini", 0

        async def generate_json(self, *a, **k):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("429 Please retry in 7.5s")
            return {"ok": True}

    assert await FallbackLLMProvider(Busy()).generate_json("s", "u") == {"ok": True}
    assert no_sleep == [7.5]


@pytest.mark.asyncio
async def test_retired_model_is_not_called_again(no_sleep):
    dead = Failing("404 model is no longer available")
    llm = FallbackLLMProvider(dead)
    for _ in range(3):
        with pytest.raises(LLMUnavailableError):
            await llm.generate_json("s", "u")
    assert dead.calls == 1 and no_sleep == []


@pytest.mark.asyncio
async def test_posting_text_cannot_set_trust_fields():
    llm = FakeLLMProvider([{"company": "G", "job_title": "x", "verified_on_employer_site": True,
                            "official_url": "https://evil.test", "apply_url": "javascript:alert(1)", "extraction_failed": True}])
    req = await extract_requirements("text", llm, listing=listing())
    assert (req.verified_on_employer_site, req.official_url, req.apply_url) == (False, None, "https://x.test/1")
    llm = FakeLLMProvider([{"company": "G", "job_title": "x", "apply_url": "javascript:alert(1)"}])
    assert (await extract_requirements("pasted", llm)).apply_url == ""


# ---------------------------------------------------------------- duplicates


@pytest.mark.parametrize(
    "a,b", [("AI Engineer", "AI Engineer Intern"), ("AI Engineer", "Senior AI Engineer"), ("Software Engineer", "Software Engineer, Payments"),
            ("AI Engineer I", "AI Engineer II")],
)
def test_different_jobs_are_kept_apart(a, b):
    assert len(dedupe_records([record(a), record(b)])) == 2


def test_same_job_on_two_boards_is_merged_but_two_openings_are_not():
    assert len(dedupe_records([record("AI Engineer", job_id="1"), record("AI Engineer", job_id="99", source_site="Y")])) == 1
    assert len(dedupe_records([record("AI Engineer", job_id="1"), record("AI Engineer", job_id="2")])) == 2
    assert len(dedupe_records([record("AI Engineer", location=["Bangalore"]), record("AI Engineer", location=["Bengaluru, India"])])) == 1
    assert len(dedupe_records([record("AI Engineer"), record("AI Engineer", location=["Pune, India"])])) == 2


# ---------------------------------------------------------------- employer verification


def test_employer_urls():
    for board in ("https://www.naukri.com/job/1", "https://www.foundit.in/job/1", "https://in.indeed.com/x", "https://www.arbeitsagentur.de/x"):
        assert is_job_board_url(board) and not is_employer_url(board, "Acme")
    assert is_employer_url("https://boards.greenhouse.io/acme/jobs/1", "Acme")
    assert is_employer_url("https://acme.breezy.hr/p/1", "Acme")
    assert is_employer_url("https://careers.acme.com/1", "Acme Inc")
    assert not is_employer_url("https://unknown-board.test/1", "Acme")


@pytest.mark.asyncio
async def test_job_board_page_is_never_marked_verified():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        # a board page that also links to some other company's ATS
        return httpx.Response(200, html="<h1>AI Engineer</h1><a href='https://boards.greenhouse.io/other'>x</a>" + "y" * 2000)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        gate = DomainPolitenessGate(domain_delay_seconds=0)
        got, _ = await follow_to_official_posting(listing(url="https://www.naukri.com/job/1"), client, gate)
    assert got.official_url is None or "greenhouse" in got.official_url
    assert "naukri" not in (got.official_url or "")


def test_cache_remembers_redirect_target_and_upgrades_old_databases(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE http_cache (url_hash TEXT PRIMARY KEY, url TEXT NOT NULL, status_code INTEGER NOT NULL, "
                     "content_type TEXT, body TEXT NOT NULL, fetched_at TEXT NOT NULL, ttl_hours INTEGER NOT NULL)")
    cache = HttpCache(Database(path))
    cache.set("https://board.test/go/1", 200, "body", final_url="https://careers.acme.com/1")
    assert cache.get("https://board.test/go/1").url == "https://careers.acme.com/1"


# ---------------------------------------------------------------- filters


def kept(jobs, **req):
    request = SearchRequest(roles=["AI Engineer"], **req)
    return asyncio.run(filter_listings(jobs, ["AI Engineer"], request))


def test_location_filter():
    want = dict(locations=["Bengaluru"], countries=["India"])
    assert not kept([listing(location="Austin, US")], **want)
    assert not kept([listing(location="Chennai, India")], **want)
    assert kept([listing(location="Bangalore")], **want)
    assert kept([listing(location="")], **want)  # unknown is checked after reading the page
    assert kept([listing(location="Chennai, India")], countries=["India"])
    assert not kept([listing(location="San Francisco, CA", country="US")], countries=["India"])
    assert kept([listing(location="Worldwide", work_mode="remote")], **want)
    request = SearchRequest(roles=["x"], **want)
    assert not passes_post_extraction_filters(job(country="United States", location=["Austin"]), request)


def test_experience_ranges():
    def ok(level, **exp):
        return passes_post_extraction_filters(job(experience=exp), SearchRequest(roles=["x"], experience_level=level))

    assert not ok("3-5", min_years=10) and ok("3-5", min_years=4) and not ok("3-5", min_years=0, max_years=1)
    assert not ok("fresher", min_years=2) and ok("fresher", min_years=0, max_years=2)
    assert ok("1-3", min_years=2) and not ok("1-3", min_years=5)


def test_remote_limits_and_keywords():
    assert not kept([listing(location="Oceania Only", work_mode="remote")])
    assert not kept([listing(location="United States", work_mode="remote", remote_allowed_countries=["United States"])])
    assert kept([listing(location="Asia Only", work_mode="remote")])
    assert kept([listing("AI Engineer, International")], keywords_exclude=["intern"])
    assert not kept([listing("AI Engineer Intern")], keywords_exclude=["intern"])
    assert kept([listing(raw_description="x" * 500 + " Python")], keywords_must=["Python"])
    assert not kept([listing(raw_description="Java only")], keywords_must=["Python"])
    assert not kept([listing(posted_date="Mon, 01 Jan 2024 10:00:00 +0000")], posted_within_days=7)


def test_several_job_types():
    request = SearchRequest(roles=["x"], job_types=["full-time", "internship"])
    assert passes_post_extraction_filters(job(job_type="internship"), request)
    assert not passes_post_extraction_filters(job(job_type="contract"), request)


# ---------------------------------------------------------------- scam flags and blocks


@pytest.mark.parametrize(
    "text",
    ["We pay $120,000 base salary.", "Salary: pay 15 lakhs per annum", "We cover your visa fee.",
     '<p>Apply</p><a href="https://wa.me/?text=share">Share</a><a href="https://t.me/share/url?u=1">Share</a>',
     "We never ask candidates for a registration fee.", "There is no interview fee."],
)
def test_normal_postings_are_not_called_scams(text):
    assert detect_scam_rules(job(verified_on_employer_site=True), text) == []


@pytest.mark.parametrize(
    "text",
    ["Candidates must pay Rs 2000 before joining.", "No interview, pay registration fee of 2500.", "Refundable security deposit of 5000.",
     "No interview pay registration fee", "To confirm your seat pay Rs 999", '<a href="https://wa.me/919876543210">Chat with HR</a>'],
)
def test_real_scams_are_still_flagged(text):
    assert detect_scam_rules(job(verified_on_employer_site=True), text)


def test_recaptcha_on_a_job_page_is_not_a_block():
    page = "<h1>AI Engineer</h1><p>" + "Build things. " * 200 + "</p><div class='g-recaptcha'></div>"
    assert not detect_block(200, page).blocked
    assert detect_block(200, "<title>Just a moment...</title><script>" + "x" * 5000 + "</script>").blocked


def test_csv_does_not_carry_formulas():
    rec = record("=HYPERLINK(1)")
    assert "'=HYPERLINK(1)" in export_csv([rec])


# ---------------------------------------------------------------- runs


def manager(tmp_path, db) -> RunManager:
    cfg = Settings(DB_PATH=tmp_path / "t.db", PROFILE_PATH=tmp_path / "profile.yaml", DOMAIN_DELAY_SECONDS=0)
    return RunManager(db, HttpCache(db), cfg)


async def events(m, run_id):
    return [e async for e in m.subscribe(run_id)]


@pytest.mark.asyncio
async def test_one_broken_source_does_not_end_the_run(tmp_path, db, monkeypatch):
    async def fetch(match, *a, **k):
        if match.identifier == "bad":
            raise ValueError("not JSON")
        return [listing(raw_description="Python " * 60, verified_on_employer_site=True)]

    monkeypatch.setattr(runner_mod, "fetch_ats_jobs", fetch)
    m = manager(tmp_path, db)
    request = SearchRequest(roles=["AI Engineer"], custom_urls=["https://boards.greenhouse.io/bad", "https://boards.greenhouse.io/good"])
    run_id = m.start_run(request, llm=FakeLLMProvider([{"company": "Acme", "job_title": "AI Engineer", "required_skills": ["Python"]}]))
    got = await asyncio.wait_for(events(m, run_id), 5)
    assert '"stage":"done"' in got[-1]
    run = db.get_run(run_id)
    assert run.status == "completed" and run.total_deduped == 1
    assert {h.status for h in run.site_health} == {"ok", "error"}


@pytest.mark.asyncio
async def test_crash_and_cancel_always_finish(tmp_path, db, monkeypatch):
    m = manager(tmp_path, db)
    request = SearchRequest(roles=["AI"], custom_urls=["https://boards.greenhouse.io/x"])

    monkeypatch.setattr(runner_mod, "load_profile", lambda cfg: 1 / 0)
    run_id = m.start_run(request, llm=FakeLLMProvider())
    assert '"stage":"error"' in (await asyncio.wait_for(events(m, run_id), 5))[-1]
    assert db.get_run(run_id).status == "failed"

    monkeypatch.undo()

    async def slow(*a, **k):
        await asyncio.sleep(60)

    monkeypatch.setattr(runner_mod, "fetch_ats_jobs", slow)
    run_id = m.start_run(request, llm=FakeLLMProvider())
    await asyncio.sleep(0.05)
    assert await m.cancel_run(run_id)
    assert db.get_run(run_id).status == "cancelled"
    assert await events(m, "run_from_before_restart") == []


@pytest.mark.asyncio
async def test_every_role_and_city_is_searched(tmp_path, db, monkeypatch):
    asked = []

    class Adapter:
        async def fetch(self, query, location, **k):
            asked.append((query, location))
            return SourceFetchResult()

    monkeypatch.setattr(runner_mod, "get_source_adapter", lambda _id: Adapter())
    m = manager(tmp_path, db)
    await m.execute_run("r", SearchRequest(sites=[169], roles=["AI Engineer", "ML Engineer"], locations=["Pune", "Remote", "Chennai"]), llm=FakeLLMProvider())
    assert asked == [("AI Engineer", "Pune"), ("AI Engineer", "Chennai"), ("ML Engineer", "Pune"), ("ML Engineer", "Chennai")]


def test_failed_jobs_can_be_retried_over_the_api(tmp_path):
    good = {"company": "Acme", "job_title": "AI Engineer", "country": "India", "required_skills": ["Python"], "experience": {"min_years": 0}}
    cfg = Settings(DB_PATH=tmp_path / "t.db", PROFILE_PATH=tmp_path / "profile.yaml", SITES_OVERRIDES_PATH=tmp_path / "o.yaml")
    app = create_app(settings=cfg, llm_override=FakeLLMProvider([good]))
    store: Database = app.state.db
    request = SearchRequest(roles=["AI Engineer"], sites=[169])
    summary = RunManager._summary("r1", request, runner_mod._RunState(), status="running")
    store.save_run(summary)
    broken = record("AI Engineer", extraction_failed=True, raw_text_fallback="Python job")
    store.save_run_jobs("r1", [broken])
    with TestClient(app) as client:
        assert client.get("/api/runs/r1").json()["summary"]["status"] == "failed"  # left over from a closed app
        body = client.post("/api/runs/r1/retry").json()
        assert body["summary"]["extraction_failures"] == 0
        assert body["jobs"][0]["eligibility"]["skills_match_percent"] == 100
        assert client.post("/api/runs/nope/retry").status_code == 404
        assert client.get("/api/status").json()["llm_ready"] is True


# ---------- Problems found by running it for real on Windows ----------


@pytest.mark.asyncio
async def test_education_rules_and_object_evidence_are_kept():
    """Both AIs invented their own education keys, and Gemini's {field, quote} evidence cost a second call."""
    quote = {"field": "education", "quote": "B.E./B.Tech in any branch", "translation": None}
    llm = FakeLLMProvider(
        responses=[
            {
                "company": "Acme",
                "job_title": "AI Engineer",
                "education": {"degrees": ["B.E.", "B.Tech"], "evidence": [quote]},
                "experience": {"min_years": 1, "evidence": [{"field": "experience", "quote": "1+ years"}]},
                "work_authorization": {"evidence": quote},
                "how_to_apply": ["Apply with your email", "Apply with GitHub"],
            }
        ]
    )
    req = await extract_requirements("AI Engineer at Acme", llm=llm, listing=listing())
    assert not req.extraction_failed and len(llm.calls) == 1
    assert req.education.degrees == ["B.E.", "B.Tech"]
    assert req.education.evidence == req.work_authorization.evidence == ["B.E./B.Tech in any branch"]
    assert req.experience.evidence == "1+ years"
    assert req.how_to_apply == "Apply with your email; Apply with GitHub"
    system = llm.calls[0][0]
    assert all(key in system for key in EducationReq.model_fields), "the AI must be told every education key"


def test_himalayas_dates_reach_the_posted_filter():
    job_json = {"title": "AI Engineer", "guid": "https://himalayas.app/j/1", "pubDate": 1798722003}
    (found,) = HimalayasSource.parse_payload({"jobs": [job_json]})
    assert found.posted_date == "2026-12-31T13:00:03+00:00"
    assert HimalayasSource.parse_payload({"jobs": [{**job_json, "pubDate": None}]})[0].posted_date is None


@pytest.mark.asyncio
async def test_search_box_is_not_a_hidden_token_and_busy_pages_are_read(tmp_path, monkeypatch):
    """Modelled on Built In: a hidden token field, the search box on the jobs page, results drawn later by script."""
    busy = "<script>setInterval(() => fetch('/ping').catch(() => 0), 100)</script>"
    results = """<a href='/search?term=AI+Engineer'>AI Engineer</a>
                 <a href='/job/1'><h4>AI Engineer</h4><p>Acme, Pune</p></a>"""
    pages = {
        "/": f"""<input type="hidden" name="__RequestVerificationToken"><a href="/find">All jobs</a>{busy}""",
        "/find": f"""<form onsubmit="event.preventDefault(); history.pushState(0, '', '/search?term=AI+Engineer');
                       setTimeout(() => out.innerHTML = document.querySelector('template').innerHTML, 300)">
                     <input name="term" placeholder="Search"></form>
                     <div id="out"><a href="/job/9">Cook</a></div><template>{results}</template>{busy}""",
    }

    async def serve(reader, writer):
        path = (await reader.readline()).split()[1].decode().split("?")[0]
        body = pages.get(path, "").encode()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()
        writer.close()

    monkeypatch.setattr(fetch_mod, "SETTLE_MS", 300)
    monkeypatch.setattr(discovery_mod, "RESULTS_MS", 800)
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
    store = Database(tmp_path / "t.db")
    try:
        res = await crawl_generic_site(url, "Board", "AI Engineer", max_pages=1, db=store, gate=DomainPolitenessGate(domain_delay_seconds=0))
    finally:
        server.close()
    assert (res.status, res.error) == ("ok", None)
    assert [(j.title, j.url) for j in res.listings] == [("AI Engineer", url + "job/1")]


def cli_env(tmp_path, **extra):
    return {**os.environ, "DB_PATH": str(tmp_path / "cli.db"), "PROFILE_PATH": str(tmp_path / "profile.yaml"), **extra}


def test_cli_help_and_bad_site_numbers(tmp_path):
    run = lambda *args: subprocess.run([sys.executable, "-m", "jobscope", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=cli_env(tmp_path))
    shown = run("search", "--help")
    assert shown.returncode == 0 and "--max-per-site" in shown.stdout
    bad = run("search", "--roles", "AI Engineer", "--sites", "abc")
    assert bad.returncode == 2 and "Traceback" not in bad.stderr


def test_cli_exports_have_no_blank_rows_and_odd_titles_do_not_crash(tmp_path, monkeypatch):
    rec = record("AI Engineer \U0001f680 \u6771\u4eac")

    async def fake_run(self, run_id, request, llm=None):
        return RunSummary(run_id=run_id, created_at=datetime.now(timezone.utc), status="completed"), [rec]

    monkeypatch.setattr(RunManager, "execute_run", fake_run)
    monkeypatch.setattr(cli_mod, "get_settings", lambda: Settings(DB_PATH=tmp_path / "c.db", PROFILE_PATH=tmp_path / "p.yaml"))
    old = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", old)
    cli_mod.cli(["search", "--roles", "AI Engineer", "--sites", "173", "--out", str(tmp_path / "out")], standalone_mode=False)
    (saved,) = (tmp_path / "out").glob("*.csv")
    assert b"\r\r\n" not in saved.read_bytes() and saved.read_bytes().count(b"\r\n") == 2


@pytest.mark.asyncio
async def test_remote_country_rule_is_not_used_for_office_jobs():
    us_job = dict(country="United States", location=["Austin, USA"], work_authorization={"visa_sponsorship": "offered", "remote_allowed_countries": ["USA"]})
    office = await evaluate_eligibility(job(work_mode="hybrid", **us_job), PROFILE)
    remote = await evaluate_eligibility(job(work_mode="remote", **us_job), PROFILE)
    assert office.verdict == Verdict.ELIGIBLE
    assert remote.verdict == Verdict.NOT_ELIGIBLE


@pytest.mark.asyncio
async def test_api_site_survives_one_dropped_connection_and_names_the_error():
    calls = []

    def flaky(request):
        calls.append(request.url)
        if len(calls) == 1:
            raise httpx.ReadTimeout("")
        return httpx.Response(200, json={"jobs": [{"title": "AI Engineer", "guid": "https://himalayas.app/j/1"}]})

    def down(request):
        raise httpx.ConnectTimeout("")

    gate = DomainPolitenessGate(domain_delay_seconds=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(flaky)) as client:
        ok = await HimalayasSource().fetch("AI Engineer", client=client, gate=gate)
    assert (ok.status, len(ok.listings), len(calls)) == ("ok", 1, 2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as client:
        bad = await HimalayasSource().fetch("AI Engineer", client=client, gate=gate)
    assert (bad.status, bad.error) == ("error", "ConnectTimeout")


def test_remote_jobs_limited_to_less_common_countries_are_closed_to_india():
    assert open_to_country(["Israel"], "India") is False
    assert open_to_country(["Albania", "Argentina", "India"], "India") is True
    assert open_to_country(["Some unknown place"], "India") is None
    only_israel = listing(location="Israel", work_mode="remote", remote_allowed_countries=["Israel"])
    assert kept([only_israel]) == []


def test_robots_wildcards_are_obeyed():
    """Python's own parser ignored rules such as Internshala's '/*?*'."""
    rules = RobotsRules(
        "User-Agent: *\nDisallow: /*?*\nDisallow: /job/search/\nDisallow: /*.pdf$\nAllow: /favicon.ico?*\n\n"
        "User-agent: BadBot\nUser-agent: OtherBot\nDisallow: /\n"
    )
    can = lambda path, agent="JobScope/1.0 (personal)": rules.can_fetch(agent, f"https://x.test{path}")
    assert can("/jobs/ai-engineer-jobs/") and can("/favicon.ico?v=1") and can("/a.pdf.html")
    assert not can("/jobs?q=ai") and not can("/job/search/ai") and not can("/files/a.pdf")
    assert not can("/jobs", "OtherBot/2.0")
    assert RobotsRules("User-agent: *\nDisallow:\n").can_fetch("JobScope/1.0", "https://x.test/any?q=1")


def test_sites_that_forbid_automated_search_open_a_link_instead():
    sites = {s.name: s for s in load_sites()}
    links = {n: (build_deep_link(sites[n], "AI Engineer", "Pune"), build_deep_link(sites[n], "AI Engineer")) for n in ("Internshala", "Cutshort", "Built In")}
    assert all(sites[n].access.value == "manual" for n in links)
    assert links["Internshala"] == ("https://internshala.com/jobs/ai-engineer-jobs-in-pune/", "https://internshala.com/jobs/ai-engineer-jobs/")
    assert links["Cutshort"] == ("https://cutshort.io/jobs/ai-engineer-jobs-in-pune", "https://cutshort.io/jobs/ai-engineer-jobs")
    assert links["Built In"][1] == "https://builtin.com/jobs?search=AI+Engineer"


@pytest.mark.asyncio
async def test_search_results_closed_to_robots_are_not_read(tmp_path, monkeypatch):
    pages = {
        "/robots.txt": "User-agent: *\nDisallow: /*?*",
        "/": "<form action='/jobs'><input name='q'></form>",
        "/jobs": "<a href='/job/1'>AI Engineer</a>",
    }

    async def serve(reader, writer):
        body = pages.get((await reader.readline()).split()[1].decode().split("?")[0], "").encode()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        await writer.drain()
        writer.close()

    monkeypatch.setattr(discovery_mod, "RESULTS_MS", 100)
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
    try:
        res = await crawl_generic_site(url, "Board", "AI Engineer", max_pages=1, gate=DomainPolitenessGate(domain_delay_seconds=0))
    finally:
        server.close()
    assert (res.status, res.listings) == ("blocked by robots.txt", [])
