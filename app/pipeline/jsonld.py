"""Extract schema.org/JobPosting JSON-LD metadata using extruct."""

from __future__ import annotations

from typing import Any, Optional

import extruct


def _find_job_posting_nodes(data: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(data, list):
        for item in data:
            found.extend(_find_job_posting_nodes(item))
    elif isinstance(data, dict):
        t = data.get("@type")
        types = t if isinstance(t, list) else [t]
        if any(isinstance(x, str) and x.lower() == "jobposting" for x in types):
            found.append(data)
        if "@graph" in data:
            found.extend(_find_job_posting_nodes(data["@graph"]))
    return found


def _extract_names(val: Any) -> list[str]:
    if not val:
        return []
    if isinstance(val, str):
        return [val.strip()] if val.strip() else []
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            out.extend(_extract_names(item))
        return out
    if isinstance(val, dict):
        for key in ("name", "addressLocality", "addressCountry", "description", "text"):
            if val.get(key):
                return _extract_names(val[key])
        if "address" in val:
            return _extract_names(val["address"])
    return []


def _format_location(loc: Any) -> list[str]:
    if not loc:
        return []
    locs = loc if isinstance(loc, list) else [loc]
    results: list[str] = []
    for item in locs:
        if isinstance(item, str):
            results.append(item.strip())
        elif isinstance(item, dict):
            addr = item.get("address") if isinstance(item.get("address"), dict) else item
            parts = []
            for k in ("addressLocality", "addressRegion", "addressCountry"):
                v = addr.get(k)
                if isinstance(v, dict):
                    v = v.get("name")
                if v:
                    parts.append(str(v).strip())
            if parts:
                results.append(", ".join(parts))
            elif item.get("name"):
                results.append(str(item["name"]).strip())
    return [r for r in results if r]


def parse_job_posting_jsonld(html: str, base_url: str = "") -> Optional[dict[str, Any]]:
    """Extract normalized high-confidence JobPosting fields from HTML JSON-LD."""
    if not html:
        return None
    try:
        extracted = extruct.extract(html, base_url=base_url or None, syntaxes=["json-ld"], uniform=True)
    except Exception:
        return None

    nodes = _find_job_posting_nodes(extracted.get("json-ld", []))
    if not nodes:
        return None

    node = nodes[0]
    org = node.get("hiringOrganization")
    company = None
    if isinstance(org, dict):
        company = org.get("name")
    elif isinstance(org, str):
        company = org

    salary = node.get("baseSalary")
    base_salary: Optional[dict[str, Any]] = None
    if isinstance(salary, dict):
        val = salary.get("value") if isinstance(salary.get("value"), dict) else salary
        base_salary = {
            "currency": salary.get("currency"),
            "min": val.get("minValue") if isinstance(val, dict) else None,
            "max": val.get("maxValue") if isinstance(val, dict) else None,
            "value": val.get("value") if isinstance(val, dict) else None,
            "unit": val.get("unitText") if isinstance(val, dict) else None,
        }

    return {
        "title": node.get("title"),
        "company": company,
        "datePosted": node.get("datePosted"),
        "validThrough": node.get("validThrough"),
        "employmentType": node.get("employmentType"),
        "jobLocation": _format_location(node.get("jobLocation")),
        "jobLocationType": node.get("jobLocationType"),
        "applicantLocationRequirements": _extract_names(node.get("applicantLocationRequirements")),
        "experienceRequirements": _extract_names(node.get("experienceRequirements")),
        "educationRequirements": _extract_names(node.get("educationRequirements")),
        "qualifications": _extract_names(node.get("qualifications")),
        "skills": _extract_names(node.get("skills")),
        "baseSalary": base_salary,
        "description": node.get("description"),
    }
