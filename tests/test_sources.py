"""Offline tests for all 15 API and RSS source adapters."""

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.config import Settings
from app.crawler.permission import DomainPolitenessGate
from app.sources import SOURCE_REGISTRY
from app.sources.adzuna import AdzunaSource
from app.sources.arbeitsagentur import ArbeitsagenturSource
from app.sources.careerjet import CareerjetSource
from app.sources.francetravail import FranceTravailSource
from app.sources.himalayas import HimalayasSource
from app.sources.jobtech_se import JobTechSESource
from app.sources.jooble import JoobleSource
from app.sources.nav_no import NavNoSource
from app.sources.reed import ReedSource
from app.sources.reliefweb import ReliefWebSource
from app.sources.remoteok import RemoteOKSource
from app.sources.remotive import RemotiveSource
from app.sources.usajobs import USAJobsSource
from app.sources.weworkremotely_rss import WeWorkRemotelyRSSSource
from app.sources.workingnomads import WorkingNomadsSource

FIXTURES = Path(__file__).parent / "fixtures"


def test_all_15_api_rss_sites_have_adapters():
    assert len(SOURCE_REGISTRY) == 15


@pytest.mark.asyncio
async def test_missing_api_key_returns_needs_api_key_status():
    empty_settings = Settings(
        ADZUNA_APP_ID="",
        ADZUNA_APP_KEY="",
        JOOBLE_API_KEY="",
        CAREERJET_AFFID="",
        USAJOBS_API_KEY="",
        USAJOBS_EMAIL="",
        REED_API_KEY="",
        FRANCETRAVAIL_CLIENT_ID="",
        FRANCETRAVAIL_CLIENT_SECRET="",
        RELIEFWEB_APPNAME="",
    )
    for sid in (5, 6, 8, 35, 44, 62, 192):
        res = await SOURCE_REGISTRY[sid].fetch("AI Engineer", settings=empty_settings)
        assert res.listings == []
        assert res.status.startswith("needs API key (")


@pytest.mark.asyncio
async def test_remote_no_key_sources_via_respx():
    remoteok_text = (FIXTURES / "remoteok.json").read_text(encoding="utf-8")
    remotive_text = (FIXTURES / "remotive.json").read_text(encoding="utf-8")
    wwr_text = (FIXTURES / "wwr.rss").read_text(encoding="utf-8")
    wn_json = [{"title": "AI Engineer", "company_name": "NomadAI", "url": "https://workingnomads.com/jobs/1", "description": "Python LLM", "location": "Worldwide"}]
    him_json = {"jobs": [{"title": "ML Engineer", "companyName": "PeakAI", "isWorldwide": True, "applicationLink": "https://peak.ai/jobs/1", "guid": "https://himalayas.app/jobs/1", "excerpt": "RAG systems"}]}

    gate = DomainPolitenessGate(domain_delay_seconds=0.0)
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://remoteok.com/api").mock(return_value=httpx.Response(200, text=remoteok_text))
        mock.get("https://remotive.com/api/remote-jobs").mock(return_value=httpx.Response(200, text=remotive_text))
        mock.get("https://weworkremotely.com/categories/remote-programming-jobs.rss").mock(return_value=httpx.Response(200, text=wwr_text))
        mock.get("https://www.workingnomads.com/api/exposed_jobs/").mock(return_value=httpx.Response(200, json=wn_json))
        mock.get("https://himalayas.app/jobs/api/search").mock(return_value=httpx.Response(200, json=him_json))

        async with httpx.AsyncClient() as client:
            r_ok = await RemoteOKSource().fetch("LLM", client=client, gate=gate)
            r_rem = await RemotiveSource().fetch("GenAI", client=client, gate=gate)
            r_wwr = await WeWorkRemotelyRSSSource().fetch("AI", client=client, gate=gate)
            r_wn = await WorkingNomadsSource().fetch("AI", client=client, gate=gate)
            r_him = await HimalayasSource().fetch("ML", client=client, gate=gate)

    assert len(r_ok.listings) == 1 and "Remote OK" in (r_ok.listings[0].attribution_html or "")
    assert len(r_rem.listings) == 1 and "Remotive" in (r_rem.listings[0].attribution_html or "")
    assert len(r_wwr.listings) == 1 and r_wwr.listings[0].company == "BotCraft"
    assert len(r_wn.listings) == 1 and r_wn.listings[0].company == "NomadAI"
    assert len(r_him.listings) == 1 and r_him.listings[0].location == "Worldwide"


def test_parse_all_remaining_source_payloads():
    adz_jobs = AdzunaSource.parse_payload(json.loads((FIXTURES / "adzuna.json").read_text(encoding="utf-8")), "in")
    assert len(adz_jobs) == 1 and adz_jobs[0].company == "Acme Robotics"

    joo_jobs = JoobleSource.parse_payload({"jobs": [{"id": 1, "title": "ML Engineer", "company": "JCorp", "location": "India", "link": "https://jooble.org/1", "snippet": "Python"}]})
    assert len(joo_jobs) == 1

    cj_jobs = CareerjetSource.parse_payload({"jobs": [{"title": "AI Engineer", "company": "CJCorp", "locations": "Chennai", "url": "https://cj.com/1", "description": "RAG"}]})
    assert len(cj_jobs) == 1

    usa_jobs = USAJobsSource.parse_payload({"SearchResult": {"SearchResultItems": [{"MatchedObjectId": "9", "MatchedObjectDescriptor": {"PositionTitle": "AI Specialist", "OrganizationName": "NASA", "PositionLocationDisplay": "Remote", "PositionURI": "https://usajobs.gov/9"}}]}})
    assert len(usa_jobs) == 1 and usa_jobs[0].verified_on_employer_site is True

    reed_jobs = ReedSource.parse_payload({"results": [{"jobId": 12, "jobTitle": "Robotics Engineer", "employerName": "UKBot", "locationName": "London", "jobUrl": "https://reed.co.uk/12", "jobDescription": "ROS 2"}]})
    assert len(reed_jobs) == 1

    ba_jobs = ArbeitsagenturSource.parse_payload({"stellenangebote": [{"refnr": "100", "titel": "KI-Ingenieur", "arbeitgeber": "Bosch", "arbeitsort": {"ort": "Stuttgart"}}]})
    assert len(ba_jobs) == 1 and ba_jobs[0].language == "de"

    ft_jobs = FranceTravailSource.parse_payload({"resultats": [{"id": "FT1", "intitule": "Ingénieur IA", "entreprise": {"nom": "Mistral"}, "lieuTravail": {"libelle": "Paris"}}]})
    assert len(ft_jobs) == 1 and ft_jobs[0].language == "fr"

    se_jobs = JobTechSESource.parse_payload({"hits": [{"id": "SE1", "headline": "AI Engineer", "employer": {"name": "Scania"}, "workplace_address": {"city": "Stockholm"}, "remote_work": False}]})
    assert len(se_jobs) == 1

    nav_jobs = NavNoSource.parse_payload({"content": [{"uuid": "NV1", "title": "AI Engineer", "description": "Python", "employer": {"name": "Equinor"}, "workLocations": [{"city": "Oslo"}]}]}, query="AI")
    assert len(nav_jobs) == 1

    rw_jobs = ReliefWebSource.parse_payload({"data": [{"id": 55, "fields": {"title": "Data Scientist", "url": "https://reliefweb.int/job/55", "source": [{"name": "UNDP"}], "country": [{"name": "Kenya"}]}}]})
    assert len(rw_jobs) == 1 and rw_jobs[0].company == "UNDP"
