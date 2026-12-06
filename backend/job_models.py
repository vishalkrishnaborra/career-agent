from __future__ import annotations

import ipaddress
import re
from datetime import UTC, date, datetime, time
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

Provider = Literal["greenhouse", "lever", "ashby"]
SourceKind = Provider | Literal["manual"]
EmployerGroup = Literal[
    "early_stage", "growth_stage", "mid_sized", "unicorn", "maang", "enterprise",
    "research", "non_tech", "other",
]
JobStatus = Literal["open", "expired", "unknown"]
RefreshStatus = Literal["never", "running", "complete", "unchanged", "partial", "rate_limited", "unavailable", "restricted", "invalid", "timeout", "paused"]
BoardToken = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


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
    @model_validator(mode="after")
    def validate_content(self) -> ManualJob:
        if self.description is not None:
            self.description = self.description.strip() or None
        if not any((self.title, self.description, self.posting_url, self.application_url)):
            raise ValueError("Enter a job link, description or title.")
        return self


class SourceInput(JobModel):
    provider: Provider
    board: BoardToken
    company: Name
    employer_group: EmployerGroup = "other"
    region: Literal["global", "eu"] = "global"
    permission_confirmed: StrictBool

    @model_validator(mode="after")
    def european_lever(self) -> SourceInput:
        if not self.permission_confirmed:
            raise ValueError("Confirm that your use of the board is permitted.")
        if self.region == "eu" and self.provider != "lever":
            raise ValueError("The EU option is only available for Lever sites.")
        return self


class SourceUpdate(JobModel):
    enabled: StrictBool
    company: Name | None = None
    employer_group: EmployerGroup | None = None


class SourceView(JobModel):
    id: str
    provider: Provider
    board: BoardToken
    company: Name
    employer_group: EmployerGroup
    region: Literal["global", "eu"]
    enabled: bool
    status: RefreshStatus
    last_checked: AwareDatetime | None
    last_complete: AwareDatetime | None
    next_allowed: AwareDatetime | None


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
