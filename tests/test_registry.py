"""Tests for site registry, presets, overrides, and deep links."""

from pathlib import Path

from app.models.profile import UserProfile
from app.models.site import AccessMode, SiteOverride
from app.registry import build_deep_link, get_preset_site_ids, get_site_by_id, load_sites, save_override, slugify


def test_registry_loads_210_sites():
    sites = load_sites()
    assert len(sites) == 210
    assert sites[0].id == 1
    assert sites[0].name == "LinkedIn"
    assert sites[-1].id == 210


def test_presets_return_expected_ids():
    sites = load_sites()

    india_ids = get_preset_site_ids("india", sites)
    assert 10 in india_ids  # Naukri
    assert 8 in india_ids   # Adzuna (Global aggregator)
    assert 1 in india_ids   # LinkedIn (Global aggregator)

    remote_ids = get_preset_site_ids("remote_worldwide", sites)
    assert {167, 168, 169, 172, 173}.issubset(set(remote_ids))

    visa_ids = get_preset_site_ids("visa_sponsorship", sites, countries=["Germany"])
    assert 175 in visa_ids
    assert 176 in visa_ids
    assert 60 in visa_ids  # Germany

    ai_ids = get_preset_site_ids("ai_robotics", sites)
    assert 177 in ai_ids
    assert 178 in ai_ids

    research_ids = get_preset_site_ids("research_un", sites)
    assert 184 in research_ids
    assert 192 in research_ids

    api_ids = get_preset_site_ids("api_only", sites)
    assert len(api_ids) == 15
    assert 167 in api_ids
    assert 168 in api_ids


def test_deep_links_placeholders():
    sites = load_sites()
    linkedin = next(s for s in sites if s.id == 1)
    naukri = next(s for s in sites if s.id == 10)
    glassdoor = next(s for s in sites if s.id == 3)

    assert slugify("AI Engineer") == "ai-engineer"
    li_url = build_deep_link(linkedin, "AI Engineer", "Bengaluru, India")
    assert "keywords=AI+Engineer" in li_url
    assert "location=Bengaluru%2C+India" in li_url

    nk_url = build_deep_link(naukri, "AI Engineer", "Bengaluru")
    assert nk_url == "https://www.naukri.com/ai-engineer-jobs-in-bengaluru"

    nk_no_loc = build_deep_link(naukri, "AI Engineer", "")
    assert nk_no_loc == "https://www.naukri.com/ai-engineer-jobs"

    gd_url = build_deep_link(glassdoor, "AI Engineer", "India")
    assert gd_url == glassdoor.url


def test_overrides_do_not_modify_sites_yaml(tmp_path: Path):
    ov_path = tmp_path / "sites.overrides.yaml"
    save_override(11, SiteOverride(access=AccessMode.MANUAL, notes="custom note"), overrides_path=ov_path)
    site = get_site_by_id(11, overrides_path=ov_path)
    assert site is not None
    assert site.access == AccessMode.MANUAL
    assert site.notes == "custom note"
    assert site.overridden is True


def test_profile_flattens_comma_skills():
    p = UserProfile(
        name="Test",
        skills=["Python, TypeScript, SQL", "FastAPI, Python"],
    )
    assert p.skills == ["Python", "TypeScript", "SQL", "FastAPI"]
