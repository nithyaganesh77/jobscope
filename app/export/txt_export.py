"""Plain-text report exporter grouped by verdict."""

from __future__ import annotations

from collections import defaultdict

from app.models.eligibility import Verdict
from app.export.csv_export import format_skills
from app.models.job import JobRecord


def export_txt(records: list[JobRecord]) -> str:
    grouped: dict[Verdict, list[JobRecord]] = defaultdict(list)
    for rec in records:
        grouped[rec.eligibility.verdict].append(rec)

    order = [Verdict.ELIGIBLE, Verdict.PARTIALLY_ELIGIBLE, Verdict.UNKNOWN, Verdict.NOT_ELIGIBLE]
    lines: list[str] = [
        "JOBSCOPE ELIGIBILITY & REQUIREMENTS REPORT",
        "Safety Notice: Confirm on the employer's official careers page. Never pay a fee for a job.",
        "=" * 72,
        "",
    ]
    for verdict in order:
        items = grouped.get(verdict, [])
        if not items:
            continue
        lines.append(f"## {verdict.value.upper()} ({len(items)})")
        lines.append("-" * 72)
        for idx, rec in enumerate(items, 1):
            r = rec.requirements
            e = rec.eligibility
            lines.append(f"{idx}. {r.company} — {r.job_title} [{'NEW' if rec.is_new else 'SEEN'}]")
            lines.append(f"   Location: {', '.join(r.location) or r.country or 'Not mentioned'} | Mode: {r.work_mode or 'N/A'} | Skills: {format_skills(e.skills_match_percent)}%")
            lines.append(f"   Visa: {r.work_authorization.visa_sponsorship} | Verified Employer Site: {r.verified_on_employer_site}")
            lines.append(f"   Apply: {r.apply_url}")
            if e.missing_required_skills:
                lines.append(f"   Missing Required: {', '.join(e.missing_required_skills)}")
            if e.resume_keywords_to_add:
                lines.append(f"   Resume Keywords: {', '.join(e.resume_keywords_to_add)}")
            if e.caution_flags:
                lines.append(f"   CAUTION: {'; '.join(e.caution_flags)}")
            lines.append("")
    return "\n".join(lines)
