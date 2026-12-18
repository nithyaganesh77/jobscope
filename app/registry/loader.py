"""Load config/sites.yaml and merge runtime overrides and SQLite health."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml

from app.config import get_settings
from app.models.site import SiteEntry, SiteView
from app.registry.overrides import load_overrides
from app.storage.db import Database


def load_sites(
    sites_path: Optional[Path] = None,
    overrides_path: Optional[Path] = None,
    db: Optional[Database] = None,
) -> list[SiteView]:
    """Load all 210 sites from config/sites.yaml, merging overrides and last health."""
    cfg = get_settings()
    s_path = sites_path or cfg.SITES_YAML_PATH
    o_path = overrides_path or cfg.SITES_OVERRIDES_PATH

    raw = yaml.safe_load(s_path.read_text(encoding="utf-8")) or {}
    raw_sites = raw.get("sites", [])
    overrides = load_overrides(o_path)
    health_map = db.get_all_site_health() if db is not None else {}

    sites: list[SiteView] = []
    for item in raw_sites:
        entry = SiteEntry.model_validate(item)
        ov = overrides.get(entry.id)
        access = ov.access if (ov and ov.access is not None) else entry.access
        notes = ov.notes if (ov and ov.notes is not None) else entry.notes
        health = health_map.get(entry.id, {})
        sites.append(
            SiteView(
                id=entry.id,
                name=entry.name,
                url=entry.url,
                region=entry.region,
                country=entry.country,
                category=entry.category,
                lang=entry.lang,
                access=access,
                notes=notes,
                api=entry.api,
                deep_link=entry.deep_link,
                overridden=ov is not None,
                last_status=health.get("last_status"),
                last_run_at=health.get("last_run_at"),
                last_jobs_found=int(health.get("last_jobs_found", 0) or 0),
            )
        )
    return sites


def get_site_by_id(
    site_id: int,
    sites_path: Optional[Path] = None,
    overrides_path: Optional[Path] = None,
    db: Optional[Database] = None,
) -> Optional[SiteView]:
    """Return a single SiteView by ID, or None if not found."""
    for site in load_sites(sites_path=sites_path, overrides_path=overrides_path, db=db):
        if site.id == site_id:
            return site
    return None
