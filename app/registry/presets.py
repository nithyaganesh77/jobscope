"""Site presets for quick site selection in UI and CLI."""

from __future__ import annotations

from typing import Optional

from app.models.site import AccessMode, SiteView

PRESET_DEFINITIONS: list[dict[str, str]] = [
    {
        "id": "india",
        "name": "India",
        "description": "India job boards plus global aggregators supporting India",
    },
    {
        "id": "remote_worldwide",
        "name": "Remote worldwide",
        "description": "Global remote & startup boards",
    },
    {
        "id": "visa_sponsorship",
        "name": "Visa sponsorship",
        "description": "Visa/relocation boards plus selected target countries",
    },
    {
        "id": "ai_robotics",
        "name": "AI / Robotics boards",
        "description": "Specialized AI, robotics, and engineering boards",
    },
    {
        "id": "research_un",
        "name": "Research & UN",
        "description": "International organizations, UN agencies, and academic/research boards",
    },
    {
        "id": "api_only",
        "name": "API sites only",
        "description": "Official API & RSS sites (fastest and most reliable)",
    },
]


def list_presets() -> list[dict[str, str]]:
    """Return available UI/CLI preset metadata."""
    return list(PRESET_DEFINITIONS)


def get_preset_site_ids(
    preset_id: str,
    sites: list[SiteView],
    countries: Optional[list[str]] = None,
) -> list[int]:
    """Resolve a preset identifier into matching site IDs."""
    pid = (preset_id or "").strip().lower()
    target_countries = {c.strip().lower() for c in (countries or []) if c and c.strip()}

    if pid == "india":
        return [
            s.id
            for s in sites
            if s.region.lower() == "india"
            or (s.region.lower() == "global" and s.category == "aggregator")
        ]
    if pid in ("remote_worldwide", "remote"):
        return [s.id for s in sites if s.category == "remote_startup"]
    if pid in ("visa_sponsorship", "visa"):
        return [
            s.id
            for s in sites
            if s.category == "visa_relocation"
            or (target_countries and s.country and s.country.lower() in target_countries)
        ]
    if pid in ("ai_robotics", "ai_robotics_engineering"):
        return [s.id for s in sites if s.category == "ai_robotics_engineering"]
    if pid in ("research_un", "research_intl_org"):
        return [s.id for s in sites if s.category == "research_intl_org"]
    if pid in ("api_only", "api"):
        return [s.id for s in sites if s.access in (AccessMode.API, AccessMode.RSS)]
    return []
