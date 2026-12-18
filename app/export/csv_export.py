"""Excel-friendly UTF-8 BOM CSV exporter."""

from __future__ import annotations

import csv
import io

from app.models.job import JobRecord


def export_csv(records: list[JobRecord]) -> str:
    """Serialize JobRecords into a UTF-8 CSV string with BOM for Excel compatibility."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Verdict",
            "Skills Match %",
            "Company",
            "Role",
            "Location",
            "Country",
            "Work Mode",
            "Job Type",
            "Experience",
            "Batch / Education",
            "Visa Sponsorship",
            "Missing Required Skills",
            "Resume Keywords To Add",
            "Caution Flags",
            "NEW",
            "Verified On Employer Site",
            "Sites Found On",
            "Apply URL",
            "Official URL",
        ]
    )
    for rec in records:
        r = rec.requirements
        e = rec.eligibility
        exp_str = r.experience.text or (
            f"{r.experience.min_years}+ yrs" if r.experience.min_years is not None else "Not mentioned"
        )
        edu_parts = []
        if r.education.degrees:
            edu_parts.append("/".join(r.education.degrees))
        if r.education.graduation_years:
            edu_parts.append("Batch " + ",".join(str(y) for y in r.education.graduation_years))
        writer.writerow(
            [
                e.verdict.value,
                e.skills_match_percent,
                r.company,
                r.job_title,
                "; ".join(r.location),
                r.country or "",
                r.work_mode or "",
                r.job_type or "",
                exp_str,
                " | ".join(edu_parts),
                r.work_authorization.visa_sponsorship,
                "; ".join(e.missing_required_skills),
                "; ".join(e.resume_keywords_to_add),
                "; ".join(e.caution_flags),
                "NEW" if rec.is_new else "",
                "Yes" if r.verified_on_employer_site else "No",
                "; ".join(rec.sites_found_on),
                r.apply_url,
                r.official_url or "",
            ]
        )
    return "\ufeff" + buf.getvalue()
