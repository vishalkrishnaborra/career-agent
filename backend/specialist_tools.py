from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, ValidationError, model_validator

from backend.documents import DocumentCategory, DocumentStore, ExtractionStatus
from backend.knowledge import KnowledgeBase, KnowledgeCategory
from backend.jobs import JobStore
from backend.job_matching import JobMatching
from backend.profile import ProfileStore

Agent = Literal[
    "job_discovery", "job_evaluation", "resume_tailoring",
    "application", "communication", "career_intelligence",
]
ToolName = Literal[
    "coordinate_career_review",
    "preferences", "professional_evidence", "document_inventory", "job_catalogue", "job_matching",
    "refresh_job_source", "rank_opportunities", "evaluate_preparation_job", "prepare_job_documents", "prepare_application_record",
    "recruitment_summary", "review_job_evidence",
]
ToolStatus = Literal["succeeded", "denied", "invalid_input", "invalid_output", "failed", "timed_out"]


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PreferenceRequest(ToolModel):
    pass


class EvidenceRequest(ToolModel):
    categories: list[KnowledgeCategory] = Field(min_length=1, max_length=6)


class InventoryRequest(ToolModel):
    category: DocumentCategory


class PreferenceSummary(ToolModel):
    kind: Literal["preferences"] = "preferences"
    profile_exists: bool
    target_roles: NonNegativeInt
    preferred_countries: NonNegativeInt
    preferred_locations: NonNegativeInt
    work_modes: list[Literal["remote", "hybrid", "on_site"]]


class EvidenceCount(ToolModel):
    category: KnowledgeCategory
    entries: NonNegativeInt
    confirmed: NonNegativeInt
    confirmed_with_evidence: NonNegativeInt

    @model_validator(mode="after")
    def validate_counts(self) -> EvidenceCount:
        if not self.confirmed_with_evidence <= self.confirmed <= self.entries:
            raise ValueError("Evidence totals are inconsistent.")
        return self


class EvidenceSummary(ToolModel):
    kind: Literal["professional_evidence"] = "professional_evidence"
    categories: list[EvidenceCount] = Field(max_length=6)


class DocumentInventory(ToolModel):
    kind: Literal["document_inventory"] = "document_inventory"
    category: DocumentCategory
    by_status: dict[ExtractionStatus, NonNegativeInt]


class JobCatalogue(ToolModel):
    kind: Literal["job_catalogue"] = "job_catalogue"
    open: NonNegativeInt
    expired: NonNegativeInt
    unknown: NonNegativeInt
    enabled_sources: NonNegativeInt


class JobMatchingSummary(ToolModel):
    kind: Literal["job_matching"] = "job_matching"
    eligible: NonNegativeInt
    uncertain: NonNegativeInt
    ineligible: NonNegativeInt
    best_score: float | None = Field(ge=0, le=100)


class RecruitmentSummary(ToolModel):
    kind: Literal["recruitment_summary"] = "recruitment_summary"
    pending: NonNegativeInt
    matched: NonNegativeInt
    outreach_drafts: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)
    follow_ups_due: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)
    calendar_records: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)
    unread_notifications: NonNegativeInt | None = Field(default=None, exclude_if=lambda value: value is None)


class ToolExecution(ToolModel):
    tool: ToolName
    status: ToolStatus
    result: PreferenceSummary | EvidenceSummary | DocumentInventory | JobCatalogue | JobMatchingSummary | RecruitmentSummary | None = Field(
        default=None, discriminator="kind",
    )


@dataclass(frozen=True)
class _Tool:
    allowed: frozenset[Agent]
    input_model: type[ToolModel]
    output_model: type[ToolModel]
    run: Callable[[ToolModel], dict]


class ToolRegistry:
    """Dispatch only explicitly registered local reads and retain only typed results."""

    def __init__(
        self, profiles: ProfileStore, knowledge: KnowledgeBase, documents: DocumentStore,
        jobs: JobStore | None = None, *, matching: JobMatching | None = None,
    ) -> None:
        catalogue = jobs if jobs is not None else JobStore(profiles.data_dir)
        def preferences(_: ToolModel) -> dict:
            profile = profiles.get_profile()
            if profile is None:
                return {
                    "profile_exists": False, "target_roles": 0, "preferred_countries": 0,
                    "preferred_locations": 0, "work_modes": [],
                }
            prefs = profile.preferences
            return {
                "profile_exists": True,
                "target_roles": len({role.strip().casefold() for role in prefs.target_roles if role.strip()}),
                "preferred_countries": len(prefs.preferred_country_weights),
                "preferred_locations": len({location.strip().casefold() for location in prefs.preferred_locations if location.strip()}),
                "work_modes": list(dict.fromkeys(prefs.work_modes)),
            }

        def evidence(request: EvidenceRequest) -> dict:
            counts = {
                category: {"category": category, "entries": 0, "confirmed": 0, "confirmed_with_evidence": 0}
                for category in request.categories
            }
            for entry in knowledge.retrieve():
                count = counts.get(entry.category)
                if count is None:
                    continue
                count["entries"] += 1
                if entry.confirmation_status == "user_confirmed":
                    count["confirmed"] += 1
                    count["confirmed_with_evidence"] += int(entry.evidence_status == "evidence_backed")
            return {"categories": list(counts.values())}

        def inventory(request: InventoryRequest) -> dict:
            return {
                "category": request.category,
                "by_status": documents.extraction_counts(request.category),
            }

        self._tools: dict[ToolName, _Tool] = {
            "preferences": _Tool(
                frozenset({"job_discovery", "job_evaluation", "application"}),
                PreferenceRequest, PreferenceSummary, preferences,
            ),
            "professional_evidence": _Tool(
                frozenset({"job_evaluation", "resume_tailoring", "communication", "career_intelligence"}),
                EvidenceRequest, EvidenceSummary, evidence,
            ),
            "document_inventory": _Tool(
                frozenset({"resume_tailoring", "application"}),
                InventoryRequest, DocumentInventory, inventory,
            ),
            "job_catalogue": _Tool(
                frozenset({"job_discovery"}), PreferenceRequest, JobCatalogue, lambda _: catalogue.catalogue(),
            ),
        }
        if matching:
            self._tools["job_matching"] = _Tool(
                frozenset({"job_evaluation"}), PreferenceRequest, JobMatchingSummary, lambda _: matching.summary(),
            )
        self.has_matching = matching is not None
        self.has_recruitment = lambda: False
        self._slots = asyncio.Semaphore(2)

    def register_recruitment(self, available: Callable[[], bool], summary: Callable[[], dict]) -> None:
        self.has_recruitment = available
        self._tools["recruitment_summary"] = _Tool(
            frozenset({"communication"}), PreferenceRequest, RecruitmentSummary, lambda _: summary(),
        )

    @staticmethod
    def _invoke(name: ToolName, tool: _Tool, request: ToolModel) -> ToolExecution:
        try:
            raw = tool.run(request)
        except Exception:
            return ToolExecution(tool=name, status="failed")
        try:
            result = tool.output_model.model_validate(raw)
            return ToolExecution(tool=name, status="succeeded", result=result)
        except ValidationError:
            return ToolExecution(tool=name, status="invalid_output")

    async def execute(self, agent: Agent, name: ToolName, arguments: ToolModel) -> ToolExecution:
        tool = self._tools.get(name)
        if tool is None or agent not in tool.allowed:
            return ToolExecution(tool=name, status="denied")
        try:
            request = tool.input_model.model_validate(arguments.model_dump())
        except ValidationError:
            return ToolExecution(tool=name, status="invalid_input")

        try:
            async with asyncio.timeout(0.75):
                await self._slots.acquire()
                pending = asyncio.create_task(asyncio.to_thread(self._invoke, name, tool, request))
                # A timed-out read may still finish on its thread. Keep its slot until then.
                pending.add_done_callback(lambda _: self._slots.release())
                return await asyncio.shield(pending)
        except TimeoutError:
            return ToolExecution(tool=name, status="timed_out")
