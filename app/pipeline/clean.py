"""HTML cleaning utility preserving headings and bullets, capped at ~15k chars."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup
from langdetect import detect

_DROP_TAGS = ("script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "iframe", "form")
_COOKIE_HINTS = ("cookie", "consent", "gdpr", "privacy-banner", "onetrust", "cookiebot")


def detect_page_language(html_or_text: str, default: str = "en") -> str:
    """Detect language from <html lang> first, falling back to langdetect."""
    if not html_or_text:
        return default
    if "<" in html_or_text and ">" in html_or_text:
        soup = BeautifulSoup(html_or_text, "lxml")
        html_tag = soup.find("html")
        if html_tag and html_tag.get("lang"):
            raw_lang = str(html_tag.get("lang")).strip().lower()
            if raw_lang:
                return raw_lang.split("-")[0]
        text = soup.get_text(" ", strip=True)
    else:
        text = html_or_text

    if len(text) < 40:
        return default
    try:
        return str(detect(text[:3000])).split("-")[0].lower()
    except Exception:
        return default


def clean_html_to_text(html_or_text: str, max_chars: int = 15000) -> str:
    """Clean HTML into structured readable text keeping headings and bullet points."""
    if not html_or_text:
        return ""
    if "<" not in html_or_text:
        text = re.sub(r"\n{3,}", "\n\n", html_or_text.strip())
        return text[:max_chars]

    soup = BeautifulSoup(html_or_text, "lxml")
    for tag_name in _DROP_TAGS:
        for tag in soup.find_all(tag_name):
            tag.decompose()

    for el in list(soup.find_all(True)):
        attrs = getattr(el, "attrs", None) or {}
        classes = " ".join(attrs.get("class", []) if isinstance(attrs.get("class"), list) else [str(attrs.get("class", ""))])
        ident = f"{attrs.get('id', '')} {classes}".lower()
        if any(hint in ident for hint in _COOKIE_HINTS):
            el.decompose()

    lines: list[str] = []
    root = soup.body or soup
    for el in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "tr"]):
        if el.name == "p" and el.find_parent("li") is not None:
            continue
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        if not txt:
            continue
        if el.name.startswith("h"):
            lines.append(f"\n## {txt}")
        elif el.name == "li":
            lines.append(f"- {txt}")
        else:
            lines.append(txt)

    if not lines:
        fallback = re.sub(r"\s+", " ", root.get_text(" ", strip=True)).strip()
        return fallback[:max_chars]

    # Deduplicate consecutive identical lines while preserving order
    deduped: list[str] = []
    for line in lines:
        if not deduped or deduped[-1] != line:
            deduped.append(line)

    result = "\n".join(deduped).strip()
    return result[:max_chars]
