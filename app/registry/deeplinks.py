"""Deep-link template builder for manual and blocked sites."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from app.models.site import SiteEntry


def slugify(text: str) -> str:
    """Convert text to lowercase-hyphenated slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower())
    return cleaned.strip("-")


def build_deep_link(site: SiteEntry, query: str, location: str = "") -> str:
    """Populate site.deep_link placeholders or fall back to site.url."""
    if not site.deep_link:
        return site.url

    q_clean = (query or "").strip()
    loc_clean = (location or "").strip()

    q_enc = quote_plus(q_clean)
    loc_enc = quote_plus(loc_clean)
    q_slug = slugify(q_clean)
    loc_slug = slugify(loc_clean)

    template = site.deep_link
    if not loc_slug:
        # Avoid broken trailing `-in-` or `/in-` when location is omitted
        template = template.replace("-jobs-in-{loc_slug}", "-jobs").replace("/in-{loc_slug}", "")

    return (
        template.replace("{q}", q_enc)
        .replace("{loc}", loc_enc)
        .replace("{q_slug}", q_slug)
        .replace("{loc_slug}", loc_slug)
    )
