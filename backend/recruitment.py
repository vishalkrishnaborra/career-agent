"""Deterministic extraction and matching for untrusted recruitment mail."""

import base64
import binascii
import re
from datetime import UTC, datetime
from email.utils import parseaddr
from urllib.parse import urlsplit

from backend.job_sources import _description
from backend.job_models import safe_job_url

_SIGNALS = {
    "rejected": r"we (?:will not|won['’]t|are not able to|(?:have )?decided not to) (?:be )?mov(?:e|ing) forward|your application (?:was|has been) unsuccessful|you (?:were not|have not been) selected|we (?:have )?(?:decided|chosen) to (?:pursue|proceed with|move forward with) other candidates",
    "offer": r"pleased to offer you|offer of employment|job offer|offer letter",
    "interview": r"interview invitation|invite you to (?:an |a )?interview|schedule (?:your |an )?interview|interview scheduled",
    "assessment": r"coding (?:challenge|assessment)|online assessment|technical assessment|complete (?:the|your) assessment",
    "acknowledged": r"(?:received|receipt of|thank you for) your application|thank you for applying|application received|application confirmation",
    "recruiter": r"recruiter|talent acquisition|recruiting team|recruitment team",
}
_ACTIONS = {
    "offer": "Review the offer in Gmail.",
    "interview": "Verify the interview time and respond in Gmail.",
    "assessment": "Verify the assessment instructions and deadline in Gmail.",
    "recruiter": "Review the recruiter message in Gmail.",
}
_MONTH = r"January|February|March|April|May|June|July|August|September|October|November|December"
_DATE = re.compile(
    rf"\b(?:20\d{{2}}-\d{{2}}-\d{{2}}(?:[T ]\d{{2}}:\d{{2}}(?::\d{{2}})?(?:Z|[+-]\d{{2}}:\d{{2}})?)?"
    rf"|(?:{_MONTH}) \d{{1,2}},? 20\d{{2}}|\d{{1,2}} (?:{_MONTH}) 20\d{{2}})\b", re.I
)
_ATS = {"greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com", "workable.com"}


def _parts(part, depth=0):
    if not isinstance(part, dict) or depth > 5 or part.get("filename"):
        return
    if part.get("mimeType") in {"text/plain", "text/html"}:
        data = part.get("body", {}).get("data")
        if isinstance(data, str) and len(data) <= 65_536:
            try:
                text = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True).decode("utf-8", "replace")
            except (ValueError, binascii.Error):
                return
            yield part["mimeType"], text
    for child in part.get("parts", [])[:24]:
        yield from _parts(child, depth + 1)


def _phrase(text, value):
    return bool(value and re.search(r"(?<!\w)" + re.escape(value.casefold()) + r"(?!\w)", text.casefold()))


def _mailbox_domain(address):
    return parseaddr(address)[1].rpartition("@")[2].casefold()


def _employer_host(link):
    host = (urlsplit(link or "").hostname or "").removeprefix("www.").removeprefix("careers.").removeprefix("jobs.")
    return "" if any(host == ats or host.endswith("." + ats) for ats in _ATS) else host


def analyze_mail(message, applications):
    if set(message.get("labelIds", [])) & {"SENT", "DRAFT", "SPAM", "TRASH"}:
        return None
    try:
        received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC).isoformat()
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    payload = message.get("payload") or {}
    headers = {}
    ambiguous_headers = set()
    for header in payload.get("headers", [])[:100]:
        if isinstance(header.get("name"), str) and isinstance(header.get("value"), str):
            name = header["name"].casefold()
            if name in headers:
                ambiguous_headers.add(name)
            headers.setdefault(name, header["value"][:4096])
    subject = " ".join(headers.get("subject", "").split())[:240]
    parts = list(_parts(payload))
    plain = "\n".join(text for kind, text in parts if kind == "text/plain")
    if not plain:
        plain = " ".join(_description(None, text) or "" for kind, text in parts if kind == "text/html")
    # Quoted replies must not become new application events.
    body = re.split(r"(?im)^\s*(?:>|on .+ wrote:|[- ]*forwarded message|[- ]*original message)", plain, maxsplit=1)[0][:9000]
    text = f"{subject}\n{body}"
    signals = [kind for kind, pattern in _SIGNALS.items() if re.search(pattern, text, re.I)]
    if not signals and _DATE.search(text) and re.search(r"\b(?:application|assessment|interview)\b.{0,80}\b(?:due|deadline)\b", text, re.I):
        signals.append("recruiter")
    states = [kind for kind in signals if kind not in {"recruiter", "acknowledged"}]
    if not signals:
        return None
    kind = states[0] if len(states) == 1 else "recruiter" if len(states) > 1 else signals[0]
    domain = _mailbox_domain(headers.get("from", ""))
    authentication = headers.get("authentication-results", "")
    # Treat forwarded, reply and conflicting mail as review-only, even with an application reference.
    verified = bool(domain and not ambiguous_headers.intersection({"from", "subject", "authentication-results"})
                    and len(payload.get("headers", [])) <= 100
                    and re.match(r"^mx\.google\.com\s*;", authentication, re.I) and
                    re.search(r"\bdmarc=pass\b[^;]*\bheader\.from=" + re.escape(domain) + r"(?=\s|;|$)", authentication, re.I))
    candidates, strong = [], []
    for app in applications:
        if received < min(app["created"], app["submitted"] or app["created"]):
            continue
        title = _phrase(text, app["title"])
        company = _phrase(text, app["company"])
        host = _employer_host(app["link"])
        employer_domain = bool(host and domain == host)
        receipt = app["receipt"] or ""
        exact_receipt = len(receipt) >= 10 and bool(re.search(r"[0-9]", receipt)) and _phrase(text, receipt)
        if exact_receipt or (title and (company or employer_domain)):
            candidates.append(app["id"])
            if (exact_receipt and title and employer_domain and verified and app["submitted"] and received >= app["submitted"] and
                    not subject.casefold().startswith(("re:", "fw:", "fwd:"))):
                strong.append(app["id"])
    application_id = strong[0] if len(strong) == len(candidates) == 1 and kind != "recruiter" else None
    dates = []
    links = set()
    for line in text.splitlines():
        if re.search(r"\b(?:meeting link|join (?:the )?(?:meeting|interview)|video (?:call|link))\b", line, re.I):
            links.update(link for raw in re.findall(r"https://[^\s<>]+", line)
                         if safe_job_url(link := raw.rstrip(").,;")))
        for match in _DATE.finditer(line):
            value = match[0]
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                date_format = "%d %B %Y" if value[0].isdigit() else "%B %d %Y"
                try:
                    parsed = datetime.strptime(value.replace(",", ""), date_format)
                except ValueError:
                    continue
            if value not in {row["value"] for row in dates}:
                context = "deadline" if re.search(r"\b(?:deadline|due|(?:respond|complete|submit)\b.{0,60}\bby)\b", line, re.I) else (
                    "interview" if re.search(r"interview", line, re.I) else
                    "assessment" if re.search(r"assessment", line, re.I) else "date")
                dates.append({"value": value, "kind": context, "timezone_confirmed": parsed.tzinfo is not None})
    return {"kind": kind, "subject": subject, "received": received, "candidates": candidates[:20],
            "application_id": application_id, "dates": dates[:8], "action": _ACTIONS.get(kind),
            "decision": "automatic" if application_id else "pending",
            "meeting_link": next(iter(links)) if len(links) == 1 else None}
