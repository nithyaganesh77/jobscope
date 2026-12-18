"""Job deduplication, employer-verified merging, and NEW job detection."""

from __future__ import annotations

import hashlib
import re
from typing import Optional

from rapidfuzz import fuzz

from app.models.job import JobRecord


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().lower()).strip()


def compute_fingerprint(
    company: str,
    title: str,
    location: str = "",
    job_id: Optional[str] = None,
) -> str:
    """Compute stable normalized fingerprint for a job posting."""
    city = _norm(location.split(",")[0] if location else "")
    base = f"{_norm(company)}|{_norm(title)}|{city}"
    if job_id and _norm(job_id):
        base_id = f"{_norm(company)}|{_norm(job_id)}"
        raw = f"{base}|{base_id}"
    else:
        raw = base
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _are_duplicates(a: JobRecord, b: JobRecord) -> bool:
    ra, rb = a.requirements, b.requirements
    comp_a, comp_b = _norm(ra.company), _norm(rb.company)
    if ra.job_id and rb.job_id and _norm(ra.job_id) == _norm(rb.job_id) and fuzz.token_set_ratio(comp_a, comp_b) >= 85:
        return True

    loc_a = _norm(ra.location[0] if ra.location else (ra.country or ""))
    loc_b = _norm(rb.location[0] if rb.location else (rb.country or ""))
    str_a = f"{comp_a} {_norm(ra.job_title)} {loc_a}".strip()
    str_b = f"{comp_b} {_norm(rb.job_title)} {loc_b}".strip()
    if fuzz.token_set_ratio(str_a, str_b) >= 90 and fuzz.token_set_ratio(comp_a, comp_b) >= 85:
        return True
    return False


def _choose_preferred(a: JobRecord, b: JobRecord) -> JobRecord:
    """Prefer the employer-verified version, then higher extraction confidence."""
    conf_rank = {"high": 3, "medium": 2, "low": 1}
    score_a = (
        1 if a.requirements.verified_on_employer_site else 0,
        0 if a.requirements.extraction_failed else 1,
        conf_rank.get(a.requirements.extraction_confidence, 0),
        len(a.requirements.required_skills),
    )
    score_b = (
        1 if b.requirements.verified_on_employer_site else 0,
        0 if b.requirements.extraction_failed else 1,
        conf_rank.get(b.requirements.extraction_confidence, 0),
        len(b.requirements.required_skills),
    )
    winner = a if score_a >= score_b else b
    other = b if winner is a else a
    merged_sites = list(dict.fromkeys(winner.sites_found_on + other.sites_found_on))
    return winner.model_copy(update={"sites_found_on": merged_sites})


def dedupe_records(
    records: list[JobRecord],
    seen_fingerprints: Optional[set[str]] = None,
) -> list[JobRecord]:
    """Merge duplicate JobRecords (rapidfuzz >= 90) and mark unseen jobs NEW."""
    seen = seen_fingerprints or set()
    merged: list[JobRecord] = []

    for rec in records:
        if not rec.sites_found_on:
            rec = rec.model_copy(update={"sites_found_on": [rec.requirements.source_site]})

        matched_idx: Optional[int] = None
        for idx, existing in enumerate(merged):
            if _are_duplicates(existing, rec):
                matched_idx = idx
                break

        if matched_idx is not None:
            merged[matched_idx] = _choose_preferred(merged[matched_idx], rec)
        else:
            merged.append(rec)

    final_records: list[JobRecord] = []
    for rec in merged:
        is_new = rec.fingerprint not in seen
        final_records.append(rec.model_copy(update={"is_new": is_new}))
    return final_records
