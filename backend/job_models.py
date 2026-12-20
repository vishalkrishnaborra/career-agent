from __future__ import annotations

import ipaddress
import re
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

Provider = Literal["greenhouse", "lever", "ashby", "smartrecruiters", "github", "career_rss"]
SourceKind = Provider | Literal["manual"]
ManualPlatform = Literal["linkedin", "indeed", "glassdoor", "wellfound", "handshake", "naukri", "career_page", "github", "other"]
EmployerGroup = Literal[
    "early_stage", "growth_stage", "mid_sized", "unicorn", "maang", "enterprise",
    "research", "non_tech", "semiconductor", "aerospace", "other",
]
JobStatus = Literal["open", "expired", "unknown"]
Disposition = Literal["new", "shortlisted", "dismissed"]
Eligibility = Literal["eligible", "ineligible", "uncertain"]
RefreshStatus = Literal["never", "running", "complete", "unchanged", "partial", "rate_limited", "unavailable", "restricted", "invalid", "timeout", "paused"]
BoardToken = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
SourceKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=242)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


def internship_listing(employment_type: str | None, title: str | None) -> bool:
    if employment_type:
        return employment_type.strip().casefold() in {"intern", "internship"}
    return bool(re.search(r"\bintern(?:ship)?\b", title or "", re.I))


class JobError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        super().__init__(detail)


class JobModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def safe_job_url(value: str | None) -> str | None:
    """Allow an explicit browser link. These URLs are never HTTP request targets."""
    if not value or len(value) > 2048 or any(ord(char) < 33 or ord(char) == 127 or ord(char) == 92 for char in value):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname
        if (
            url.scheme != "https" or not host or url.username is not None or url.password is not None
            or url.port not in (443, None) or not host.isascii()
            or not re.fullmatch(r"[a-z0-9.-]+", host)
            or "." not in host or host.endswith((".", ".local", ".localhost", ".internal", ".test"))
        ):
            return None
        labels = host.split(".")
        if any(not label or label.startswith("-") or label.endswith("-") for label in labels):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not any(character.isalpha() for character in labels[-1]) or labels[-1].startswith("0x"):
                return None
        else:
            if not address.is_global:
                return None
        query = [
            (key, item) for key, item in parse_qsl(url.query, keep_blank_values=True, max_num_fields=100)
            if not key.lower().startswith("utm_") and key.lower() not in {
                "gh_src", "lever-source", "fbclid", "gclid",
                "token", "access_token", "api_key", "key", "password", "auth", "signature",
            }
        ]
        return urlunsplit(("https", host, url.path or "/", urlencode(query), ""))
    except (UnicodeError, ValueError):
        return None


def canonical_job_url(value: str | None) -> str | None:
    if value is None:
        return None
    url = urlsplit(value)
    host = "job-boards.greenhouse.io" if url.hostname == "boards.greenhouse.io" else url.hostname
    path = url.path.rstrip("/") or "/"
    if host == "jobs.smartrecruiters.com":
        match = re.fullmatch(r"/([A-Za-z0-9_.-]+)/([0-9]+)(?:-[^/]+)?(?:/apply)?", path)
        if match:
            return f"https://{host}/{match[1].lower()}/{match[2]}"
    if host in {"job-boards.greenhouse.io", "jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"} and path.endswith("/apply"):
        path = path[:-6] or "/"
    return urlunsplit(("https", host or "", path, urlencode(sorted(parse_qsl(url.query, keep_blank_values=True))), ""))


class Compensation(JobModel):
    minimum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    interval: Name | None = None
    summary: ShortText | None = None

    @model_validator(mode="after")
    def validate_amounts(self) -> Compensation:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Minimum pay exceeds maximum pay.")
        if all(item is None for item in (self.minimum, self.maximum, self.summary)):
            raise ValueError("Enter a pay amount or summary.")
        return self


class JobRequirements(JobModel):
    required_skills: list[Name] | None = Field(default=None, max_length=24)
    preferred_skills: list[Name] = Field(default_factory=list, max_length=24)
    student_required: StrictBool | None = None
    graduation_from: int | None = Field(default=None, ge=1900, le=2200, strict=True)
    graduation_through: int | None = Field(default=None, ge=1900, le=2200, strict=True)
    minimum_years: float | None = Field(default=None, ge=0, le=80, allow_inf_nan=False)
    experience_field: Name | None = None
    experience_kind: Literal["work", "internship", "research"] | None = None
    degree: Literal["associate", "bachelor", "master", "doctorate"] | None = None
    field_of_study: Name | None = None
    authorization_required: StrictBool | None = None
    countries: list[Name] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def valid_window(self) -> JobRequirements:
        if self.graduation_from is not None and self.graduation_through is not None and self.graduation_from > self.graduation_through:
            raise ValueError("The graduation window is reversed.")
        return self


class JobData(JobModel):
    title: Name | None = None
    company: Name | None = None
    description: str | None = Field(default=None, max_length=24000)
    locations: list[Name] = Field(default_factory=list, max_length=24)
    employment_type: Name | None = None
    workplace_type: Literal["on_site", "hybrid", "remote"] | None = None
    compensation: Compensation | None = None
    eligibility: ShortText | None = None
    work_authorization: ShortText | None = None
    sponsorship: Literal["offered", "not_offered"] | None = None
    posting_date: AwareDatetime | None = None
    deadline: AwareDatetime | None = None
    posting_url: str | None = None
    application_url: str | None = None
    requirements: JobRequirements | None = None

    @field_validator("posting_url", "application_url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = safe_job_url(value)
        if clean is None:
            raise ValueError("Enter a public HTTPS job URL.")
        return clean

    @field_validator("posting_date", "deadline", mode="before")
    @classmethod
    def allow_calendar_date(cls, value, info):
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return datetime.combine(date.fromisoformat(value), time.max if info.field_name == "deadline" else time.min, UTC)
        return value


class ManualJob(JobData):
    platform: ManualPlatform | None = None

    @model_validator(mode="after")
    def validate_content(self) -> ManualJob:
        if self.description is not None:
            self.description = self.description.strip() or None
        if not any((self.title, self.description, self.posting_url, self.application_url)):
            raise ValueError("Enter a job link, description or title.")
        return self


class BoardReference(JobModel):
    provider: Provider
    board: SourceKey
    region: Literal["global", "eu"] = "global"

    @model_validator(mode="after")
    def validate_board(self) -> BoardReference:
        if self.region == "eu" and self.provider != "lever":
            raise ValueError("The EU option is only available for Lever sites.")
        segment = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}"
        pattern = f"{segment}/{segment}/{segment}" if self.provider == "github" else segment
        if not re.fullmatch(pattern, self.board):
            raise ValueError("Enter owner/repository/ref for GitHub or a single board identifier for other sources.")
        return self


def board_from_public_link(value: str | None) -> BoardReference | None:
    clean = safe_job_url(value)
    if not clean:
        return None
    url = urlsplit(clean)
    hosts = {
        "boards.greenhouse.io": ("greenhouse", "global"),
        "job-boards.greenhouse.io": ("greenhouse", "global"),
        "jobs.lever.co": ("lever", "global"), "jobs.eu.lever.co": ("lever", "eu"),
        "jobs.ashbyhq.com": ("ashby", "global"), "jobs.smartrecruiters.com": ("smartrecruiters", "global"),
    }
    provider = hosts.get(url.hostname)
    parts = url.path.strip("/").split("/")
    if provider and provider[0] == "greenhouse" and parts[0] == "embed":
        values = [value for key, value in parse_qsl(url.query) if key == "for"]
        if len(values) != 1:
            return None
        parts = values
    if url.hostname == "boards-api.greenhouse.io" and len(parts) >= 3 and parts[:2] == ["v1", "boards"]:
        provider, parts = ("greenhouse", "global"), parts[2:]
    if not provider or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", parts[0]):
        return None
    return BoardReference(provider=provider[0], region=provider[1], board=parts[0])


class SourceInput(BoardReference):
    company: Name
    employer_group: EmployerGroup = "other"
    permission_confirmed: StrictBool

    @field_validator("permission_confirmed")
    @classmethod
    def confirm_permission(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Confirm that your use of the source is permitted.")
        return value


class SourceUpdate(JobModel):
    enabled: StrictBool
    company: Name | None = None
    employer_group: EmployerGroup | None = None


class EmployerInput(JobModel):
    name: Name
    career_url: str
    industries: list[Name] = Field(min_length=1, max_length=10)
    markets: list[Name] = Field(min_length=1, max_length=20)
    categories: list[EmployerGroup] = Field(min_length=1, max_length=10)
    boards: list[BoardReference] = Field(default_factory=list, max_length=10)

    @field_validator("career_url")
    @classmethod
    def validate_career_url(cls, value: str) -> str:
        url = safe_job_url(value)
        if url is None:
            raise ValueError("Enter a public HTTPS careers link.")
        return url


class EmployerView(EmployerInput):
    id: BoardToken
    enabled: StrictBool = True


class EmployerUpdate(JobModel):
    enabled: StrictBool


class SourceView(JobModel):
    id: str
    provider: Provider
    board: SourceKey
    company: Name
    employer_group: EmployerGroup
    region: Literal["global", "eu"]
    enabled: bool
    status: RefreshStatus
    last_checked: AwareDatetime | None
    last_complete: AwareDatetime | None
    next_allowed: AwareDatetime | None
    message: str | None = None


class Observation(JobModel):
    reference: str
    provider: SourceKind
    source_id: str
    external_id: str
    active: bool
    first_seen: AwareDatetime
    last_seen: AwareDatetime
    last_changed: AwareDatetime
    posting_url: str | None
    application_url: str | None


class JobSummary(JobModel):
    id: str
    title: str | None
    company: str | None
    locations: list[str]
    status: JobStatus
    last_seen: AwareDatetime
    observation_count: int


class JobView(JobModel):
    id: str
    details: JobData
    status: JobStatus
    observations: list[Observation]
    field_sources: dict[str, str]


class RefreshResult(JobModel):
    source: SourceView
    received: int = 0
    added: int = 0
    updated: int = 0
    closed: int = 0
    skipped: int = 0


class OpportunitySearch(JobModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] = ""
    location: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    company: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    employment_type: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    workplace: Literal["remote", "hybrid", "on_site"] | None = None
    status: JobStatus | None = None
    eligibility: Eligibility | None = None
    source_id: UUID | None = None
    view: Literal["active", "shortlisted", "dismissed", "all"] = "active"
    sort: Literal["fit", "recent", "title"] = "fit"
    show_filtered: StrictBool = False


class DiscoveryScope(JobModel):
    search: OpportunitySearch = Field(default_factory=OpportunitySearch)
    limit: int = Field(default=20, strict=True, ge=1, le=20, exclude_if=lambda value: value == 20)
    source_ids: list[UUID] = Field(default_factory=list, max_length=4)
    job_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    career_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def selected_job_stays_local(self):
        if self.job_id and self.source_ids:
            raise ValueError("Evaluate a selected listing locally.")
        return self

    @field_validator("source_ids")
    @classmethod
    def unique_sources(cls, values: list[UUID]) -> list[UUID]:
        if len(set(values)) != len(values):
            raise ValueError("Select each source once.")
        return values


class SourceOutcome(JobModel):
    source_id: UUID
    status: RefreshStatus | Literal["skipped", "interrupted"]
    received: int = 0
    added: int = 0
    updated: int = 0
    message: str | None = None


class OpportunityMatchSummary(JobModel):
    id: UUID
    title: str | None
    company: str | None
    score: float
    eligibility: Eligibility


class OpportunityRunResult(JobModel):
    total: int
    job_ids: list[UUID] = Field(max_length=20)
    matches: list[OpportunityMatchSummary] = Field(default_factory=list, max_length=20)
