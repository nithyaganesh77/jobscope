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
from app.models.profile import EducationProfile, UserProfile
from app.pipeline.geo import (
    countries_in,
    explicitly_closed_to,
    normalize_city_text,
    normalize_country,
    open_to_country,
)

# Longer phrases first, so "upper-intermediate" is not read as "intermediate"
_LEVEL_RANK = (
    (r"upper[\s-]?intermediate", 4),
    (r"pre[\s-]?intermediate", 2),
    (r"a1|basic|beginner", 1),
    (r"a2|elementary", 2),
    (r"b1|intermediate", 3),
    (r"b2|conversational|good|working", 4),
    (r"c1|advanced|fluent|fluency|proficient|proficiency|professional|excellent|strong|business", 5),
    (r"c2|native|mother tongue|bilingual", 6),
)

_OPTIONAL = re.compile(r"\b(?:plus|preferred|nice to have|good to have|bonus|advantage|optional|desirable)\b")

_DOCTORATE = re.compile(r"ph\.?\s?d\b|doctora|\bdphil\b")
_MASTER = re.compile(
    r"\bm\.?\s?(?:tech|eng|sc|phil)\b|\bm\.\s?[esa]\b|\b(?:me|ms|ma|mba|mca|m\.b\.a|m\.c\.a)\b"
    r"|\bmaster|post[\s-]?grad|\bpg\b|\bgraduate degree|advanced degree"
)
_BACHELOR = re.compile(
    r"\bb\.?\s?(?:tech|eng|sc|com|arch|des|pharm)\b|\bb\.\s?[esa]\b|\b(?:be|bs|ba|bba|bca|llb|mbbs|b\.c\.a|b\.b\.a)\b"
    r"|\bbachelor|under[\s-]?grad|\bug\b|\bgraduat|\bdegree\b"
)
_BELOW_BACHELOR = re.compile(r"\bdiploma\b|high school|\b12th\b|\b10th\b|\bhsc\b|\bged\b|associate'?s? degree|secondary")
# Bachelor's degrees that an engineering degree does not stand in for
_OTHER_FIELD = re.compile(
    r"\bb\.?\s?(?:com|arch|des|pharm)\b|\b(?:bba|ba|llb|mbbs)\b|\bb\.\s?a\b|\bb\.b\.a\b|\bnursing\b|\blaw\b|\bcommerce\b"
)
_ENGINEERING = re.compile(r"\bb\.?\s?(?:e|tech|eng)\b|engineering|technology")

_OPEN_FIELD = re.compile(
    r"\b(?:any|all)\b.*\b(?:branch|branches|stream|streams|discipline|disciplines|field|fields|specialization|department|major|majors)\b"
    r"|^(?:any|all)$|\b(?:related|relevant|similar|equivalent|allied)\b"
)
_BROAD_TECH = re.compile(r"^(?:any |all )?(?:stem|engineering|technical|technology|quantitative)(?: (?:field|branches|disciplines|degree|stream)s?)?$")
_TECH_FIELD = re.compile(
    r"comput|software|engineer|information tech|\bit\b|electr|mechanic|robot|automation|data|math|statistic|\bai\b"
    r"|artificial|machine learning|stem|science|technical|quantitative|physics"
)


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


def _lang_rank(level: Optional[str], default: int = 3) -> int:
    """Rank a language level. Alternatives such as 'native or fluent' count as the easiest one."""
    low = _norm(level or "")
    ranks: list[int] = []
    for pattern, rank in _LEVEL_RANK:
        if re.search(rf"\b(?:{pattern})\b", low):
            ranks.append(rank)
            low = re.sub(rf"\b(?:{pattern})\b", " ", low)
    return min(ranks) if ranks else default


def _degree_level(text: str) -> Optional[int]:
    """0 below bachelor's, 1 bachelor's, 2 master's, 3 doctorate. Alternatives count as the lowest one."""
    low = _norm(text)
    levels: list[int] = []
    for pattern, level in ((_BELOW_BACHELOR, 0), (_DOCTORATE, 3), (_MASTER, 2), (_BACHELOR, 1)):
        if pattern.search(low):
            levels.append(level)
            low = pattern.sub(" ", low)
    return min(levels) if levels else None


def _check_degree(degree: str, required: list[str]) -> HardCheck:
    wanted = ", ".join(required)
    mine = _degree_level(degree)
    my_text = _norm(degree)
    unsure = False
    for item in required:
        low = _norm(item)
        level = _degree_level(item)
        if my_text and my_text in low:
            return HardCheck(check="degree", status=CheckStatus.PASS, reason=f"{degree} is accepted ({wanted})")
        if level is None or mine is None:
            unsure = True
            continue
        if level > mine:
            continue
        other_field = level == 1 and _OTHER_FIELD.search(low) and not _ENGINEERING.search(low)
        if other_field and not re.search(r"\bany\b|\bor\b|bachelor", low) and not _OTHER_FIELD.search(my_text):
            continue
        return HardCheck(check="degree", status=CheckStatus.PASS, reason=f"{degree} meets the requirement ({wanted})")
    if unsure:
        return HardCheck(check="degree", status=CheckStatus.UNKNOWN, reason=f"Check whether {degree} fits: {wanted}")
    return HardCheck(check="degree", status=CheckStatus.FAIL, reason=f"Asks for {wanted}; you have {degree}")


def _check_branch(edu: EducationProfile, required: list[str]) -> HardCheck:
    wanted = ", ".join(required)
    mine = _norm(edu.branch)
    if not mine:
        return HardCheck(check="branch", status=CheckStatus.UNKNOWN, reason=f"Asks for {wanted}; your branch is not set")
    my_words = {w for w in re.findall(r"[a-z0-9]+", mine) if len(w) > 3 and w not in ("engineering", "technology", "science")}
    items = [_norm(b) for b in required]
    i_am_technical = bool(_TECH_FIELD.search(mine) or _ENGINEERING.search(_norm(edu.degree)))
    for item in items:
        if item in mine or mine in item or any(re.search(rf"\b{re.escape(w)}", item) for w in my_words):
            return HardCheck(check="branch", status=CheckStatus.PASS, reason=f"{edu.branch} is accepted ({wanted})")
        if _BROAD_TECH.search(item) and i_am_technical:
            return HardCheck(check="branch", status=CheckStatus.PASS, reason=f"Open to engineering branches ({wanted})")
    joined = " ".join(items)
    if _OPEN_FIELD.search(joined) or any(_OPEN_FIELD.search(i) for i in items):
        any_branch = any(re.search(r"\b(?:any|all)\b", i) for i in items)
        if any_branch or not _TECH_FIELD.search(joined) or i_am_technical:
            return HardCheck(check="branch", status=CheckStatus.PASS, reason=f"Related branches are accepted ({wanted})")
    return HardCheck(check="branch", status=CheckStatus.FAIL, reason=f"Asks for {wanted}; you have {edu.branch}")


def _check_citizenship(text: str, profile: UserProfile) -> HardCheck:
    low = _norm(text)
    mine = {normalize_country(c) for c in (*profile.work_authorization, profile.home_country) if c}
    demonyms = {"india": "indian"}
    excluded = re.search(r"\b(?:not|no|except|excluding)\b", low)
    if not excluded and any(c in low or demonyms.get(c, c) in low for c in mine):
        return HardCheck(check="citizenship_or_clearance", status=CheckStatus.PASS, reason=text)
    if re.search(r"citizen|national\b|nationals|clearance|permanent resident|green card|\bitar\b", low):
        return HardCheck(check="citizenship_or_clearance", status=CheckStatus.FAIL, reason=f"Requires: {text}")
    return HardCheck(check="citizenship_or_clearance", status=CheckStatus.UNKNOWN, reason=f"Check this yourself: {text}")


def _run_hard_checks(req: JobRequirements, profile: UserProfile) -> list[HardCheck]:
    checks: list[HardCheck] = []
    edu = profile.education
    req_edu = req.education

    # 1. Degree
    if req_edu.degrees:
        checks.append(_check_degree(edu.degree, req_edu.degrees))
    else:
        checks.append(HardCheck(check="degree", status=CheckStatus.UNKNOWN, reason="Not specified in posting"))

    # 2. Branch (only check if specified by JD)
    if req_edu.branches:
        checks.append(_check_branch(edu, req_edu.branches))

    # 3. Graduation year / batch (only check if specified by JD)
    if req_edu.graduation_years:
        batches = ", ".join(str(y) for y in req_edu.graduation_years)
        if edu.graduation_year is None:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.UNKNOWN, reason=f"For the {batches} batch; yours is not in your profile"))
        elif edu.graduation_year in req_edu.graduation_years:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.PASS, reason=f"The {edu.graduation_year} batch is accepted"))
        else:
            checks.append(HardCheck(check="graduation_year", status=CheckStatus.FAIL, reason=f"For the {batches} batch; yours is {edu.graduation_year}"))

    # 4. CGPA (only check if specified by JD)
    if req_edu.min_cgpa is not None:
        if edu.cgpa is None:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.UNKNOWN, reason=f"Asks for CGPA {req_edu.min_cgpa}+; yours is not in your profile"))
        elif edu.cgpa >= req_edu.min_cgpa:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.PASS, reason=f"Asks for CGPA {req_edu.min_cgpa}+; you have {edu.cgpa}"))
        else:
            checks.append(HardCheck(check="cgpa", status=CheckStatus.FAIL, reason=f"Asks for CGPA {req_edu.min_cgpa}+; you have {edu.cgpa}"))

    # 5. 10th / 12th percentage (only check if specified by JD)
    pct = req_edu.min_percentage
    if pct.tenth is not None or pct.twelfth is not None:
        reasons = []
        status = CheckStatus.PASS
        if pct.tenth is not None:
            if edu.tenth_percent is None:
                status = CheckStatus.UNKNOWN
                reasons.append(f"Asks for {pct.tenth}%+ in 10th; yours is not in your profile")
            elif edu.tenth_percent < pct.tenth:
                status = CheckStatus.FAIL
                reasons.append(f"Asks for {pct.tenth}%+ in 10th; you have {edu.tenth_percent}%")
            else:
                reasons.append(f"Asks for {pct.tenth}%+ in 10th; you have {edu.tenth_percent}%")
        if pct.twelfth is not None:
            if edu.twelfth_percent is None:
                if status != CheckStatus.FAIL:
                    status = CheckStatus.UNKNOWN
                reasons.append(f"Asks for {pct.twelfth}%+ in 12th; yours is not in your profile")
            elif edu.twelfth_percent < pct.twelfth:
                status = CheckStatus.FAIL
                reasons.append(f"Asks for {pct.twelfth}%+ in 12th; you have {edu.twelfth_percent}%")
            else:
                reasons.append(f"Asks for {pct.twelfth}%+ in 12th; you have {edu.twelfth_percent}%")
        checks.append(HardCheck(check="school_percentage", status=status, reason="; ".join(reasons)))

    # 6. Backlogs (only check if specified by JD)
    if req_edu.backlogs_allowed is False:
        if edu.active_backlogs == 0:
            checks.append(HardCheck(check="backlogs", status=CheckStatus.PASS, reason="No active backlogs"))
        else:
            checks.append(HardCheck(check="backlogs", status=CheckStatus.FAIL, reason=f"No backlogs allowed; you have {edu.active_backlogs}"))

    # 7. Experience years (always checked)
    if req.experience.min_years is not None:
        if profile.experience_years >= req.experience.min_years:
            checks.append(HardCheck(check="experience", status=CheckStatus.PASS, reason=f"Asks for {req.experience.min_years:g}+ years; you have {profile.experience_years:g}"))
        else:
            checks.append(HardCheck(check="experience", status=CheckStatus.FAIL, reason=f"Asks for {req.experience.min_years:g}+ years; you have {profile.experience_years:g}"))
    else:
        checks.append(HardCheck(check="experience", status=CheckStatus.UNKNOWN, reason="Not specified"))

    # 8. Location / relocation (always checked)
    my_country = normalize_country(profile.home_country)
    job_country = normalize_country(req.country)
    loc_text = ", ".join(req.location)
    if not job_country:
        named = countries_in(loc_text)
        job_country = my_country if my_country in named else (next(iter(named)) if len(named) == 1 else "")
    country_label = req.country or job_country.title()
    wa = req.work_authorization
    remote_open = open_to_country(wa.remote_allowed_countries, profile.home_country)
    if remote_open is None and req.work_mode == "remote":
        if explicitly_closed_to(loc_text, profile.home_country):
            remote_open = False
        elif re.search(r"\b(?:worldwide|anywhere|global)\b", loc_text.lower()) or job_country == my_country:
            remote_open = True
    reloc_places = {normalize_city_text(p).strip() for p in profile.open_to_relocate} - {"", "remote"}
    if req.work_mode == "remote":
        if remote_open is None and job_country and job_country != my_country:
            checks.append(HardCheck(check="location", status=CheckStatus.UNKNOWN, reason=f"Remote, based in {country_label}. Check that it hires from {profile.home_country}"))
        else:
            checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason="Remote role"))
    elif not req.location and not job_country:
        checks.append(HardCheck(check="location", status=CheckStatus.UNKNOWN, reason="Location not specified"))
    else:
        where = loc_text or country_label
        in_reach = any(p in normalize_city_text(loc_text) for p in reloc_places)
        if job_country and job_country != my_country:
            if profile.open_to_abroad:
                checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason=f"{where}: you are open to working abroad"))
            else:
                checks.append(HardCheck(check="location", status=CheckStatus.FAIL, reason=f"{where} is abroad and you are not open to that"))
        elif in_reach or (job_country == my_country and profile.open_to_relocate):
            checks.append(HardCheck(check="location", status=CheckStatus.PASS, reason=f"{where} fits your relocation preferences"))
        else:
            checks.append(HardCheck(check="location", status=CheckStatus.UNKNOWN, reason=f"Check that the location works for you: {where}"))

    # 9. Work authorization / visa sponsorship (always checked)
    authorized_countries = {normalize_country(c) for c in profile.work_authorization}
    from_home = req.work_mode == "remote" and remote_open is True
    if job_country and job_country not in authorized_countries and not from_home and profile.needs_visa_sponsorship_abroad:
        if wa.visa_sponsorship == "offered":
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.PASS, reason=f"Visa sponsorship offered for {country_label}"))
        elif wa.visa_sponsorship == "not_offered":
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.FAIL, reason=f"No visa sponsorship in {country_label}"))
        else:
            checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.UNKNOWN, reason=f"Outside {profile.home_country}; sponsorship not mentioned"))
    else:
        checks.append(HardCheck(check="visa_sponsorship", status=CheckStatus.PASS, reason="No visa needed"))

    # 10. Remote allowed countries restriction (check if specified). Going to an office is covered by location and visa
    if req.work_mode not in ("onsite", "hybrid") and (wa.remote_allowed_countries or remote_open is False):
        places = ", ".join(wa.remote_allowed_countries[:6]) or loc_text
        if len(wa.remote_allowed_countries) > 6:
            places += f" and {len(wa.remote_allowed_countries) - 6} more"
        if remote_open:
            checks.append(HardCheck(check="remote_country", status=CheckStatus.PASS, reason=f"Open to {profile.home_country}"))
        elif remote_open is False:
            checks.append(HardCheck(check="remote_country", status=CheckStatus.FAIL, reason=f"Only open to: {places}"))
        else:
            checks.append(HardCheck(check="remote_country", status=CheckStatus.UNKNOWN, reason=f"Check where it hires: {places}"))

    # 11. Language requirements (check if specified)
    if req.language_requirements:
        my_langs = {_norm(lp.language): _lang_rank(lp.level) for lp in profile.languages}
        fails: list[str] = []
        unsure: list[str] = []
        ok: list[str] = []
        for lr in req.language_requirements:
            label = f"{lr.language} ({lr.level})" if lr.level else lr.language
            lname = _norm(lr.language)
            mine = next((rank for lang, rank in my_langs.items() if re.search(rf"\b{re.escape(lang)}\b", lname)), None)
            needed = _lang_rank(lr.level)
            if _OPTIONAL.search(_norm(f"{lr.language} {lr.level or ''}")):
                ok.append(f"{lr.language} is optional")
            elif mine is None:
                fails.append(f"Requires {label}")
            elif mine >= needed:
                ok.append(f"{lr.language} OK")
            elif needed - mine == 1:
                unsure.append(f"Asks for {label}, slightly above your level")
            else:
                fails.append(f"Requires {label}, above your level")
        status = CheckStatus.FAIL if fails else CheckStatus.UNKNOWN if unsure else CheckStatus.PASS
        checks.append(HardCheck(check="language", status=status, reason="; ".join(fails or unsure or ok)))

    # 12. Citizenship / clearance (check if specified)
    if wa.citizenship_or_clearance:
        checks.append(_check_citizenship(wa.citizenship_or_clearance, profile))

    return checks


async def evaluate_eligibility(
    req: JobRequirements,
    profile: UserProfile,
    caution_flags: Optional[list[str]] = None,
    llm: Optional[LLMProvider] = None,
    skill_synonyms: Optional[dict[str, set[str]]] = None,
) -> EligibilityResult:
    """Evaluate candidate eligibility against JobRequirements."""
    if req.extraction_failed:
        # The posting was never read, so there is nothing to score
        return EligibilityResult(
            verdict=Verdict.UNKNOWN, analysis_failed=True, caution_flags=list(caution_flags or [])
        )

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

    skills_pct: Optional[float]
    if required:
        skills_pct = round((len(matched_req) / len(required)) * 100.0, 1)
    elif preferred:
        skills_pct = round((len(matched_pref) / len(preferred)) * 100.0, 1)
    else:
        skills_pct = None  # the posting names no skills

    has_fail = any(hc.status == CheckStatus.FAIL for hc in hard_checks)
    unknown_count = sum(1 for hc in hard_checks if hc.status == CheckStatus.UNKNOWN)
    majority_unknown = unknown_count > (len(hard_checks) / 2.0)
    unsure_about_country = any(
        hc.status == CheckStatus.UNKNOWN and hc.check in ("remote_country", "location") and req.work_mode == "remote"
        for hc in hard_checks
    )

    if has_fail or (skills_pct is not None and skills_pct < 40.0):
        verdict = Verdict.NOT_ELIGIBLE
    elif majority_unknown:
        verdict = Verdict.UNKNOWN
    elif skills_pct is not None and skills_pct >= 70.0 and not unsure_about_country:
        verdict = Verdict.ELIGIBLE
    else:
        verdict = Verdict.PARTIALLY_ELIGIBLE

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
