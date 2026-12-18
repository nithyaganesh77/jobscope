"""Read and write per-site overrides without ever modifying config/sites.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml

from app.config import get_settings
from app.models.site import SiteOverride


def load_overrides(overrides_path: Optional[Path] = None) -> dict[int, SiteOverride]:
    """Load overrides keyed by integer site_id from config/sites.overrides.yaml."""
    path = overrides_path or get_settings().SITES_OVERRIDES_PATH
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("overrides", raw) if isinstance(raw, dict) else {}
    result: dict[int, SiteOverride] = {}
    for k, v in entries.items():
        try:
            site_id = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict):
            result[site_id] = SiteOverride.model_validate(v)
    return result


def save_override(
    site_id: int,
    override: SiteOverride,
    overrides_path: Optional[Path] = None,
) -> dict[int, SiteOverride]:
    """Persist a single site's access/notes override into config/sites.overrides.yaml."""
    path = overrides_path or get_settings().SITES_OVERRIDES_PATH
    existing = load_overrides(path)
    current = existing.get(site_id, SiteOverride())
    merged = SiteOverride(
        access=override.access if override.access is not None else current.access,
        notes=override.notes if override.notes is not None else current.notes,
    )
    existing[site_id] = merged
    serializable = {
        "overrides": {
            str(sid): ov.model_dump(mode="json", exclude_none=True)
            for sid, ov in sorted(existing.items())
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(serializable, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return existing
