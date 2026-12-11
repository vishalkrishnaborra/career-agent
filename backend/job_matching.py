from __future__ import annotations

import heapq
import json
import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from hashlib import sha256
from threading import Lock
from typing import Annotated, Literal

from pydantic import Field, StrictBool, field_validator, model_validator

from backend.config import load_job_matching_defaults
from backend.job_models import JobData, JobError, JobModel, JobRequirements, JobStatus, Name, internship_listing
from backend.jobs import JobStore
from backend.knowledge import KnowledgeBase
from backend.profile import CareerPreferences, ProfileStore, WorkAuthorization

Eligibility = Literal["eligible", "ineligible", "uncertain"]
Outcome = Literal["met", "unmet", "unknown"]
Period = Literal["hour", "month", "year"]
Weight = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
_COUNTRY_ALIASES = {
    "usa": "usa", "us": "usa", "u.s": "usa", "u.s.": "usa", "u.s.a": "usa", "u.s.a.": "usa", "united states": "usa",
    "united states of america": "usa", "uk": "united kingdom", "u.k.": "united kingdom",
}
_SOFT_CITY_HINTS = {
    "usa": {"san francisco", "new york", "boston", "seattle", "austin", "los angeles", "chicago", "foster city",
            "mountain view", "palo alto", "sunnyvale", "san jose"},
    "india": {"bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "chennai", "gurugram", "gurgaon", "new delhi", "noida"},
}
_COMMON_COUNTRIES = frozenset(
    "USA|India|Canada|United Kingdom|France|Germany|Switzerland|Netherlands|Italy|Spain|Ireland|"
    "Australia|New Zealand|Singapore|Japan|Taiwan|China|South Korea|United Arab Emirates|Israel|"
    "Brazil|Mexico|Sweden|Denmark|Finland|Norway|Poland|Belgium|Austria|Portugal|Indonesia|"
    "Vietnam|Malaysia|Thailand|Philippines|Pakistan|Bangladesh|Kenya|South Africa|Argentina".lower().split("|")
)
_STATUS_ORDER = {"eligible": 0, "uncertain": 1, "ineligible": 2}
_DEGREES = ("associate", "bachelor", "master", "doctorate")
_SKILL_ITEM = re.compile(r"[\w.+#][\w .+#/-]{0,52}", re.UNICODE)


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _country(text: str) -> str:
    name = _normalized(text)
    return _COUNTRY_ALIASES.get(name, name)


def _employment(text: str) -> str:
    name = _normalized(text).replace("-", "").replace(" ", "")
    return {"intern": "internship", "temporarycontract": "contract"}.get(name, name)


def _period(text: str | None) -> Period | None:
    if not text:
        return None
    token = re.sub(r"[^a-z]", "", text.lower()).removeprefix("per")
    return {"hour": "hour", "hourly": "hour", "hr": "hour", "month": "month", "monthly": "month",
            "year": "year", "yearly": "year", "annual": "year", "annually": "year", "annum": "year"}.get(token)


class ScoreWeights(JobModel):
    qualifications: Weight
    role: Weight
    geography: Weight
    preferences: Weight

    @model_validator(mode="after")
    def positive(self) -> ScoreWeights:
        if not any(self.model_dump().values()):
            raise ValueError("Give at least one score component a positive weight.")
        return self


class MatchingDefaults(JobModel):
    weights: ScoreWeights
    country_weights: dict[Name, Fraction] = Field(min_length=1, max_length=40)
    semantic_prompt: str = Field(min_length=1, max_length=2_000)


_DEFAULTS = MatchingDefaults.model_validate(load_job_matching_defaults())


class PayFloor(JobModel):
    amount: float = Field(ge=0, allow_inf_nan=False)
    currency: Currency
    interval: Period


class AuthorizationInput(JobModel):
    country: Name
    authorized: StrictBool | None = None
    sponsorship_required: StrictBool | None = None
    expires_on: date | None = None

    @model_validator(mode="after")
    def has_status(self) -> AuthorizationInput:
        if self.authorized is None and self.sponsorship_required is None:
            raise ValueError("Enter at least one confirmed authorization or sponsorship status.")
        return self


class MatchSettings(JobModel):
    weights: ScoreWeights = Field(default_factory=lambda: _DEFAULTS.weights.model_copy())
    country_weights: dict[Name, Fraction] = Field(default_factory=dict, max_length=40)
    preferred_roles: list[Name] = Field(default_factory=list, max_length=30)
    excluded_companies: list[Name] = Field(default_factory=list, max_length=100)
    allowed_countries: list[Name] = Field(default_factory=list, max_length=40)
    allowed_locations: list[Name] = Field(default_factory=list, max_length=40)
    allowed_employment_types: list[Name] = Field(default_factory=list, max_length=20)
    allowed_work_modes: list[Literal["remote", "hybrid", "on_site"]] = Field(default_factory=list, max_length=3)
    minimum_compensation: PayFloor | None = None
    minimum_score: Weight = 0
    eligible_only: bool = False

    @field_validator("country_weights")
    @classmethod
    def unique_countries(cls, values):
        if len({_country(country) for country in values}) != len(values):
            raise ValueError("Use each country only once.")
        return values


class MatchCheck(JobModel):
    criterion: str
    outcome: Outcome
    explanation: str


class ScorePart(JobModel):
    factor: str
    points: float
    available: float
    reason: str


class JobMatch(JobModel):
    job_id: str
    title: str | None
    company: str | None
    locations: list[str]
    status: JobStatus
    eligibility: Eligibility
    score: float
    breakdown: list[ScorePart]
    checks: list[MatchCheck]
    filters: list[MatchCheck]
    matched_qualifications: list[str]
    missing_requirements: list[str]
    skill_gaps: list[str]


class RankedMatches(JobModel):
    items: list[JobMatch]
    total: int


SemanticIndex = Annotated[int, Field(strict=True, ge=0, le=23)]


class SemanticPair(JobModel):
    requirement: SemanticIndex
    skill: SemanticIndex


class SemanticPairs(JobModel):
    pairs: list[SemanticPair] = Field(max_length=12)


class SemanticInput(JobModel):
    requirements: list[str]
    confirmed_skills: list[str]

    def digest(self) -> str:
        return sha256(self.prompt().encode()).hexdigest()

    def prompt(self) -> str:
        return f"{_DEFAULTS.semantic_prompt}\nData:\n{self.model_dump_json()}"

    def accepts(self, result: SemanticPairs) -> bool:
        keys = {(pair.requirement, pair.skill) for pair in result.pairs}
        return len(keys) == len(result.pairs) and all(
            requirement < len(self.requirements) and skill < len(self.confirmed_skills)
            for requirement, skill in keys
        )


@dataclass(frozen=True)
class MatchContext:
    preferences: CareerPreferences
    settings: MatchSettings
    evidence: dict[str, list[dict]]
    authorizations: tuple[WorkAuthorization, ...]
    today: date
    employer_industries: dict[str, list[str]] = field(default_factory=dict)

    def fingerprint(self) -> bytes:
        value = [self.preferences.model_dump(mode="json"), self.settings.model_dump(mode="json"),
                 self.evidence, [value.model_dump(mode="json") for value in self.authorizations], self.today.isoformat(),
                 self.employer_industries]
        return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).digest()


def _skill_requirements(value: str) -> list[str] | None:
    items = [item.strip().rstrip(".") for item in re.split(r"[,;]|\s+and\s+", value, flags=re.I)]
    if not items or len(items) > 24 or any(
        not _SKILL_ITEM.fullmatch(item) or len(item.split()) > 5
        or re.search(r"\b(or|without|not|unless|optional|required|preferred|equivalent|years?)\b", item, re.I)
        for item in items
    ):
        return None
    return items


@dataclass(frozen=True)
class ListingRules:
    requirements: JobRequirements
    sponsorship: str | None
    needs_review: bool


def listing_requirements(job: JobData) -> ListingRules:
    """Read only narrow, explicit forms. Unsupported wording remains for human review."""
    inferred: dict = {}
    conflicting = set()
    unparsed = False

    def capture(key, value):
        if key in inferred and inferred[key] != value:
            conflicting.add(key)
        inferred[key] = value

    explicit_lines = set(filter(None, (job.eligibility or "").splitlines() + (job.work_authorization or "").splitlines()))
    text = "\n".join(filter(None, (job.eligibility, job.work_authorization, job.description)))
    skills_heading = None
    for line in text.splitlines():
        phrase = _normalized(re.sub(r"^[\s•*#-]+", "", line)).rstrip(".")
        if phrase in {"required skills", "required skills:", "preferred skills", "preferred skills:"}:
            skills_heading = phrase.rstrip(":").replace(" ", "_")
            continue
        if match := re.fullmatch(r"(required|preferred) skills:\s*(.{1,500})", phrase):
            skills = _skill_requirements(match[2])
            if skills is not None:
                capture(f"{match[1]}_skills", skills)
                continue
        if skills_heading and phrase:
            items = _skill_requirements(phrase)
            if items is not None and len(inferred.get(skills_heading, [])) + len(items) <= 24:
                inferred.setdefault(skills_heading, []).extend(items)
                continue
            skills_heading = None
        elif not phrase:
            skills_heading = None
        if re.fullmatch(r"(?:applicants|candidates|you) must be (?:a )?currently enrolled (?:student|students)", phrase):
            capture("student_required", True)
            continue
        if phrase in {"current students only", "currently enrolled students only", "student status: required"}:
            capture("student_required", True)
            continue
        if phrase in {"student status: not required", "current enrollment is not required"}:
            capture("student_required", False)
            continue
        if match := re.fullmatch(r"(?:graduation (?:year|years|window):|must graduate in) (20\d{2})(?:\s*(?:to|[-–])\s*(20\d{2}))?", phrase):
            first, last = int(match[1]), int(match[2] or match[1])
            if first <= last:
                capture("graduation_from", first)
                capture("graduation_through", last)
                continue
        if match := re.fullmatch(
            r"(?:minimum(?: of)? )?([0-9]{1,2})\+? years? of (?:(professional|work|internship|research) )?"
            r"experience(?: (?:required|minimum))?(?: (?:in|with) ([\w .+#-]{1,45}?))?(?: required)?", phrase,
        ):
            if int(match[1]) <= 80 and (phrase.startswith("minimum") or "+" in phrase or "required" in phrase):
                capture("minimum_years", float(match[1]))
                capture("experience_kind", "work" if match[2] == "professional" else match[2])
                capture("experience_field", match[3])
                continue
        if match := re.fullmatch(r"(?:minimum degree: )?(associate|bachelor|master|doctorate|phd)(?:'s)?(?: degree)?(?: (?:in) ([\w .&-]{1,60}))?(?: required)?", phrase):
            if phrase.startswith("minimum degree:") or phrase.endswith(" required"):
                capture("degree", "doctorate" if match[1] == "phd" else match[1])
                capture("field_of_study", match[2])
                continue
        if phrase == "work authorization required" or re.fullmatch(
            r"(?:applicants|candidates|you) must be (?:legally )?authorized to work(?: in [\w .]{1,45})?", phrase
        ):
            capture("authorization_required", True)
            if " in " in phrase:
                capture("countries", [phrase.rsplit(" in ", 1)[1]])
            continue
        if phrase in {"no visa sponsorship", "visa sponsorship is not available", "we do not sponsor visas"}:
            capture("sponsorship", "not_offered")
        elif phrase in {"visa sponsorship is available", "visa sponsorship offered"}:
            capture("sponsorship", "offered")
        elif phrase and (line in explicit_lines or re.search(
            r"\b(must|required|at least|minimum qualifications|requirements|eligibility|eligible|"
            r"citizen|citizenship|clearance|sponsorship|prerequisite)\b", phrase
        )):
            unparsed = True
    for key in conflicting:
        inferred.pop(key, None)
    if {"graduation_from", "graduation_through"} & conflicting:
        inferred.pop("graduation_from", None)
        inferred.pop("graduation_through", None)
    for primary, related in (("minimum_years", "experience_field"), ("degree", "field_of_study")):
        if {primary, related} & conflicting:
            inferred.pop(primary, None)
            inferred.pop(related, None)
    if {"minimum_years", "experience_field", "experience_kind"} & conflicting:
        for key in ("minimum_years", "experience_field", "experience_kind"):
            inferred.pop(key, None)
    explicit = job.requirements.model_dump(exclude_unset=True) if job.requirements else {}
    # Structured facts take precedence over inferred wording.
    inferred_sponsorship = inferred.pop("sponsorship", None)
    sponsorship = job.sponsorship or inferred_sponsorship
    if "graduation_from" in explicit or "graduation_through" in explicit:
        inferred.pop("graduation_from", None)
        inferred.pop("graduation_through", None)
    if "minimum_years" in explicit:
        inferred.pop("experience_field", None)
        inferred.pop("experience_kind", None)
    if "degree" in explicit:
        inferred.pop("field_of_study", None)
    return ListingRules(JobRequirements(**(inferred | explicit)), sponsorship, bool(conflicting) or unparsed)


def _countries(job: JobData, requirements: JobRequirements, known: set[str]) -> tuple[set[str], bool]:
    if requirements.countries:
        return {_country(item) for item in requirements.countries}, True
    locations = [{_country(part) for part in re.split(r"[,;()|]| [/-] ", location)} & (known - {"other"})
                 for location in job.locations]
    return set().union(*locations), bool(locations) and all(locations)


def _years(rows: list[dict], today: date) -> float | None:
    spans = []
    for row in rows:
        if row.get("kind") not in {"work", "internship", "research"} or not row.get("start_date"):
            continue
        start = date.fromisoformat(row["start_date"])
        end = date.fromisoformat(row["end_date"]) if row.get("end_date") else today if row.get("currently_working") else None
        if end is not None and start <= min(today, end):
            spans.append((start, min(today, end)))
    if not spans:
        return None
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))

    def anniversary(start: date, year: int) -> date:
        try:
            return start.replace(year=year)
        except ValueError:
            return date(year, 3, 1)

    total = 0.0
    for start, end in merged:
        completed = end.year - start.year - int(end < anniversary(start, end.year))
        last = anniversary(start, start.year + completed)
        remaining = (end - last).days
        total += completed + (remaining / (anniversary(start, last.year + 1) - last).days if remaining else 0)
    return total


def _degree(text: str) -> int | None:
    token = re.sub(r"[^a-z0-9]", "", _normalized(text))
    aliases = {"aa": "associate", "as": "associate", "bs": "bachelor", "ba": "bachelor", "bsc": "bachelor",
               "be": "bachelor", "btech": "bachelor", "ms": "master", "ma": "master", "msc": "master",
               "mtech": "master", "mba": "master", "phd": "doctorate", "dphil": "doctorate", "doctoral": "doctorate"}
    group = aliases.get(token) or next((degree for degree in _DEGREES if token.startswith(degree)), None)
    return _DEGREES.index(group) if group else None


def _authorization(country: str, records: tuple[WorkAuthorization, ...], sponsorship: str | None,
                   required: bool | None, today: date) -> Outcome:
    matching = [item for item in records if _country(item.country) == country
                and (item.expires_on is None or item.expires_on >= today)]
    if not matching:
        return "unknown"
    outcomes = set()
    for item in matching:
        if sponsorship == "not_offered" and item.sponsorship_required is True:
            outcomes.add("unmet")
        elif item.authorized is True and (item.sponsorship_required is False or sponsorship == "offered"):
            outcomes.add("met")
        elif required is True and item.authorized is False and sponsorship != "offered":
            outcomes.add("unmet")
        else:
            outcomes.add("unknown")
    return outcomes.pop() if len(outcomes) == 1 else "unknown"


def _pay(job: JobData, floor: PayFloor) -> Outcome:
    pay = job.compensation
    if not pay or pay.currency != floor.currency or _period(pay.interval) != floor.interval:
        return "unknown"
    if pay.minimum is not None and pay.minimum >= floor.amount:
        return "met"
    if pay.maximum is not None and pay.maximum < floor.amount:
        return "unmet"
    return "unknown"


def confirmed_skill_labels(evidence: dict, today: date) -> dict[str, str]:
    labels = {}
    for row in evidence.get("skill", []):
        if row.get("name"):
            labels[_normalized(row["name"])] = "confirmed skill"
    for row in evidence.get("project", []):
        for technology in row.get("technologies", []):
            labels.setdefault(_normalized(technology), "technology in a confirmed project")
    for row in evidence.get("certification", []):
        if row.get("name") and row.get("expires_on") and date.fromisoformat(row["expires_on"]) >= today:
            labels.setdefault(_normalized(row["name"]), "confirmed certification")
    return labels


def evaluate(job_id: str, job: JobData, status: JobStatus, context: MatchContext, moment: datetime) -> JobMatch:
    settings, prefs, evidence = context.settings, context.preferences, context.evidence
    rules = listing_requirements(job)
    requirements, sponsorship = rules.requirements, rules.sponsorship
    weights = settings.country_weights or prefs.preferred_country_weights or _DEFAULTS.country_weights
    geography = {_country(country): weight for country, weight in weights.items()}
    known = set(_COMMON_COUNTRIES) | set(geography) | {_country(country) for country in settings.allowed_countries}
    countries, locations_complete = _countries(job, requirements, known)
    checks: list[MatchCheck] = []
    filters: list[MatchCheck] = []
    matched, missing, gaps = [], [], []
    qualification_points: list[float] = []
    uncertain_qualification = False

    def record(criterion, outcome, explanation, *, qualification=False, label=None):
        nonlocal uncertain_qualification
        checks.append(MatchCheck(criterion=criterion, outcome=outcome, explanation=explanation))
        if qualification:
            qualification_points.append(float(outcome == "met"))
            (matched if outcome == "met" else missing).append(label or criterion)
            uncertain_qualification |= outcome == "unknown"

    if status == "expired" or (job.deadline and job.deadline <= moment):
        record("Deadline and posting status", "unmet", "The listing expired or its stated deadline has passed.")
    elif job.deadline:
        record("Deadline and posting status", "met", "The stated application deadline has not passed.")
    else:
        record("Deadline and posting status", "unknown", "The listing gives no application deadline.")
    employment = _employment(job.employment_type) if job.employment_type else (
        "internship" if internship_listing(None, job.title) else ""
    )
    record("Employment type", "met" if employment else "unknown",
           f"The listing reports {job.employment_type}." if job.employment_type else
           "The listing title identifies an internship." if employment else "The listing gives no employment type.")
    record("Location", "met" if job.locations or countries else "unknown",
           "The listing supplies a location." if job.locations or countries else "The listing gives no location.")
    uncertainty = rules.needs_review or requirements.required_skills is None or not employment or not countries
    if rules.needs_review:
        record("Listing details need review", "unknown", "Some eligibility wording could not be interpreted reliably.")
    labels = confirmed_skill_labels(evidence, context.today)
    if requirements.required_skills is None:
        record("Required skills", "unknown", "The listing supplies no supported, explicit skills checklist.")
    for skill in {_normalized(skill): skill for skill in requirements.required_skills or []}.values():
        source = labels.get(_normalized(skill))
        record("Required skill", "met" if source else "unknown",
               f"{skill} is supported by a {source}." if source else f"{skill} has no confirmed match.",
               qualification=True, label=skill)
        if not source:
            gaps.append(skill)
    required_names = {_normalized(skill) for skill in requirements.required_skills or []}
    preferred = {_normalized(skill): skill for skill in requirements.preferred_skills if _normalized(skill) not in required_names}
    for name, skill in preferred.items():
        qualification_points.append(0.5 if name in labels else 0)
        if name in labels:
            matched.append(skill)
        else:
            gaps.append(skill)
    education = evidence.get("education", [])
    if requirements.student_required is True:
        enrollment = [row.get("currently_enrolled") for row in education]
        enrolled = any(row.get("currently_enrolled") is True and (
            not row.get("graduation_date") or date.fromisoformat(row["graduation_date"]) >= context.today
        ) for row in education)
        outcome = "met" if enrolled else "unmet" if enrollment and all(value is False for value in enrollment) else "unknown"
        reason = {
            "met": "A confirmed education record shows current enrollment.",
            "unmet": "The listing requires current enrollment. Confirmed education records report no current enrollment.",
            "unknown": "The listing requires current enrollment. Confirm your enrollment in Education.",
        }
        record("Student eligibility", outcome, reason[outcome],
               qualification=True)
    elif requirements.student_required is False:
        record("Student eligibility", "met", "The listing explicitly allows applicants without current enrollment.")
    elif employment == "internship" or (job.title and re.search(r"\bintern(?:ship)?\b", job.title, re.I)):
        uncertainty = True
        record("Student eligibility", "unknown", "The internship does not specify a recognized student eligibility rule.")
    if requirements.graduation_from is not None or requirements.graduation_through is not None:
        first, last = requirements.graduation_from or 1900, requirements.graduation_through or 2200
        relevant = education if requirements.student_required is not True else [
            row for row in education if row.get("currently_enrolled") is not False
        ]
        graduation = [
            date.fromisoformat(row["graduation_date"]).year
            if row.get("graduation_date") and (requirements.student_required is not True or row.get("currently_enrolled") is True)
            else None for row in relevant
        ]
        if any(year is not None and first <= year <= last for year in graduation):
            outcome = "met"
        elif graduation and None not in graduation:
            outcome = "unmet"
        else:
            outcome = "unknown"
        window = f"{first}–{last}" if requirements.graduation_from and requirements.graduation_through else (
            f"{first} or later" if requirements.graduation_from else f"{last} or earlier")
        record("Graduation year", outcome, f"The listing specifies {window}.", qualification=True)
    elif employment == "internship":
        record("Graduation year", "unknown", "The internship gives no recognized graduation window.")
    if requirements.degree or requirements.field_of_study:
        required_level = _DEGREES.index(requirements.degree) if requirements.degree else None
        qualifying = any(
            row.get("graduation_date") and date.fromisoformat(row["graduation_date"]) <= context.today
            and (required_level is None or (level := _degree(row.get("degree", ""))) is not None and level >= required_level)
            and (not requirements.field_of_study or _normalized(row.get("field_of_study", "")) == _normalized(requirements.field_of_study))
            for row in education
        )
        name = " in ".join(filter(None, (requirements.degree, requirements.field_of_study)))
        record("Education qualification", "met" if qualifying else "unknown",
               f"The listing specifies {name}. The check requires a confirmed completion date and matching qualification.",
               qualification=True, label=name)
    if requirements.minimum_years is not None:
        if requirements.experience_field and not requirements.experience_kind:
            amounts = [row["years_experience"] for row in evidence.get("skill", [])
                       if _normalized(row.get("name", "")) == _normalized(requirements.experience_field) and "years_experience" in row]
            years = max(amounts, default=None)
        else:
            experience = [
                row for row in evidence.get("experience", [])
                if (not requirements.experience_kind or requirements.experience_kind == row.get("kind"))
                and (not requirements.experience_field or _normalized(requirements.experience_field) == _normalized(row.get("title", "")))
            ]
            years = _years(experience, context.today)
        outcome = "met" if requirements.minimum_years == 0 or years is not None and years >= requirements.minimum_years else "unknown"
        detail = f"{requirements.minimum_years:g}+ years"
        if requirements.experience_kind:
            detail += f" of {requirements.experience_kind} experience"
        if requirements.experience_field:
            detail += f" in {requirements.experience_field}"
        coverage = "No comparable duration is confirmed." if years is None else f"Confirmed experience covers {years:.1f} years."
        record("Experience", outcome, f"The listing specifies {detail}. {coverage}", qualification=True, label=detail)
    else:
        record("Experience", "unknown", "The listing gives no recognized minimum duration.")
    if sponsorship:
        record("Visa sponsorship policy", "met",
               "The listing reports sponsorship is offered." if sponsorship == "offered" else "The listing says sponsorship is unavailable.")
    else:
        record("Visa sponsorship", "unknown", "The listing gives no recognized sponsorship policy.")
    if requirements.authorization_required is False and sponsorship != "not_offered":
        record("Work authorization", "met", "The structured listing reports no work authorization gate.")
    else:
        outcomes = [_authorization(country, context.authorizations, sponsorship, requirements.authorization_required, context.today)
                    for country in countries]
        denied = locations_complete and outcomes and all(item == "unmet" for item in outcomes)
        authorization = "met" if "met" in outcomes else "unmet" if denied else "unknown"
        reason = {
            "met": "Confirmed work authorization is compatible with the listed policy for a hiring country.",
            "unmet": "Confirmed authorization or sponsorship needs conflict with the listed policy across the identified hiring countries.",
            "unknown": "Confirm your country-specific authorization and check the employer’s sponsorship policy.",
        }
        record("Work authorization", authorization, reason[authorization])
        uncertainty |= authorization == "unknown"
    uncertainty |= uncertain_qualification
    eligibility = "ineligible" if any(check.outcome == "unmet" for check in checks) else "uncertain" if uncertainty else "eligible"

    def hard(label, known_outcome, text):
        filters.append(MatchCheck(criterion=label, outcome=known_outcome, explanation=text))

    excluded = {_normalized(name) for name in [*prefs.excluded_companies, *settings.excluded_companies]}
    if excluded:
        outcome = "unknown" if not job.company else "unmet" if _normalized(job.company) in excluded else "met"
        hard("Excluded companies", outcome, "Compared the listed company with your exclusions.")
    if settings.allowed_countries:
        allowed = {_country(value) for value in settings.allowed_countries}
        hard("Allowed countries", "met" if countries & allowed else "unmet" if locations_complete else "unknown",
             "Checked the posting’s identifiable countries against your allowed countries.")
    if settings.allowed_locations:
        allowed_locations = {_normalized(location) for location in settings.allowed_locations}
        listed_locations = {_normalized(value) for location in job.locations for value in (location, location.split(",", 1)[0])}
        hard("Allowed locations", "met" if listed_locations & allowed_locations else "unmet" if listed_locations else "unknown",
             "Compared named locations in the listing with your allowed locations.")
    if settings.allowed_employment_types:
        allowed_types = {_employment(value) for value in settings.allowed_employment_types}
        hard("Allowed employment types", "unknown" if not employment else "met" if employment in allowed_types else "unmet",
             "Checked the posting’s employment type against your filter.")
    if settings.allowed_work_modes:
        hard("Allowed work modes", "unknown" if not job.workplace_type else "met" if job.workplace_type in settings.allowed_work_modes else "unmet",
             "Checked the posting’s work mode against your filter.")
    if settings.minimum_compensation:
        hard("Minimum compensation", _pay(job, settings.minimum_compensation),
             "Requires the advertised range to support your minimum in the same currency and pay period.")

    roles = settings.preferred_roles or prefs.target_roles
    title = _normalized(job.title or "")
    role_fit = any(f" {_normalized(role)} " in f" {title} " for role in roles if role.strip())
    if not roles:
        role_fit = any(title and title == _normalized(row.get("title", "")) for row in evidence.get("experience", []))
    preferences = []
    if prefs.employment_types:
        preferences.append(employment in {_employment(item) for item in prefs.employment_types})
    if prefs.work_modes:
        preferences.append(job.workplace_type in prefs.work_modes)
    if prefs.preferred_locations:
        saved = {_normalized(item) for item in prefs.preferred_locations}
        preferences.append(bool(saved & {_normalized(location) for location in job.locations}))
    if prefs.industries:
        industries = context.employer_industries.get(_normalized(job.company or ""), [])
        preferences.append(bool({_normalized(industry) for industry in prefs.industries}
                                & {_normalized(industry) for industry in industries}))
    if prefs.seniority_preferences:
        preferences.append(any(f" {_normalized(level)} " in f" {title} " for level in prefs.seniority_preferences if level.strip()))
    if prefs.minimum_experience_years is not None or prefs.maximum_experience_years is not None:
        years = requirements.minimum_years
        lower = prefs.minimum_experience_years if prefs.minimum_experience_years is not None else 0
        upper = prefs.maximum_experience_years if prefs.maximum_experience_years is not None else float("inf")
        preferences.append(years is not None and lower <= years <= upper)
    pay = prefs.compensation
    if pay.minimum is not None and pay.currency and pay.interval and re.fullmatch(r"[A-Z]{3}", pay.currency.upper()):
        preferences.append(_pay(job, PayFloor(amount=pay.minimum, currency=pay.currency.upper(), interval=pay.interval)) == "met")
    record("Compensation", "met" if job.compensation else "unknown",
           "The listing provides compensation information." if job.compensation else "The listing does not provide compensation information.")
    rank_countries = countries or {country for country, cities in _SOFT_CITY_HINTS.items() if any(
        _normalized(location.split(",", 1)[0]) in cities for location in job.locations
    )}
    geographic_fit = max((geography.get(country, geography.get("other", 0)) for country in rank_countries), default=0)
    factors = [
        ("qualifications", sum(qualification_points) / (len(qualification_points) - 0.5 * len(preferred)) if qualification_points else 0,
         "Confirmed matches against the listing’s explicit qualifications. Preferred skills count half as much as required ones."),
        ("role", float(role_fit), "The title matches a preferred role or a confirmed role." if role_fit else "No configured or confirmed role matches the title."),
        ("geography", geographic_fit / max(geography.values(), default=1) if any(geography.values()) else 0,
         "Uses the strongest configured country preference." if countries else
         "Uses a city hint for ranking only." if rank_countries else "No hiring country could be identified."),
        ("preferences", sum(preferences) / len(preferences) if preferences else 0,
         f"{sum(preferences)} of {len(preferences)} configured work preferences matched."),
    ]
    values = settings.weights.model_dump()
    if not preferences:
        values["preferences"] = 0
    total = sum(values.values()) or 1
    breakdown = [
        ScorePart(factor=factor, available=round(values[factor] / total * 100, 2),
                  points=round(fraction * values[factor] / total * 100, 2), reason=reason)
        for factor, fraction, reason in factors if values[factor]
    ]
    score = round(min(100, sum(part.points for part in breakdown)), 2)
    if settings.minimum_score:
        hard("Minimum fit score", "met" if score >= settings.minimum_score else "unmet", "Compared the local fit score with your minimum.")
    return JobMatch(
        job_id=job_id, title=job.title, company=job.company, locations=job.locations, status=status,
        eligibility=eligibility, score=score, breakdown=breakdown, checks=checks, filters=filters,
        matched_qualifications=list(dict.fromkeys(matched)), missing_requirements=list(dict.fromkeys(missing)),
        skill_gaps=list(dict.fromkeys(gaps)),
    )


class JobMatching:
    def __init__(self, jobs: JobStore, profiles: ProfileStore, knowledge: KnowledgeBase):
        self.jobs = jobs
        self.profiles = profiles
        self.knowledge = knowledge
        self._cache = OrderedDict()
        self._lock = Lock()

    def settings(self) -> MatchSettings:
        stored = self.jobs.matching_settings()
        return MatchSettings.model_validate_json(stored) if stored else MatchSettings()

    def save_settings(self, settings: MatchSettings) -> MatchSettings:
        self.jobs.save_matching_settings(settings.model_dump_json())
        return settings

    def save_authorization(self, data: AuthorizationInput) -> None:
        self.profiles.save_work_authorization(WorkAuthorization.model_validate(data.model_dump()), _country, authorized=True)

    def apply_learned_preferences(self, preferences, career_id=None):
        learning = getattr(self, "learning", None)
        mode = learning.effective("work_mode", career_id, "ranking") if learning else None
        return preferences.model_copy(update={"work_modes": [mode]}) if mode else preferences

    def context(self, today: date, *, private: bool = True, career_id=None) -> MatchContext:
        profile = self.profiles.get_profile()
        resolver = getattr(self, "career_preferences", None)
        scoped = resolver(career_id) if resolver and career_id else None
        preferences = self.apply_learned_preferences(
            scoped or (profile.preferences if profile else CareerPreferences()), career_id
        )
        return MatchContext(
            preferences, self.settings(),
            self.knowledge.confirmed_match_evidence(profile) if profile else {},
            tuple(self.profiles.confirmed_work_authorizations(authorized=True)) if private else (), today,
            {_normalized(entry.name): entry.industries for entry in self.jobs.employers()} if preferences.industries else {},
        )

    def detail(self, job_id: str) -> JobMatch:
        moment = datetime.now(UTC)
        job = self.jobs.get(job_id)
        context = self.context(moment.date())
        return self._evaluate(job.id, job.details.model_dump_json(), job.status, moment, context, context.fingerprint())

    def semantic_input(self, job_id: str) -> SemanticInput:
        job = self.jobs.get(job_id)
        profile = self.profiles.get_profile()
        evidence = self.knowledge.confirmed_match_evidence(profile) if profile else {}
        skills = confirmed_skill_labels(evidence, datetime.now(UTC).date())
        requirements = listing_requirements(job.details).requirements
        unmatched = sorted({_normalized(name) for name in requirements.required_skills or []
                            if _normalized(name) not in skills and _skill_requirements(name) == [name]})[:24]
        confirmed = sorted(name for name in skills if _skill_requirements(name) == [name])
        if not unmatched or not confirmed:
            raise JobError(409, "Semantic review needs an unmatched explicit requirement and at least one confirmed skill label.")
        if len(confirmed) > 24:
            requirement_terms = [set(re.findall(r"[^\W_]+", label)) for label in unmatched]

            def overlap(label):
                terms = set(re.findall(r"[^\W_]+", label))
                return max(len(terms & wanted) for wanted in requirement_terms)

            confirmed.sort(key=overlap, reverse=True)
        return SemanticInput(requirements=unmatched, confirmed_skills=confirmed[:24])

    def _evaluate(self, job_id, details, status, moment, context, fingerprint, *, force=False):
        revision = sha256(details.encode()).digest()
        key = (job_id, revision, status, fingerprint)
        with self._lock:
            cached = self._cache.get(key)
            if not force and cached and (cached[0] is None or cached[0] > moment):
                self._cache.move_to_end(key)
                return cached[1]
        job = JobData.model_validate_json(details)
        result = evaluate(job_id, job, status, context, moment)
        with self._lock:
            expiry = job.deadline if job.deadline and job.deadline > moment else None
            self._cache[key] = (expiry, result)
            self._cache.move_to_end(key)
            if len(self._cache) > 12_000:
                self._cache.popitem(last=False)
        return result

    def evaluate_rows(self, rows, moment: datetime, context: MatchContext, *, force: bool = False):
        fingerprint = context.fingerprint()
        for row in rows:
            yield row, self._evaluate(row["id"], row["details"], row["effective"], moment, context, fingerprint, force=force)

    def ranked(self, *, limit: int, offset: int, eligibility: Eligibility | None = None,
               show_filtered: bool = False) -> RankedMatches:
        moment = datetime.now(UTC)
        context = self.context(moment.date())
        fingerprint = context.fingerprint()
        desired = eligibility or ("eligible" if context.settings.eligible_only else None)
        total = 0

        def candidates():
            nonlocal total
            for row in self.jobs.matching_candidates(moment.timestamp(), include_expired=desired == "ineligible" or show_filtered):
                item = self._evaluate(row["id"], row["details"], row["effective"], moment, context, fingerprint)
                if desired and item.eligibility != desired:
                    continue
                if not show_filtered and any(check.outcome != "met" for check in item.filters):
                    continue
                total += 1
                yield item

        items = heapq.nsmallest(offset + limit, candidates(), key=lambda item: (
            _STATUS_ORDER[item.eligibility], -item.score, item.job_id,
        ))
        return RankedMatches(items=items[offset:], total=total)

    def summary(self) -> dict:
        moment = datetime.now(UTC)
        context = self.context(moment.date(), private=False)
        fingerprint = context.fingerprint()
        counts = dict.fromkeys(_STATUS_ORDER, 0)
        best = None
        for row in self.jobs.matching_candidates(moment.timestamp(), include_expired=False, recent_limit=100):
            item = self._evaluate(row["id"], row["details"], row["effective"], moment, context, fingerprint)
            counts[item.eligibility] += 1
            if item.eligibility != "ineligible" and all(check.outcome == "met" for check in item.filters):
                best = item.score if best is None else max(best, item.score)
        return {**counts, "best_score": best}
