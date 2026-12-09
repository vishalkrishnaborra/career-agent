from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import Field, model_validator

from backend.cover_letters import CoverLetters
from backend.job_matching import evaluate
from backend.job_models import JobError, OpportunitySearch
from backend.resume_tailoring import TailoringStore, _clean, _job_digest, _phrase
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard
from backend.tailoring_policy import PolicyPin
from backend.vault import VaultError

MAX_PREPARATIONS = 6
PreparationIssue = Literal["job_unavailable", "career_required", "template_required", "scope_changed", "evaluation_failed",
                           "resume_failed", "resume_validation", "letter_failed", "letter_validation"]


class PreparationCommand(TemplateModel):
    command: str = Field(min_length=1, max_length=200)
    request_id: UUID
    job_ids: list[UUID] = Field(default_factory=list, max_length=MAX_PREPARATIONS)
    career_id: UUID | None = None


class PreparationScope(TemplateModel):
    job_ids: list[UUID] = Field(min_length=1, max_length=MAX_PREPARATIONS)
    career_id: UUID | None = None

    @model_validator(mode="after")
    def unique_jobs(self):
        if len(set(self.job_ids)) != len(self.job_ids):
            raise ValueError("Select each target job once.")
        return self


class PreparationTarget(TemplateModel):
    job_id: UUID
    career_id: UUID | None = None
    career_version: int | None = None
    template_id: UUID | None = None
    template_version: int | None = None
    listing_digest: str | None = None
    policy: PolicyPin | None = Field(default=None, exclude_if=lambda value: value is None)
    issue: PreparationIssue | None = None


class PreparationProgress(TemplateModel):
    job_id: UUID
    phase: Literal["evaluating", "evaluated", "preparing", "complete"] = "evaluating"
    draft_id: UUID | None = None
    missing: int = 0
    issues: list[PreparationIssue] = Field(default_factory=list, max_length=4)


def interpret_preparation(command: str) -> bool:
    """Return whether the user requests the current shortlist."""
    cleaned = _clean(command).casefold().rstrip(".!")
    pattern = (
        r"(?:please )?(?:prepare|tailor|draft|generate) (?:my |a )?"
        r"(?:(?:application )?documents?|resumes?(?: and (?:a )?cover letters?)?)"
        r" for (?:my |the |these )?(?P<scope>shortlisted jobs|selected jobs?|this job)"
    )
    match = re.fullmatch(pattern, cleaned)
    if not match:
        raise TemplateError(422, "Try “Prepare resumes for shortlisted jobs” or “Prepare documents for selected jobs”.")
    return match["scope"] == "shortlisted jobs"


def _career_for(job, careers, requested):
    if requested:
        return next((item for item in careers if item.id == requested), None)
    if len(careers) == 1:
        return careers[0]
    title = _clean(job.details.title or "").casefold()
    matches = [(max((len(role) for role in item.preferences.target_roles if _phrase(role, title)), default=0), item)
               for item in careers]
    best = max((points for points, _ in matches), default=0)
    candidates = [item for points, item in matches if points == best and points > 0]
    return candidates[0] if len(candidates) == 1 else None


class Preparation:
    def __init__(self, tailoring: TailoringStore):
        self.tailoring = tailoring
        self.letters = CoverLetters(tailoring)
        self.workspace = tailoring.workspace

    def command_scope(self, command: PreparationCommand) -> PreparationScope:
        shortlist = interpret_preparation(command.command)
        jobs = command.job_ids
        if shortlist:
            if jobs:
                raise TemplateError(422, "Choose selected jobs or the shortlist in one command.")
            result = self.workspace.search(OpportunitySearch(view="shortlisted", show_filtered=True),
                                           MAX_PREPARATIONS + 1, 0, private=False)
            if result.total > MAX_PREPARATIONS:
                raise TemplateError(422, f"Select up to {MAX_PREPARATIONS} jobs for one preparation batch.")
            jobs = [item.id for item in result.items]
        if not jobs or len(set(jobs)) != len(jobs):
            raise TemplateError(422, "Select one or more distinct jobs first.")
        return PreparationScope(job_ids=jobs, career_id=command.career_id)

    def plan(self, scope: PreparationScope):
        careers = self.tailoring.configured_careers()
        targets = []
        for job_id in scope.job_ids:
            target = PreparationTarget(job_id=job_id)
            try:
                job = self.workspace.jobs.get(str(job_id))
            except JobError:
                target.issue = "job_unavailable"
            else:
                target.listing_digest = _job_digest(job.details)
                career = _career_for(job, careers, scope.career_id)
                if not career:
                    target.issue = "career_required"
                else:
                    target.career_id, target.career_version = career.id, career.version
                    try:
                        template = self.tailoring.configured_template(career)
                    except TemplateError:
                        target.issue = "template_required"
                    else:
                        target.template_id, target.template_version = template.id, template.version
                        target.policy = self.tailoring.policies.effective(career.id)[0]
            targets.append(target)
        return targets

    def _inputs(self, target):
        job = self.workspace.jobs.get(str(target.job_id))
        career = next((item for item in self.tailoring.configured_careers() if item.id == target.career_id), None)
        if not career or career.version != target.career_version or _job_digest(job.details) != target.listing_digest:
            raise TemplateError(409, "The listing or career profile changed after planning.")
        template = self.tailoring.configured_template(career)
        if (template.id, template.version) != (target.template_id, target.template_version):
            raise TemplateError(409, "The template changed after planning.")
        if self.tailoring.policies.effective(career.id)[0] != target.policy:
            raise TemplateError(409, "The effective tailoring policy changed after planning.")
        return job, career, template

    def evaluate(self, target):
        job, career, _ = self._inputs(target)
        moment = datetime.now(UTC)
        matching = self.workspace.matching
        context = replace(matching.context(moment.date(), private=False),
                          preferences=matching.apply_learned_preferences(career.preferences, career.id))
        return len(evaluate(str(job.id), job.details, job.status, context, moment).missing_requirements)

    def prepare(self, target, progress, permit):
        identifier, version = self.prepare_text(target, permit)
        progress.draft_id = identifier
        try:
            resume = self.tailoring.render(identifier, VersionGuard(expected_version=version), permit=permit, reuse=True)
            checks = resume["render"]["checks"]
            if (not checks["page_limit_met"] or not checks["text_extractable"] or checks["missing_text_slots"]
                    or resume["policy_issues"] or resume["stale_reasons"]):
                progress.issues.append("resume_validation")
        except (TemplateError, VaultError):
            progress.issues.append("resume_failed")
        try:
            letter_version = self.letters.ensure(identifier, permit)
            letter = self.letters.render(identifier, VersionGuard(expected_version=letter_version), permit=permit, reuse=True)
            if letter["issues"]:
                progress.issues.append("letter_validation")
        except (TemplateError, VaultError):
            progress.issues.append("letter_failed")
        return progress

    def prepare_text(self, target, permit):
        job, career, template = self._inputs(target)
        identifier = uuid5(NAMESPACE_URL, "friday:preparation:" + target.model_dump_json())
        version = self.tailoring.prepare_draft(identifier, job.id, career, template, target.listing_digest, permit, policy_pin=target.policy)
        return identifier, version

    def report(self, targets, progress):
        by_job = {item.job_id: item for item in progress}
        careers = {career.id: career.name for career in self.tailoring.configured_careers()}
        templates = {item.id: item.name for item in self.tailoring.templates.list()}
        rows = []
        for target in targets:
            item = by_job.get(target.job_id)
            row = {**(item.model_dump() if item else {"phase": "queued", "issues": [target.issue] if target.issue else [],
                                                     "missing": 0, "draft_id": None}),
                   "job_id": target.job_id, "resume": None, "letter": None, "missing_information": [],
                   "career": careers.get(target.career_id), "career_version": target.career_version,
                   "template": templates.get(target.template_id), "template_version": target.template_version}
            try:
                job = self.workspace.jobs.get(str(target.job_id))
                row.update(title=job.details.title, company=job.details.company)
            except JobError:
                row.update(title=None, company=None)
            if item and item.draft_id:
                try:
                    draft = self.tailoring.detail(item.draft_id)
                    render = draft["render"]
                    row["resume"] = {"version": draft["version"], "render_id": render["id"] if render else None,
                                     "status": "approved" if render and render["approved"] else draft["status"]}
                    row["missing_information"] = draft["missing"]
                except (TemplateError, VaultError):
                    row["issues"] = list(dict.fromkeys([*row["issues"], "resume_failed"]))
                try:
                    letter = self.letters.detail(item.draft_id)
                    row["letter"] = {key: letter[key] for key in ("version", "render_id", "status", "issues")}
                except (TemplateError, VaultError):
                    row["issues"] = list(dict.fromkeys([*row["issues"], "letter_failed"]))
            rows.append(row)
        return rows
