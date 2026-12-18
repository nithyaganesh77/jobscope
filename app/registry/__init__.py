"""Site registry loader, overrides, deep-link builder, and presets."""

from app.registry.deeplinks import build_deep_link, slugify
from app.registry.loader import get_site_by_id, load_sites
from app.registry.overrides import load_overrides, save_override
from app.registry.presets import PRESET_DEFINITIONS, get_preset_site_ids, list_presets

__all__ = [
    "PRESET_DEFINITIONS",
    "build_deep_link",
    "get_preset_site_ids",
    "get_site_by_id",
    "list_presets",
    "load_overrides",
    "load_sites",
    "save_override",
    "slugify",
]
