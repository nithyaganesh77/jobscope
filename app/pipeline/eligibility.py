"""Pure-Python eligibility hard checks plus synonym/LLM skill matching."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import yaml

from app.config import get_settings
from app.llm.base import LLMProvider
from app.llm.prompts import SKILL_MATCH_SYSTEM_PROMPT
from app.models.eligibility import CheckStatus, EligibilityResult, HardCheck, Verdict
from app.models.job import JobRequirements
from app.models.profile import UserProfile

_LEVEL_RANK = {
    "a1": 1,
    "basic": 1,
    "beginner": 1,
    "a2": 2,
    "elementary": 2,
    "b1": 3,
    "intermediate": 3,
    "b2": 4,
    "upper-intermediate": 4,
    "conversational": 4,
    "c1": 5,
    "advanced": 5,
    "fluent": 5,
    "c2": 6,
    "proficient": 6,
    "native": 6,
}

_DEGREE_SYNONYMS = {
    "b.e.": {"b.e", "be", "b.tech", "btech", "bachelor of engineering", "bachelor of technology", "bachelor", "bachelors", "b.s", "bs", "b.sc", "bsc", "undergraduate"},
    "b.tech": {"b.e", "be", "b.tech", "btech", "bachelor of engineering", "bachelor of technology", "bachelor", "bachelors"},
}


def load_skill_synonyms(path: Optional[Path] = None) -> dict[str, set[str]]:
    """Build normalized equivalence sets from config/skill_synonyms.yaml."""
    syn_path = path or get_settings().SKILL_SYNONYMS_PATH
    if not syn_path.exists():
        return {}
    raw = yaml.safe_load(syn_path.read_text(encoding="utf-8")) or {}
    groups = raw.get("synonyms", {})
    alias_map: dict[str, set[str]] = {}
    for canonical, aliases in groups.items():
        group = {str(canonical).strip().lower()}
        for a in aliases or []:
            group.add(str(a).strip().lower())
        for term in group:
            alias_map[term] = alias_map.get(term, set()) | group
    return alias_map


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _lang_rank(level: Optional[str]) -> int:
    if not level:
        return 1
    low = level.strip().lower()
    for token, rank in _LEVEL_RANK.items():
        if token in low:
            return rank
    return 3


def _run_hard_checks(req: JobRequirements, profile: UserProfile) -> list[HardCheck]:
    checks: list[HardCheck] = []
    edu = profile.education
    req_edu = req.education

    # 1. Degree
    if req_edu.degrees:
        my_deg = _norm(edu.degree)
        accepted = _DEGREE_SYNONYMS.get(my_deg, {my_deg})
        req_degs = [_norm(d) for d in req_edu.degrees]
        if any(any(acc in rd or rd in acc for acc in accepted) for rd in req_degs):
            checks.append(HardCheck(check="degree", status=CheckStatus.PASS, reason=f"{edu.degree} matches {req_edu.degrees}"))
        else:
            checks.append(HardCheck(check="degree", status=CheckStatus.FAIL, reason=f"Requires {req_edu.degrees}; profile has {edu.degree}"))
    else:
        checks.append(HardCheck(check="degree", status=CheckStatus.UNKNOWN, reason="Not specified in posting"))

    # 2. Branch (only check if specified by JD)
    if req_edu.branches:
        my_branch = _norm(edu.branch)
        branch_tokens = set(re.findall(r"[a-z0-9]+", my_branch))
        matched_branch = any(
            _norm(b) in my_branch
            or my_branch in _norm(b)
            or any(tok in _norm(b) for tok in branch_tokens if len(tok) > 3)
            for b in req_edu.branches
        )
        if matched_branch:
            checks.append(HardCheck(check="branch", status=CheckStatus.PASS, reason=f"{edu.branch} matches {req_edu.branches}"))
        else:
            checks.append(HardCheck(check="branch", status=CheckStatus.FAIL, reason=f"Requires branch {req_edu.branches}; profile has {edu.branch}"))

    # 3. Graduation year / batch (only check if specified by JD)
    if req_edu.graduation_years:
        if edu.graduation_year is None:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.UNKNOWN, reason=f"Requires batch {req_edu.graduation_years}; profile batch unset"))
        elif edu.graduation_year in req_edu.graduation_years:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.PASS, reason=f"Batch {edu.graduation_year} accepted"))
        else:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.FAIL, reason=f"Requires batch {req_edu.graduation_years}; profile is {edu.graduation_year}"))

    # 4. CGPA (only check if specified by JD)
    if req_edu.min_cgpa is not None:
        if edu.cgpa is None:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.UNKNOWN, reason=f"Requires CGPA >= {req_edu.min_cgpa}; profile CGPA unset"))
        elif edu.cgpa >= req_edu.min_cgpa:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.PASS, reason=f"CGPA {edu.cgpa} >= {req_edu.min_cgpa}"))
        else:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.FAIL, reason=f"Requires CGPA >= {req_edu.min_cgpa}; profile has {edu.cgpa}"))

    # 5. 10th / 12th percentage (only check if specified by JD)
    pct = req_edu.min_percentage
    if pct.tenth is not None or pct.twelfth is not None:
        reasons = []
        status = CheckStatus.PASS
        if pct.tenth is not None:
            if edu.tenth_percent is None:
                status = CheckStatus.UNKNOWN
                reasons.append(f"10th >= {pct.tenth}% required (profile unset)")
            elif edu.tenth_percent < pct.tenth:
                status = CheckStatus.FAIL
                reasons.append(f"10th {edu.tenth_percent}% < {pct.tenth}%")
            else:
                reasons.append(f"10th {edu.tenth_percent}% >= {pct.tenth}%")
        if pct.twelfth is not None:
            if edu.twelfth_percent is None:
                if status != CheckStatus.FAIL:
                    status = CheckStatus.UNKNOWN
                reasons.append(f"12th >= {pct.twelfth}% required (profile unset)")
            elif edu.twelfth_percent < pct.twelfth:
                status = CheckStatus.FAIL
                reasons.append(f"12th {edu.twelfth_percent}% < {pct.twelfth}%")
            else:
                reasons.append(f"12th {edu.twelfth_percent}% >= {pct.twelfth}%")
        checks.append(HardCheck(check="school_percentage", status=status, reason="; ".join(reasons)))

    # 6. Backlogs (only check if specified by JD)
    if req_edu.backlogs_allowed is False:
        if edu.active_backlogs == 0:
            checks.append(HardCheck(check="backlogs", status=CheckStatus.PASS, reason="No active backlogs"))
        else:
            checks.append(HardCheck(check="backlogs", status=CheckStatus.FAIL, reason=f"No backlogs allowed; profile has {edu.active_backlogs}"))

    # 7. Experience years (always checked)
    if req.experience.min_years is not None:
        if profile.experience_years >= req.experience.min_years:
            checks.append(HardCheck(check="experience", status=CheckStatus.PASS, reason=f"{profile.experience_years} yrs >= {req.experience.min_years} yrs required"))
        else:
            checks.append(HardCheck(check="experience", status=CheckStatus.FAIL, reason=f"Requires >= {req.experience.min_years} yrs; profile has {profile.experience_years} yrs"))
    else:
        checks.append(HardCheck(check="experience", status=CheckStatus.UNKNOWN, reason="Not specified"))

    # 8. Location / relocation (always checked)
    my_country = _norm(profile.home_country)
    job_country = _norm(req.country or "")
    reloc_places = {_norm(p) for p in profile.open_to_relocate}
    if req.work_mode == "remote":
        checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason="Remote role"))
    elif not req.location and not job_country:
        checks.append(HardCheck(check="location", status=CheckStatus.UNKNOWN, reason="Location not specified"))
    else:
        loc_joined = _norm(" ".join(req.location))
        if (job_country and job_country != my_country and profile.open_to_abroad) or any(p in loc_joined for p in reloc_places if p):
            checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason=f"Location {req.location or [req.country]} aligns with relocation preferences"))
        elif job_country == my_country and profile.open_to_relocate:
            checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason=f"Within {profile.home_country}"))
        elif job_country and job_country != my_country and not profile.open_to_abroad:
            checks.append(HardCheck(check="location", status=CheckStatus.FAIL, reason=f"Abroad ({req.country}) and profile is not open to abroad"))
        else:
            checks.append(HardCheck(check="location", status=CheckStatus.UNKNOWN, reason=f"Verify location fit: {req.location}"))

    # 9. Work authorization / visa sponsorship (always checked)
    wa = req.work_authorization
    authorized_countries = {_norm(c) for c in profile.work_authorization}
    if job_country and job_country not in authorized_countries:
        if wa.visa_sponsorship == "offered":
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.PASS, reason=f"Visa sponsorship offered for {req.country}"))
        elif wa.visa_sponsorship == "not_offered":
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.FAIL, reason=f"Visa sponsorship not offered in {req.country}"))
        else:
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.UNKNOWN, reason=f"Outside {profile.home_country}; sponsorship not mentioned"))
    else:
        checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.PASS, reason="Authorized in job country or country unspecified"))

    # 10. Remote allowed countries restriction (check if specified)
    if wa.remote_allowed_countries:
        allowed_norm = {_norm(c) for c in wa.remote_allowed_countries}
        if any(tok in allowed_norm for tok in ("worldwide", "global", "anywhere")) or my_country in allowed_norm:
            checks.append(HardCheck(check="remote_country", status=CheckStatus.PASS, reason=f"Remote open to {profile.home_country}"))
        else:
            checks.append(HardCheck(check="remote_country", status=CheckStatus.FAIL, reason=f"Remote restricted to {wa.remote_allowed_countries}"))

    # 11. Language requirements (check if specified)
    if req.language_requirements:
        my_langs = {_norm(lp.language): _lang_rank(lp.level) for lp in profile.languages}
        lang_fail_reasons: list[str] = []
        lang_pass_reasons: list[str] = []
        for lr in req.language_requirements:
            lname = _norm(lr.language)
            needed_rank = _lang_rank(lr.level)
            if lname not in my_langs:
                lang_fail_reasons.append(f"Requires {lr.language} ({lr.level or 'unspecified'})")
            elif my_langs[lname] < needed_rank:
                lang_fail_reasons.append(f"Requires {lr.language} {lr.level}; profile has lower level")
            else:
                lang_pass_reasons.append(f"{lr.language} OK")
        if lang_fail_reasons:
            checks.append(HardCheck(check="language", status=CheckStatus.FAIL, reason="; ".join(lang_fail_reasons)))
        else:
            checks.append(HardCheck(check="language", status=CheckStatus.PASS, reason="; ".join(lang_pass_reasons)))

    # 12. Citizenship / clearance (check if specified)
    if wa.citizenship_or_clearance:
        cit = _norm(wa.citizenship_or_clearance)
        if my_country in cit or any(_norm(c) in cit for c in profile.work_authorization):
            checks.append(HardCheck(check="citizenship_or_clearance", status=CheckStatus.PASS, reason=wa.citizenship_or_clearance))
        else:
            checks.append(HardCheck(check="citizenship_or_clearance", status=CheckStatus.FAIL, reason=f"Requires {wa.citizenship_or_clearance}"))

    return checks


async def evaluate_eligibility(
    req: JobRequirements,
    profile: UserProfile,
    caution_flags: Optional[list[str]] = None,
    llm: Optional[LLMProvider] = None,
    skill_synonyms: Optional[dict[str, set[str]]] = None,
) -> EligibilityResult:
    """Evaluate candidate eligibility against JobRequirements."""
    hard_checks = _run_hard_checks(req, profile)
    syn_map = skill_synonyms if skill_synonyms is not None else load_skill_synonyms()

    my_skills_lower = {_norm(s): s for s in profile.skills}

    def _find_local_match(jd_skill: str) -> Optional[str]:
        norm_jd = _norm(jd_skill)
        if norm_jd in my_skills_lower:
            return jd_skill
        equivs = syn_map.get(norm_jd, {norm_jd})
        for eq in equivs:
            if eq in my_skills_lower:
                return jd_skill
        # Substring fallback for compound phrases like "Python 3" or "FastAPI framework"
        for ms_norm in my_skills_lower:
            if len(ms_norm) >= 3 and re.search(rf"\b{re.escape(ms_norm)}\b", norm_jd):
                return jd_skill
        return None

    required = list(dict.fromkeys(req.required_skills or req.tools_and_frameworks))
    preferred = list(dict.fromkeys(req.preferred_skills))

    matched_req: list[str] = []
    unmatched_req: list[str] = []
    for sk in required:
        if _find_local_match(sk):
            matched_req.append(sk)
        else:
            unmatched_req.append(sk)

    matched_pref: list[str] = []
    unmatched_pref: list[str] = []
    for sk in preferred:
        if _find_local_match(sk):
            matched_pref.append(sk)
        else:
            unmatched_pref.append(sk)

    # One batched LLM call for leftover unmatched skills
    leftovers = unmatched_req + unmatched_pref
    if leftovers and llm is not None:
        try:
            prompt = json.dumps(
                {"jd_skills": leftovers, "candidate_skills": profile.skills},
                ensure_ascii=False,
            )
            resp = await llm.generate_json(SKILL_MATCH_SYSTEM_PROMPT, prompt)
            matched_map = resp.get("matched", {}) or {}
            new_unmatched_req: list[str] = []
            for sk in unmatched_req:
                if matched_map.get(sk):
                    matched_req.append(sk)
                else:
                    new_unmatched_req.append(sk)
            unmatched_req = new_unmatched_req

            new_unmatched_pref: list[str] = []
            for sk in unmatched_pref:
                if matched_map.get(sk):
                    matched_pref.append(sk)
                else:
                    new_unmatched_pref.append(sk)
            unmatched_pref = new_unmatched_pref
        except Exception:
            pass

    if required:
        skills_pct = round((len(matched_req) / len(required)) * 100.0, 1)
    elif preferred:
        skills_pct = round((len(matched_pref) / len(preferred)) * 100.0, 1)
    else:
        skills_pct = 50.0

    has_fail = any(hc.status == CheckStatus.FAIL for hc in hard_checks)
    unknown_count = sum(1 for hc in hard_checks if hc.status == CheckStatus.UNKNOWN)
    majority_unknown = unknown_count > (len(hard_checks) / 2.0)

    if has_fail:
        verdict = Verdict.NOT_ELIGIBLE
    elif majority_unknown and skills_pct >= 40.0 and not required:
        verdict = Verdict.UNKNOWN
    elif majority_unknown and skills_pct >= 40.0 and sum(1 for hc in hard_checks if hc.status == CheckStatus.PASS) == 0:
        verdict = Verdict.UNKNOWN
    elif skills_pct >= 70.0:
        verdict = Verdict.ELIGIBLE
    elif skills_pct >= 40.0:
        verdict = Verdict.PARTIALLY_ELIGIBLE
    else:
        verdict = Verdict.NOT_ELIGIBLE

    # Wait: re-check rule: "If more than half of hard checks are 'unknown' and skills >= 40% -> Unknown (show 'check manually')"
    if not has_fail and majority_unknown and skills_pct >= 40.0:
        # Only override to Unknown when few hard checks passed (specifically if > half are unknown)
        verdict = Verdict.UNKNOWN

    prep_tips: list[str] = []
    for step in req.selection_process[:5]:
        prep_tips.append(f"Prepare for: {step}")
    if len(prep_tips) < 5 and unmatched_req:
        prep_tips.append(f"Review fundamentals in: {', '.join(unmatched_req[:3])}")
    if len(prep_tips) < 5 and matched_req:
        prep_tips.append(f"Highlight project metrics using {', '.join(matched_req[:3])}")
    prep_tips = prep_tips[:5]

    return EligibilityResult(
        verdict=verdict,
        hard_checks=hard_checks,
        skills_match_percent=skills_pct,
        matched_skills=list(dict.fromkeys(matched_req + matched_pref)),
        missing_required_skills=unmatched_req,
        missing_preferred_skills=unmatched_pref,
        resume_keywords_to_add=list(dict.fromkeys(matched_req + matched_pref)),
        learn_first=unmatched_req,
        prep_tips=prep_tips,
        caution_flags=list(caution_flags or []),
    )
