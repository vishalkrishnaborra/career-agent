from __future__ import annotations

import heapq
import re
from datetime import UTC, datetime
from threading import Event
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from backend.job_matching import JobMatch, JobMatching
from backend.job_models import Disposition, Eligibility, JobError, JobModel, JobStatus, JobView, Name, OpportunitySearch
from backend.jobs import JobStore


class OpportunityRow(JobModel):
    id: UUID
    title: str | None
    company: str | None
    locations: list[str]
    status: JobStatus
    eligibility: Eligibility
    score: float
    disposition: Disposition
    last_seen: datetime


class OpportunityPage(JobModel):
    items: list[OpportunityRow]
    total: int


class OpportunityDetail(JobModel):
    job: JobView
    match: JobMatch
    sources: dict[str, str]


class SavedSearchInput(JobModel):
    name: Name
    search: OpportunitySearch


class SavedSearch(SavedSearchInput):
    id: UUID


class NaturalSearch(JobModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class BulkJobs(JobModel):
    ids: list[UUID] = Field(min_length=1, max_length=100)
    action: Literal["shortlisted", "dismissed", "new", "reevaluate"]
    learning_career_id: UUID | None = None

    @field_validator("ids")
    @classmethod
    def unique_jobs(cls, values: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(values))


def interpret_search(text: str) -> OpportunitySearch:
    """Translate a small, visible search grammar. Unrecognized words remain literal search terms."""
    text = " ".join(text.strip().rstrip("?!").split())
    text = re.sub(r"^(?:(?:please )?(?:find|show(?: me)?|search for|look for|list)\s+)", "", text, flags=re.I)
    company = location = ""
    qualifiers = re.split(r"\s+(in|at)\s+", text, flags=re.I)
    if len(qualifiers) in (3, 5) and len({item.lower() for item in qualifiers[1::2]}) == len(qualifiers[1::2]):
        clauses = dict(zip((item.lower() for item in qualifiers[1::2]), qualifiers[2::2]))
        text, company, location = qualifiers[0], clauses.get("at", ""), clauses.get("in", "")
    workplace = None
    if match := re.search(r"\b(remote|hybrid|on[- ]site)\b", text, re.I):
        workplace = {"remote": "remote", "hybrid": "hybrid"}.get(match[1].lower(), "on_site")
        text = text[:match.start()] + " " + text[match.end():]
    employment = ""
    if match := re.search(r"\b(internships?|interns?|full[- ]time|part[- ]time|contract)\b", text, re.I):
        employment = "intern" if match[1].lower().startswith("intern") else match[1].lower().replace(" ", "-")
        text = text[:match.start()] + " " + text[match.end():]
    text = re.sub(r"\b(?:jobs|openings|opportunities|positions|roles)\s*$", "", text, flags=re.I)
    # Oversized clauses stay literal instead of being truncated into a different filter.
    if len(location) > 120 or len(company) > 120:
        return OpportunitySearch(query=" ".join(part for part in (text.strip(), company, location) if part))
    return OpportunitySearch(query=" ".join(text.split()), location=location, company=company,
                             workplace=workplace, employment_type=employment)


def _fit_order(match: JobMatch):
    return {"eligible": 0, "uncertain": 1, "ineligible": 2}[match.eligibility], -match.score


class JobWorkspace:
    def __init__(self, jobs: JobStore, matching: JobMatching):
        self.jobs = jobs
        self.matching = matching

    def search(self, criteria: OpportunitySearch, limit: int, offset: int, *,
               private: bool = True, cancelled: Event | None = None,
               discovery_window: tuple[float, float] | None = None,
               minimum_fit: int | None = None, moment: datetime | None = None, career_id: UUID | None = None,
               job_id: UUID | None = None) -> OpportunityPage:
        now = moment or datetime.now(UTC)
        context = self.matching.context(now.date(), private=private, career_id=career_id)
        eligibility = criteria.eligibility or ("eligible" if context.settings.eligible_only and not criteria.show_filtered else None)
        settings = context.settings
        hide_filtered = not criteria.show_filtered and criteria.view == "active" and any((
            settings.excluded_companies, context.preferences.excluded_companies,
            settings.allowed_countries, settings.allowed_locations, settings.allowed_employment_types,
            settings.allowed_work_modes, settings.minimum_compensation, settings.minimum_score,
        ))
        sql_paged = criteria.sort != "fit" and eligibility is None and not hide_filtered and minimum_fit is None
        rows = self.jobs.opportunity_candidates(now.timestamp(), criteria, window=(limit, offset) if sql_paged else None,
                                               discovery_window=discovery_window, ids=(str(job_id),) if job_id else ())
        total = next(rows) if sql_paged else 0

        def active_rows():
            try:
                for row in rows:
                    if cancelled is not None and cancelled.is_set():
                        return
                    yield row
            finally:
                rows.close()

        def candidates():
            nonlocal total
            for row, match in self.matching.evaluate_rows(active_rows(), now, context):
                if eligibility and match.eligibility != eligibility:
                    continue
                if minimum_fit is not None and (match.score < minimum_fit or match.eligibility == "ineligible"):
                    continue
                if hide_filtered and any(check.outcome != "met" for check in match.filters):
                    continue
                if not sql_paged:
                    total += 1
                yield row, match

        def order(pair):
            row, match = pair
            if criteria.sort == "recent":
                return -row["last_seen"], row["id"]
            if criteria.sort == "title":
                return (match.title or "").casefold(), row["id"]
            return *_fit_order(match), -row["last_seen"], row["id"]

        picked = list(candidates()) if sql_paged else heapq.nsmallest(offset + limit, candidates(), key=order)[offset:]
        return OpportunityPage(total=total, items=[
            OpportunityRow(
                id=row["id"], title=match.title, company=match.company, locations=match.locations, status=match.status,
                eligibility=match.eligibility, score=match.score, disposition=row["disposition"],
                last_seen=datetime.fromtimestamp(row["last_seen"], UTC),
            )
            for row, match in picked
        ])

    def detail(self, job_id: str) -> OpportunityDetail:
        job = self.jobs.get(job_id)
        now = datetime.now(UTC)
        context = self.matching.context(now.date())
        row = {"id": job.id, "details": job.details.model_dump_json(), "effective": job.status}
        _, match = next(self.matching.evaluate_rows([row], now, context))
        names = {source.id: f"{source.company} · {source.board}" for source in self.jobs.sources()}
        return OpportunityDetail(job=job, match=match, sources={
            observation.reference: names.get(observation.source_id, observation.source_id)
            for observation in job.observations if observation.provider != "manual"
        })

    def bulk(self, command: BulkJobs) -> int:
        ids = [str(job_id) for job_id in command.ids]
        if command.action != "reevaluate":
            return self.jobs.dispositions(ids, command.action)
        now = datetime.now(UTC)
        rows = self.jobs.opportunity_candidates(now.timestamp(), OpportunitySearch(view="all"), ids=tuple(ids))
        return sum(1 for _ in self.matching.evaluate_rows(rows, now, self.matching.context(now.date()), force=True))

    def check_sources(self, ids: list[UUID]) -> None:
        if ids and not set(ids) <= {UUID(item.id) for item in self.jobs.sources() if item.enabled}:
            raise JobError(409, "Select enabled, configured sources.")
