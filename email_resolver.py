"""Recipient policy shared by collection, channel inference and SMTP reservation."""
import hashlib
import html
import json
import re
import unicodedata


IGNORE_DOMAINS = {
    "itpro.lk", "topjobs.lk", "xpress.jobs", "rooster.jobs", "example.com",
    "sentry.io", "wixpress.com",
}
_GENERIC = {
    "info", "contact", "contactus", "support", "privacy", "noreply", "donotreply",
    "admin", "administrator", "sales", "help", "helpdesk", "hello", "marketing",
    "office", "reception", "webmaster", "enquiries", "inquiries", "accounts",
    "billing", "legal", "feedback", "service", "customerservice", "press", "finance",
    "operations", "orders", "team", "general", "security", "media", "web", "it",
}
_ADDRESS = re.compile(
    r"(?<![\w.%+@-])[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
    r"(?![\w@-]|\.[\w.-])", re.I | re.ASCII,
)
_PORTAL_ONLY = re.compile(
    r"\b(?:do\s+not|don['’]t|never)\s+(?:apply\s+(?:by|via)\s+e-?mail|"
    r"e-?mail|(?:send|submit|forward)\s+[^.!?\n]{0,45}\b(?:cv|resume|application)s?)\b"
    r"|\bno\s+e-?mail(?:ed)?\s+(?:applications?|submissions?|cvs?|resumes?)\b"
    r"|\b(?:e-?mail(?:ed)?\s+applications?|applications?\s+(?:by|via)\s+e-?mail)\s+"
    r"(?:(?:are|will|be|not)\s+)*(?:ignored|rejected|not\s+(?:be\s+)?(?:accepted|considered))"
    r"|\b(?:portal|online|website|application form|apply button|apply link)[ -]only\b"
    r"|\b(?:only|exclusively|must|required to)\b[^.!?\n]{0,55}\b(?:portal\b|online\b|website\b|form\b|button\b|link\b|https?://)"
    r"|\b(?:apply|applications?|submit)\s+(?:only|exclusively)\s+(?:via|through|on|using)\s+(?!e-?mail\b)"
    r"|\b(?:apply|applications?|submit)\b[^.!?\n]{0,65}\b(?:portal|online|website|form|button|link)\b[^.!?\n]{0,25}\bonly\b",
    re.I,
)
_APPLY = re.compile(
    r"\b(?:(?:send|submit|forward|e-?mail)\s+(?:(?:us|your|a|an|the|updated|latest|detailed|complete)\s+)*"
    r"(?:cvs?(?:\s*/\s*resumes?)?|résumés?|resumes?|applications?|curriculum vitae)"
    r"(?:\s+(?:and|with|&)\s+(?:a\s+|your\s+)?(?:short\s+)?(?:cover(?:ing)?\s+letter|portfolio))?"
    r"(?:\s+(?:via|by)\s+e-?mail)?(?:\s+(?:to|at))?"
    r"|apply\s*:|apply\s+(?:now|within\s+\d{1,2}\s+days)\s*\n"
    r"|apply\s+(?:only\s+)?(?:(?:via|by|through)\s+e-?mail|to|at)(?:\s+(?:to|at))?"
    r"|to\s+apply[,]?\s+e-?mail(?:\s+(?:us|to))?"
    r"|applications?\s+(?:should|must|can)\s+be\s+(?:sent|e-?mailed|forwarded)\s+to)"
    r"\s*[:\-–—]?\s*<?(?:mailto:\s*)?$", re.I,
)
_CONTACT = re.compile(
    r"\b(?:footer|copyright|contact(?: us)?|queries|questions|enquir(?:y|ies)|inquir(?:y|ies)|"
    r"more information|assistance|support|privacy|unsubscribe|help desk|customer service|apply online|portal|website|"
    r"apply (?:here|now|via|through)|application form)\b",
    re.I,
)


def is_generic_mailbox(email: str) -> bool:
    local = (email or "").strip().casefold().split("@", 1)[0].split("+", 1)[0]
    return (re.sub(r"[._-]", "", local) in _GENERIC
            or re.split(r"[._-]", local)[0] in _GENERIC)


def normalize_title(title: str) -> str:
    """Keep level, specialisation (including C++/C#) and location tokens."""
    text = unicodedata.normalize("NFKC", title or "").casefold()
    return " ".join(re.findall(r"[^\W_]+(?:\+\+|#)?", text))


def normalize_company_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "").casefold().replace("&", " and ")
    text = normalize_title(re.sub(r"[.'’]", "", text))
    text = re.sub(r"(?:^| )(?:(?:pvt|private|public|ltd|limited|plc|inc|incorporated|"
                  r"llc|llp|corp|corporation|company|co|gmbh|pty)(?: |$))+$", "", text).strip()
    if text in {"unknown", "unknown employer", "unknown company", "confidential", "company confidential",
                "undisclosed", "not disclosed", "not specified", "not available", "not provided",
                "n a", "na", "none", "null", "tbd", "anonymous", "employer", "hidden"}:
        return ""
    return text


def verified_ocr_digest(job: dict) -> str:
    """Bind an explicit OCR verification to the exact transcript across reloads."""
    text = job.get("ocr_text")
    if not text:
        return ""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if "ocr_verified" in job:
        return digest if job["ocr_verified"] in (True, 1) else ""
    try:
        previous = json.loads(job.get("email_evidence_json") or "{}")
    except (ValueError, TypeError):
        return ""
    return digest if isinstance(previous, dict) and previous.get("verified_ocr_sha256") == digest else ""


def evaluate_email_evidence(job: dict, candidate_email: str | None = None,
                            source_text: str | None = None) -> dict:
    """Check the exact recipient against the vacancy. External snippets cannot grant permission."""
    target = (job.get("apply_target") or "").strip()
    recipient = candidate_email if candidate_email is not None else (
        target if ("@" in target or job.get("apply_type") == "email")
        and not target.lower().startswith(("http:", "https:")) else ""
    )
    recipient = recipient.strip().lower()
    description = job.get("description") or ""
    ocr = job.get("ocr_text") or ""
    conflict = next((m for text in (description, ocr) if (m := _PORTAL_ONLY.search(html.unescape(text)))), None)
    if ocr and not verified_ocr_digest(job):
        # Some collectors also append the raw poster transcript to the description.
        description = description.replace(ocr, "")
        # The collector may truncate the combined description in the middle of OCR.
        if len(ocr) >= 40 and ocr[:40] in description:
            description = description.split(ocr[:40], 1)[0]
        ocr = ""
    vacancy = [html.unescape(s) for s in (description, ocr) if s]

    def result(decision: str, reason: str, quote: str = "") -> dict:
        return {"email_verified": decision == "auto_eligible", "decision": decision,
                "recipient": recipient, "reason": reason, "evidence_quote": quote}

    if not recipient and candidate_email is None:
        # Prefer an address attached to an instruction over unrelated contact details.
        candidates = dict.fromkeys(m.group().lower() for text in vacancy for m in _ADDRESS.finditer(text))
        for address in candidates:
            evidence = evaluate_email_evidence(job, address, source_text)
            if evidence["email_verified"]:
                return evidence
        recipient = next(iter(candidates), "")
        if not recipient:
            return result("portal_only", "No application mailbox in the vacancy.")

    local, _, domain = recipient.partition("@")
    if not _ADDRESS.fullmatch(recipient) or len(local) > 64 or len(recipient) > 254:
        return result("prohibited", "Invalid recipient email address.")
    if any(domain == d or domain.endswith("." + d) for d in IGNORE_DOMAINS):
        return result("prohibited", "Job-board or ignored domain cannot receive applications.")
    if conflict:
        return result("prohibited", "Vacancy restricts applications to the portal or forbids email.", conflict.group())
    if is_generic_mailbox(recipient):
        # A contact address alone is insufficient. Some employers explicitly ask
        # for a portfolio or a track preference at a shared inbox.
        specific = re.compile(
            r"\bsend (?:us )?your cv(?: and portfolio to|, indicating your preferred area of interest\.)"
            r"\s+" + re.escape(recipient) + r"(?![\w@.-])", re.I,
        )
        if target.lower() == recipient and job.get("apply_type") == "email":
            for text in vacancy:
                match = specific.search(text)
                if match and (source_text is None or match.group().casefold() in source_text.casefold()):
                    return result("auto_eligible", "Vacancy explicitly requests CV at this address.", match.group())
        return result("manual_review", "Generic mailbox requires manual review.")

    for text in vacancy:
        for match in _ADDRESS.finditer(text):
            if match.group().lower() != recipient:
                continue
            prefix = text[max(0, match.start() - 200):match.start()]
            instruction = _APPLY.search(prefix)
            if not instruction and not _CONTACT.search(prefix):
                instruction = re.search(r"\bmailto:\s*$", prefix, re.I)
            if instruction:
                quote = instruction.group() + match.group()
                if source_text is None or quote.casefold() in html.unescape(source_text).casefold():
                    return result("auto_eligible", "Vacancy explicitly requests applications here.", quote)

    if job.get("apply_type") == "portal" or target.lower().startswith(("http:", "https:")):
        return result("portal_only", "Portal listing has no matching email application instruction.")
    return result("manual_review", "No explicit application instruction for this recipient.")
