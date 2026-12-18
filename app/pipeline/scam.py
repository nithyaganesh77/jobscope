"""Rule-based and optional LLM scam / safety flag detection."""

from __future__ import annotations

import re
from typing import Optional

from app.llm.base import LLMProvider
from app.llm.prompts import SCAM_CHECK_SYSTEM_PROMPT
from app.models.job import JobRequirements

_FREE_EMAIL_DOMAINS = (
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "protonmail.com",
    "rediffmail.com",
    "ymail.com",
)

_PAYMENT_PATTERNS = (
    r"registration\s+fee",
    r"security\s+deposit",
    r"training\s+fee",
    r"processing\s+fee",
    r"visa\s+fee",
    r"pay\s+(?:rs\.?|inr|usd|\$|€|£)?\s*\d+",
    r"refundable\s+deposit",
    r"fee\s+for\s+(?:interview|onboarding|laptop|kit)",
)

_MESSENGER_PATTERNS = (
    r"whatsapp\s+(?:only|number|us|me|on|@|\+?\d)",
    r"contact\s+(?:via|on)\s+(?:whatsapp|telegram)",
    r"telegram\s+(?:only|id|handle|@|\+?\d)",
    r"t\.me/",
    r"wa\.me/",
)

_SENSITIVE_DOC_PATTERNS = (
    r"(?:send|share|submit|upload|provide)\s+(?:your\s+)?(?:passport|bank\s+(?:account\s+)?details|aadhaar|pan\s+card|ssn)(?:\s+copy)?\s+(?:before|prior|for\s+(?:shortlist|onboarding|interview|registration))",
    r"(?:passport|bank\s+account\s+details)\s+(?:before|prior\s+to)\s+(?:interview|onboarding|shortlist)",
)

_INSTANT_OFFER_PATTERNS = (
    r"no\s+interview",
    r"direct\s+joining",
    r"instant\s+(?:offer|joining|selection)",
    r"100%\s+job\s+guarantee",
)


def detect_scam_rules(req: JobRequirements, raw_text: str = "") -> list[str]:
    """Run deterministic safety/scam checks on extracted requirements and raw text."""
    flags: list[str] = []
    combined = " ".join(
        [
            raw_text or "",
            req.how_to_apply or "",
            req.compensation.text or "",
            " ".join(req.other_eligibility),
            " ".join(req.selection_process),
        ]
    ).lower()

    if any(re.search(pat, combined) for pat in _PAYMENT_PATTERNS):
        flags.append("Asks for payment, registration, training, or visa fee")

    if any(re.search(pat, combined) for pat in _MESSENGER_PATTERNS):
        flags.append("Requests contact via WhatsApp or Telegram")

    # Free email domain check
    email_matches = re.findall(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})", combined)
    if any(dom in _FREE_EMAIL_DOMAINS for dom in email_matches):
        flags.append("Recruiter uses a free personal email domain for a company role")

    comp_clean = (req.company or "").strip().lower()
    if not comp_clean or comp_clean in ("unknown", "confidential", "n/a", "none"):
        flags.append("No verified company name provided")

    # Unrealistic fresher salary heuristic (e.g. India > 60 LPA for 0-1 yrs, or > $250k for fresher)
    if (req.experience.min_years is not None and req.experience.min_years <= 1) and req.compensation.min:
        cur = (req.compensation.currency or "").upper()
        period = (req.compensation.period or "").lower()
        amt = req.compensation.min
        if (cur in ("INR", "RS", "₹") and (("lpa" in period and amt > 60) or amt > 5_000_000)) or (
            cur in ("INR", "RS", "₹") and "month" in period and amt > 300_000
        ):
            flags.append("Salary advertised appears unrealistically high for an entry-level/fresher role")
        elif cur in ("USD", "$") and "year" in period and amt > 300_000:
            flags.append("Salary advertised appears unusually high for an entry-level/fresher role")

    if any(re.search(pat, combined) for pat in _INSTANT_OFFER_PATTERNS):
        flags.append("Claims 'no interview' or instant/guaranteed offer")

    if any(re.search(pat, combined) for pat in _SENSITIVE_DOC_PATTERNS):
        flags.append("Requests passport, ID, or bank details before an interview")

    if not req.verified_on_employer_site and req.source_site not in ("Paste JD", "Manual / Direct", "Direct URL"):
        flags.append("Job found only on an aggregator with no verified employer careers page")

    return flags


async def detect_scam_flags(
    req: JobRequirements,
    raw_text: str = "",
    llm: Optional[LLMProvider] = None,
) -> list[str]:
    """Combine rule-based scam flags with optional LLM subtle-scam screening."""
    flags = detect_scam_rules(req, raw_text)
    if llm is not None and raw_text.strip():
        try:
            resp = await llm.generate_json(
                SCAM_CHECK_SYSTEM_PROMPT,
                f"Company: {req.company}\nTitle: {req.job_title}\nText:\n{raw_text[:6000]}",
            )
            for item in resp.get("flags", []) or []:
                s = str(item).strip()
                if s and s.lower() not in {f.lower() for f in flags}:
                    flags.append(s)
        except Exception:
            pass
    return flags
