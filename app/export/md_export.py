"""Markdown report exporter."""

from __future__ import annotations

from app.export.csv_export import format_skills
from app.models.job import JobRecord


def _cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


def export_markdown(records: list[JobRecord]) -> str:
    lines = [
        "# JobScope Report",
        "",
        "> **Safety Notice:** Confirm on the employer's official careers page. Never pay a fee for a job.",
        "",
        "| Verdict | Skills % | Company | Role | Location | Visa | NEW | Apply |",
        "| :--- | :---: | :--- | :--- | :--- | :--- | :---: | :--- |",
    ]
    for rec in records:
        r = rec.requirements
        e = rec.eligibility
        loc = ", ".join(r.location) or r.country or "—"
        new_tag = "NEW" if rec.is_new else ""
        lines.append(
            f"| {e.verdict.value} | {format_skills(e.skills_match_percent)}% | {_cell(r.company)} | {_cell(r.job_title)} | {_cell(loc)} | {r.work_authorization.visa_sponsorship} | {new_tag} | [Apply]({r.apply_url}) |"
        )
    lines.append("")
    for rec in records:
        r = rec.requirements
        e = rec.eligibility
        lines.append(f"## {r.company} — {r.job_title} ({e.verdict.value})")
        lines.append(f"- **Sites found on:** {', '.join(rec.sites_found_on)}")
        lines.append(f"- **Official URL:** {r.official_url or 'Not verified on employer site'}")
        lines.append(f"- **Resume keywords to add:** {', '.join(e.resume_keywords_to_add) or 'None'}")
        lines.append(f"- **Learn first:** {', '.join(e.learn_first) or 'None'}")
        if e.caution_flags:
            lines.append(f"- **Caution flags:** {'; '.join(e.caution_flags)}")
        lines.append("")
    return "\n".join(lines)
