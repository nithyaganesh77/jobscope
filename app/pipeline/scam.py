"""Rule-based scam / safety flag detection."""

from __future__ import annotations

import re

from app.models.job import JobRequirements
from app.pipeline.clean import clean_html_to_text

_FREE_EMAIL_DOMAINS = (
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "protonmail.com",
    "rediffmail.com",
    "ymail.com",
)

_FEE = r"(?:registration|training|processing|visa|onboarding|interview|application|joining|document(?:ation)?)\s+(?:fees?|charges?)"
_PAYMENT_PATTERNS = (
    _FEE,
    r"security\s+deposit",
    r"refundable\s+(?:registration\s+)?(?:deposit|fee|amount)",
    r"fee\s+for\s+(?:interview|onboarding|laptop|kit)",
    r"(?:candidates?|applicants?|you|freshers?)\s+(?:must|need\s+to|have\s+to|has\s+to|should|will)\s+(?:first\s+)?(?:pay|deposit|transfer)\b",
    r"(?:^|please\s+|kindly\s+|to\s+(?:confirm|apply|register|join)[^.]{0,30})pay\s+(?:rs\.?|inr|usd|\$|€|£|₹)?\s*\d+",
)
# The employer covers the cost, or the posting warns that it never charges
_PAYMENT_SAFE = re.compile(
    r"\b(?:we|company|employer)\s+(?:will\s+|also\s+|fully\s+|can\s+)*(?:pay|cover|reimburse|sponsor|bear)s?\b"
    r"|\b(?:never|not|no|without|don't|doesn't|free\s+of)\s+"
    r"(?:(?:ever|does|do|charge|charges|ask|asks|asked|require|requires|collect|take|for|from|to|any|a|an|the|of|or|and"
    r"|candidates?|applicants?|you|us|anyone|pay|money|kind|upfront|hidden|visa|registration|training|processing"
    r"|interview|application|joining|security|there|is)[\s,]+)*(?:fees?|deposits?|charges?|money|pay)\b"
    r"|\b(?:fees?|charges?)\b[^.]{0,30}\b(?:covered|reimbursed|paid\s+by\s+(?:us|the\s+company|the\s+employer))"
)

_MESSENGER_PATTERNS = (
    r"whatsapp\s+(?:only|number|us|me|on|@|\+?\d)",
    r"contact\s+(?:via|on)\s+(?:whatsapp|telegram)",
    r"telegram\s+(?:only|id|handle|@|\+?\d)",
)
# Direct chat links, not "share this job" buttons
_MESSENGER_LINKS = (r"wa\.me/\+?\d{6,}", r"(?<![a-z0-9])t\.me/(?!share\b)[a-z0-9_+]{4,}")

_SENSITIVE_DOC_PATTERNS = (
    r"(?:send|share|submit|upload|provide)\s+(?:your\s+)?(?:passport|bank\s+(?:account\s+)?details|aadhaar|pan\s+card|ssn)(?:\s+copy)?\s+(?:before|prior|for\s+(?:shortlist|onboarding|interview|registration))",
    r"(?:passport|bank\s+account\s+details)\s+(?:before|prior\s+to)\s+(?:interview|onboarding|shortlist)",
)

_INSTANT_OFFER_PATTERNS = (
    r"no\s+interview\b(?!\s+(?:fees?|charges?|costs?))",
    r"direct\s+joining",
    r"instant\s+(?:offer|joining|selection)",
    r"100%\s+job\s+guarantee",
)


def detect_scam_rules(req: JobRequirements, raw_text: str = "") -> list[str]:
    """Run deterministic safety/scam checks on extracted requirements and raw text."""
    flags: list[str] = []
    raw_low = (raw_text or "").lower()
    visible = clean_html_to_text(raw_text or "", max_chars=40000)
    combined = "\n".join(
        [
            visible,
            req.how_to_apply or "",
            req.compensation.text or "",
            " ".join(req.other_eligibility),
            " ".join(req.selection_process),
        ]
    ).lower()

    sentences = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", combined) if p.strip()]
    if any(any(re.search(pat, sen) for pat in _PAYMENT_PATTERNS) and not _PAYMENT_SAFE.search(sen) for sen in sentences):
        flags.append("Asks for payment, registration, training, or visa fee")

    if any(re.search(pat, combined) for pat in _MESSENGER_PATTERNS) or any(
        re.search(pat, raw_low) for pat in _MESSENGER_LINKS
    ):
        flags.append("Requests contact via WhatsApp or Telegram")

    # Free email domain check
    email_matches = re.findall(r"[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})", combined)
    if any(dom in _FREE_EMAIL_DOMAINS for dom in email_matches):
        flags.append("Recruiter uses a free personal email domain for a company role")

    comp_clean = (req.company or "").strip().lower()
    if req.extraction_failed:
        pass  # the name is missing because nothing was read
    elif not comp_clean or comp_clean in ("unknown", "confidential", "n/a", "none"):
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


def detect_scam_flags(req: JobRequirements, raw_text: str = "") -> list[str]:
    """Combine the rule-based flags with the indicators the model reported while reading the posting."""
    flags = detect_scam_rules(req, raw_text)
    for item in req.scam_indicators:
        s = str(item).strip()
        if s and s.lower() not in {f.lower() for f in flags}:
            flags.append(s)
    return flags
