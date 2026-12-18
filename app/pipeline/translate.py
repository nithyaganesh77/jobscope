"""Role synonym expansion and cached per-language keyword translation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

import yaml

from app.config import get_settings
from app.llm.base import LLMProvider
from app.llm.prompts import TRANSLATE_SYSTEM_PROMPT
from app.storage.db import Database


def expand_role_synonyms(
    roles: list[str],
    include_similar: bool = True,
    synonyms_path: Optional[Path] = None,
) -> list[str]:
    """Expand input roles using config/role_synonyms.yaml while preserving order."""
    base = [r.strip() for r in roles if r and r.strip()]
    if not include_similar:
        return base

    path = synonyms_path or get_settings().ROLE_SYNONYMS_PATH
    groups: dict[str, list[str]] = {}
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        groups = raw.get("role_groups", {}) or {}

    expanded: list[str] = []
    seen: set[str] = set()

    def _add(term: str) -> None:
        key = term.strip().lower()
        if key and key not in seen:
            seen.add(key)
            expanded.append(term.strip())

    for r in base:
        _add(r)
        r_low = r.lower()
        for terms in groups.values():
            terms_low = [t.lower() for t in terms]
            if r_low in terms_low or any(r_low in tl or tl in r_low for tl in terms_low):
                for t in terms:
                    _add(t)

    return expanded


async def get_translated_keywords(
    roles: list[str],
    target_lang: str,
    llm: Optional[LLMProvider] = None,
    db: Optional[Database] = None,
) -> list[str]:
    """Translate role keywords once per non-English language and cache in SQLite."""
    lang = (target_lang or "en").strip().lower().split("-")[0]
    if lang == "en" or not roles:
        return list(roles)

    joined = "|".join(sorted(r.lower() for r in roles))
    cache_key = f"{lang}:{hashlib.sha256(joined.encode('utf-8')).hexdigest()[:16]}"

    if db is not None:
        cached = db.get_translation(cache_key)
        if cached is not None:
            return list(dict.fromkeys(list(roles) + cached))

    if llm is None:
        return list(roles)

    try:
        resp = await llm.generate_json(
            TRANSLATE_SYSTEM_PROMPT,
            json.dumps({"target_language": lang, "roles": roles}, ensure_ascii=False),
        )
        translated = [str(t).strip() for t in (resp.get("translations") or []) if str(t).strip()]
        if db is not None and translated:
            db.set_translation(cache_key, lang, roles, translated)
        return list(dict.fromkeys(list(roles) + translated))
    except Exception:
        return list(roles)
