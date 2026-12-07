from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, field_validator

from backend.job_matching import _country, _normalized
from backend.resume_tailoring import _phrase
from backend.resume_templates import TemplateModel, VersionGuard

StandardField = Literal["full_name", "preferred_name", "email", "phone", "country_of_residence", "address", "citizenship",
                        "education", "experience", "links", "work_authorization", "sponsorship"]
STANDARD: dict[StandardField, str] = {
    "full_name": "Full name", "preferred_name": "Preferred name", "email": "Contact email", "phone": "Contact phone",
    "country_of_residence": "Country of residence", "address": "Residential address", "citizenship": "Citizenship",
    "education": "Education history", "experience": "Professional experience", "links": "Professional links",
    "work_authorization": "Current work authorization for the application country",
    "sponsorship": "Sponsorship requirement for the application country",
}
DEFAULT_FIELDS: tuple[StandardField, ...] = ("full_name", "email", "phone", "education", "experience", "work_authorization", "sponsorship")
_PERSONAL = {
    "full_name": "personal.full_name", "preferred_name": "personal.preferred_name", "email": "personal.email_addresses",
    "phone": "personal.phone_numbers", "country_of_residence": "personal.country_of_residence", "citizenship": "personal.citizenship",
}
_ADDRESS = tuple(f"personal.residential_address.{field}" for field in ("address_line1", "address_line2", "city", "region", "postal_code", "country"))
_MANUAL = re.compile(
    r"\b(?:agree(?:ment)?|consent|waive|waiver|attest(?:ation)?|certify|(?:legal )?declaration|"
    r"signature|sign(?:ing)?|privacy|terms|truthful|true and accurate|acknowledg\w*|"
    r"criminal|convict\w*|background check|drug test|disabilit\w*|veteran|ethnic\w*|"
    r"gender|race|religion|sexual orientation|demographic\w*|citizen\w*|passport|"
    r"social security|ssn|government id|visa|sponsor\w*|work authori[sz]\w*|right to work|"
    r"authori[sz]\w* to (?:work|verify|contact)|employment eligibility|legally eligible|"
    r"(?:full|legal) name|e-?mail|phone(?: number)?|(?:home|residential|street|mailing) address|date of birth)\b",
    re.I,
)

_FACT_FIELDS = {
    "education": ("university", "degree", "field_of_study", "graduation_date", "relevant_coursework"),
    "experience": ("organization", "title", "start_date", "end_date", "location", "summary", "accomplishments"),
    "skill": ("name",), "project": ("name", "summary", "technologies"), "certification": ("name", "issuer"),
    "achievement": ("name", "details"), "award": ("name", "details"), "links": ("github", "linkedin", "portfolio"),
}


def manual_question(text: str) -> bool:
    return bool(_MANUAL.search(_normalized(text)))


def question_key(text: str) -> str:
    return _normalized(text).rstrip(" ?.")


class AnswerScope(TemplateModel):
    country: str | None = Field(default=None, max_length=240)
    employer: str | None = Field(default=None, max_length=240)
    role: str | None = Field(default=None, max_length=240)
    career_id: UUID | None = None

    @field_validator("country", "employer", "role")
    @classmethod
    def nonblank(cls, value):
        return " ".join(value.split()) or None if value is not None else None

    def keys(self):
        return {key: (_country(value) if key == "country" else _normalized(value) if isinstance(value, str) else value)
                for key, value in self.model_dump().items() if value is not None}


class AnswerEdit(TemplateModel):
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=4000)
    scope: AnswerScope = Field(default_factory=AnswerScope)
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=12)
    valid_until: date | None = None

    @field_validator("question", "answer")
    @classmethod
    def readable(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 and char not in "\t\n\r" or 0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ValueError("Enter readable text.")
        return value


class AnswerUpdate(AnswerEdit, VersionGuard):
    pass


class AnswerVersion(AnswerEdit):
    confirmed: bool = False
    withdrawn: bool = False
    evidence_digest: str | None = None


class ReviewQuestion(TemplateModel):
    text: str = Field(min_length=1, max_length=500)
    kind: Literal["screening", "manual"] = "screening"
    evidence_term: str | None = Field(default=None, max_length=80)
    required: bool = True

    @field_validator("text", "evidence_term")
    @classmethod
    def readable(cls, value):
        return None if value is None else AnswerEdit.readable(value)


class ApplicationQuestion(ReviewQuestion):
    id: UUID = Field(default_factory=uuid4)
    standard: StandardField | None = None


def confirmed_facts(knowledge):
    profile = knowledge.profile_store.get_profile(include_evidence=True)
    if profile is None:
        return []
    facts = knowledge.resume_facts(profile, {key: fields for key, fields in _FACT_FIELDS.items() if key != "links"})
    for field in _FACT_FIELDS["links"]:
        value = getattr(profile.professional.links, field)
        if value and set(profile.confirmed_fields) & {"professional", "professional.links", f"professional.links.{field}"}:
            facts.append({"category": "links", "field": field, "text": str(value),
                          "entry_id": profile.professional.links.provenance.record_id, "sources": []})
    return facts


def evidence_digest(ids, facts):
    selected = {str(value) for value in ids}
    entries = [fact for fact in facts if fact["entry_id"] in selected]
    if len({fact["entry_id"] for fact in entries}) != len(selected):
        return None
    canonical = json.dumps(sorted(entries, key=lambda fact: (fact["entry_id"], fact["field"], fact["text"])), sort_keys=True)
    return sha256(canonical.encode()).hexdigest()


def bank_status(answer: AnswerVersion, facts, today: date):
    if manual_question(answer.question):
        return "manual"
    if answer.withdrawn:
        return "withdrawn"
    if not answer.confirmed:
        return "unconfirmed"
    if answer.valid_until is not None and answer.valid_until < today:
        return "outdated"
    if answer.evidence_ids and answer.evidence_digest != evidence_digest(answer.evidence_ids, facts):
        return "outdated"
    return "confirmed"


def resolution(status, *, value=None, evidence=None, source=None, answer_id=None, suggestions=None):
    return {"status": status, "value": value, "evidence": evidence or [], "source": source,
            "answer_id": answer_id, "suggestions": suggestions or []}


def resolve_standard(question, *, context, personal, authorizations, facts, country_conflict, today):
    field = question.standard
    if field in _PERSONAL:
        value = personal.get(_PERSONAL[field])
        if field in ("email", "phone") and isinstance(value, list):
            values = list(dict.fromkeys(value))
            if len(values) > 1:
                return resolution("ambiguous")
            value = values[0]
        return resolution("answered", value=value, source="profile") if value is not None else resolution("missing")
    if field == "address":
        address = {key.rsplit(".", 1)[1]: personal[key] for key in _ADDRESS if key in personal}
        if {"address_line1", "city", "country"} <= address.keys():
            return resolution("answered", value=address, source="profile")
        return resolution("incomplete" if address else "missing")
    if field in ("education", "experience", "links"):
        records = {}
        for fact in facts:
            if fact["category"] != field:
                continue
            record = records.setdefault(fact["entry_id"], {})
            record.setdefault(fact["field"], []).append(fact["text"])
        if records:
            return resolution("answered", value=list(records.values()), evidence=list(records), source="knowledge")
        return resolution("missing")
    if country_conflict:
        return resolution("conflicting")
    if not context.country:
        return resolution("ambiguous")
    records = [item for item in authorizations if _country(item.country) == _country(context.country)]
    if not records:
        return resolution("missing")
    current = [item for item in records if item.expires_on is None or item.expires_on >= today]
    if not current:
        return resolution("outdated")
    key = "authorized" if field == "work_authorization" else "sponsorship_required"
    values = {getattr(item, key) for item in current if getattr(item, key) is not None}
    if len(values) > 1:
        return resolution("conflicting")
    if not values or any(getattr(item, key) is None for item in current):
        return resolution("missing")
    return resolution("answered", value=values.pop(), source="profile")


def resolve_screening(question, *, context, answers, facts, today, job_terms=(), country_conflict=False):
    if question.kind == "manual" or manual_question(question.text):
        return resolution("manual")
    if country_conflict:
        return resolution("conflicting")
    context_keys = context.keys()
    candidates = []
    for identifier, answer in answers:
        scope = answer.scope.keys()
        if not answer.withdrawn and question_key(answer.question) == question_key(question.text) and all(
            context_keys.get(key) == value for key, value in scope.items()
        ):
            candidates.append((identifier, answer, set(scope)))
    # Two incomparable scopes of equal or different size can both be most specific.
    best = [(identifier, answer) for identifier, answer, keys in candidates
            if not any(keys < other for _, _, other in candidates)]
    if best:
        if len({answer.answer for _, answer in best}) > 1:
            return resolution("conflicting")
        statuses = {bank_status(answer, facts, today) for _, answer in best}
        if statuses != {"confirmed"}:
            return resolution("outdated" if "outdated" in statuses else "unconfirmed", answer_id=best[0][0])
        identifier, answer = best[0]
        return resolution("answered", value=answer.answer, evidence=answer.evidence_ids, source="answer_bank", answer_id=identifier)
    text = _normalized(question.text)
    terms = [question.evidence_term] if question.evidence_term else [
        fact["text"] for fact in facts if fact["category"] == "skill" and _phrase(fact["text"], text)
    ]
    if not terms and re.search(r"\b(?:project|experience|skills?|example)\b", text):
        terms = job_terms
    if terms:
        matching = [fact for fact in facts if fact["category"] not in ("education", "links")
                    and any(_phrase(term, _normalized(fact["text"])) for term in terms)][:6]
        if matching:
            return resolution("review", suggestions=matching)
    return resolution("missing")


PERSONAL_PATHS = tuple(_PERSONAL.values()) + _ADDRESS
