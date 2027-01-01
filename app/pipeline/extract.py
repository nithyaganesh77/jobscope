"""Strict LLM extraction with Pydantic validation and 1 error-guided retry."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import ValidationError

from app.llm.base import LLMProvider, LLMUnavailableError, describe_llm_error
from app.llm.prompts import EXTRACTION_SYSTEM_PROMPT, build_extraction_prompt
from app.models.job import JobListing, JobRequirements
from app.pipeline.clean import clean_html_to_text, detect_page_language
from app.pipeline.jsonld import parse_job_posting_jsonld


def _build_fallback_requirements(
    text: str,
    metadata: dict[str, Any],
    posting_language: str,
    error: str = "",
) -> JobRequirements:
    return JobRequirements(
        company=metadata.get("company") or "Unknown",
        job_title=metadata.get("job_title") or "Unknown Role",
        job_id=metadata.get("job_id"),
        source_site=metadata.get("source_site") or "Manual / Direct",
        source_url=metadata.get("source_url") or "",
        official_url=metadata.get("official_url"),
        verified_on_employer_site=bool(metadata.get("verified_on_employer_site", False)),
        apply_url=metadata.get("apply_url") or metadata.get("source_url") or "",
        country=metadata.get("country"),
        location=metadata.get("location") or [],
        work_mode=metadata.get("work_mode"),
        posting_language=posting_language,
        extraction_confidence="low",
        extraction_failed=True,
        extraction_error=error or "AI analysis failed",
        raw_text_fallback=text[:15000],
        not_mentioned=["all_fields_extraction_failed"],
    )


def web_url(value: Any) -> str:
    """Keep only http(s) links, so a 'javascript:' URL can never become an Apply button."""
    url = str(value or "").strip()
    return url if url.lower().startswith(("http://", "https://")) else ""


def _evidence_texts(value: Any) -> list[str]:
    """Evidence as plain strings. Models often answer with {field, quote} objects instead."""
    items = value if isinstance(value, list) else [value]
    texts = [(i.get("quote") or i.get("text")) if isinstance(i, dict) else i for i in items]
    return [str(t).strip() for t in texts if t and str(t).strip()]


def _coerce_extracted_dict(
    raw_json: dict[str, Any],
    metadata: dict[str, Any],
    lang: str,
) -> dict[str, Any]:
    """Normalize common LLM JSON quirks (nulls for lists/objects/bools) before Pydantic validation."""
    data = dict(raw_json or {})

    # Where the job came from is known here. Posting text must not be able to change it through the model.
    data["source_site"] = metadata["source_site"]
    data["source_url"] = metadata["source_url"]
    data["official_url"] = metadata.get("official_url")
    data["verified_on_employer_site"] = bool(metadata.get("verified_on_employer_site"))
    data["apply_url"] = metadata["apply_url"] or web_url(data.get("apply_url"))
    data["job_id"] = metadata.get("job_id") or data.get("job_id")
    if data["job_id"] is not None:
        data["job_id"] = str(data["job_id"])
    data.pop("extraction_failed", None)
    data.pop("extraction_error", None)

    if not data.get("company"):
        data["company"] = metadata["company"] or "Unknown"
    if not data.get("job_title"):
        data["job_title"] = metadata["job_title"] or "Unknown Role"
    if not data.get("posting_language"):
        data["posting_language"] = lang

    # Coerce list fields
    list_fields = (
        "location",
        "required_skills",
        "preferred_skills",
        "tools_and_frameworks",
        "certifications",
        "responsibilities",
        "language_requirements",
        "other_eligibility",
        "selection_process",
        "not_mentioned",
        "evidence_quotes",
        "scam_indicators",
    )
    for lf in list_fields:
        val = data.get(lf)
        if val is None:
            data[lf] = []
        elif isinstance(val, str):
            data[lf] = [val] if val.strip() else []

    # Single-text fields that models sometimes answer as a list of steps or options
    for tf in ("how_to_apply", "bond_or_service_agreement", "country", "posted_date", "application_deadline"):
        if isinstance(data.get(tf), list):
            data[tf] = "; ".join(_evidence_texts(data[tf])) or None

    # Coerce nested object fields
    for obj_field in ("experience", "education", "work_authorization", "compensation"):
        val = data.get(obj_field)
        if not isinstance(val, dict):
            data[obj_field] = {}

    exp = data["experience"]
    exp["evidence"] = "; ".join(_evidence_texts(exp.get("evidence"))) or None

    edu = data["education"]
    edu["evidence"] = _evidence_texts(edu.get("evidence"))
    for lf in ("degrees", "branches", "graduation_years"):
        v = edu.get(lf)
        if v is None:
            edu[lf] = []
        elif isinstance(v, str):
            edu[lf] = [v] if v.strip() else []
    if edu.get("graduation_years"):
        clean_years: list[int] = []
        for y in edu["graduation_years"]:
            try:
                clean_years.append(int(y))
            except (TypeError, ValueError):
                pass
        edu["graduation_years"] = clean_years
    if not isinstance(edu.get("min_percentage"), dict):
        edu["min_percentage"] = {}

    wa = data["work_authorization"]
    if wa.get("visa_sponsorship") not in ("offered", "not_offered", "not_mentioned"):
        wa["visa_sponsorship"] = "not_mentioned"
    if wa.get("relocation_support") not in ("yes", "no", "not_mentioned"):
        wa["relocation_support"] = "not_mentioned"
    wa["evidence"] = _evidence_texts(wa.get("evidence"))
    if isinstance(wa.get("citizenship_or_clearance"), list):
        wa["citizenship_or_clearance"] = "; ".join(_evidence_texts(wa["citizenship_or_clearance"])) or None
    allowed = wa.get("remote_allowed_countries")
    if allowed is None:
        wa["remote_allowed_countries"] = []
    elif isinstance(allowed, str):
        wa["remote_allowed_countries"] = [allowed] if allowed.strip() else []

    if not wa["remote_allowed_countries"] and metadata.get("remote_allowed_countries"):
        wa["remote_allowed_countries"] = list(metadata["remote_allowed_countries"])
    if not data.get("work_mode") and metadata.get("work_mode"):
        data["work_mode"] = metadata["work_mode"]
    if not data["location"] and metadata.get("location"):
        data["location"] = list(metadata["location"])
    if not data.get("country") and metadata.get("country"):
        data["country"] = metadata["country"]

    if data.get("language_requirements"):
        norm_langs = []
        for item in data["language_requirements"]:
            if isinstance(item, str) and item.strip():
                norm_langs.append({"language": item.strip(), "level": None})
            elif isinstance(item, dict) and item.get("language"):
                norm_langs.append(item)
        data["language_requirements"] = norm_langs

    if data.get("evidence_quotes"):
        norm_quotes = []
        for q in data["evidence_quotes"]:
            if isinstance(q, dict) and q.get("field") and q.get("quote"):
                norm_quotes.append(q)
        data["evidence_quotes"] = norm_quotes

    if data.get("extraction_confidence") not in ("high", "medium", "low"):
        data["extraction_confidence"] = "medium"

    # Normalize work_mode / job_type casing if valid, keep invalid values untouched so validation retry test works
    if isinstance(data.get("work_mode"), str):
        wm = data["work_mode"].strip().lower()
        if wm in ("onsite", "hybrid", "remote"):
            data["work_mode"] = wm
    if isinstance(data.get("job_type"), str):
        jt = data["job_type"].strip().lower().replace("_", "-")
        if jt in ("full-time", "internship", "contract", "part-time", "graduate"):
            data["job_type"] = jt

    return data


async def extract_requirements(
    raw_content: str,
    llm: LLMProvider,
    listing: Optional[JobListing] = None,
    source_url: str = "",
) -> JobRequirements:
    """Extract JobRequirements from raw HTML or text using JSON-LD + LLM."""
    jsonld = parse_job_posting_jsonld(raw_content, base_url=source_url)
    cleaned_text = clean_html_to_text(raw_content, max_chars=15000)
    if not cleaned_text and jsonld and jsonld.get("description"):
        cleaned_text = clean_html_to_text(str(jsonld["description"]), max_chars=15000)

    lang = (listing.language if listing and listing.language else None) or detect_page_language(raw_content)

    metadata: dict[str, Any] = {
        "company": (listing.company if listing else None) or (jsonld.get("company") if jsonld else None) or "",
        "job_title": (listing.title if listing else None) or (jsonld.get("title") if jsonld else None) or "",
        "job_id": listing.job_id if listing else None,
        "source_site": listing.source_site if listing else "Paste JD",
        "source_url": (listing.source_url or listing.url) if listing else source_url,
        "official_url": (listing.official_url if listing else None),
        "verified_on_employer_site": bool(listing.verified_on_employer_site) if listing else False,
        "apply_url": web_url((listing.apply_url or listing.url) if listing else source_url),
        "country": listing.country if listing else None,
        "location": [listing.location] if listing and listing.location else (jsonld.get("jobLocation", []) if jsonld else []),
        "posting_language": lang,
        "work_mode": listing.work_mode if listing else None,
        "remote_allowed_countries": listing.remote_allowed_countries if listing else [],
    }

    last_error: Optional[str] = None
    failure = ""
    for attempt in range(2):
        user_prompt = build_extraction_prompt(
            text=cleaned_text,
            metadata=metadata,
            jsonld=jsonld,
            retry_error=last_error,
        )
        try:
            raw_json = await llm.generate_json(
                system_prompt=EXTRACTION_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                schema=JobRequirements,
            )
            normalized = _coerce_extracted_dict(raw_json, metadata, lang)
            return JobRequirements.model_validate(normalized)
        except ValidationError as exc:
            last_error = str(exc)
            failure = "AI reply did not match the expected format"
        except LLMUnavailableError as exc:
            failure = str(exc)  # already retried across providers
            break
        except Exception as exc:
            last_error = str(exc)
            failure = f"AI {describe_llm_error(exc)[1]}"

    return _build_fallback_requirements(cleaned_text, metadata, lang, failure)
