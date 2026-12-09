from __future__ import annotations

from typing import Callable, Literal

from pydantic import Field, NonNegativeInt

from backend.specialist_tools import (
    Agent,
    EvidenceRequest,
    InventoryRequest,
    PreferenceRequest,
    ToolExecution,
    ToolModel,
    ToolName,
    ToolRegistry,
)

SpecialistObjective = Agent | Literal["career_review", "discover_opportunities"]
DeferredAction = Literal[
    "job_search", "job_fit", "resume_generation", "application_submission", "scheduled_discovery",
    "external_communication", "career_recommendations",
]

_DEFERRED: dict[Agent, DeferredAction] = {
    "job_discovery": "job_search",
    "job_evaluation": "job_fit",
    "resume_tailoring": "resume_generation",
    "application": "application_submission",
    "communication": "external_communication",
    "career_intelligence": "career_recommendations",
}
_RESUMES = ("document_inventory", InventoryRequest(category="resume"))
_PREFERENCES = ("preferences", PreferenceRequest())
_ASSIGNMENTS: dict[Agent, tuple[tuple[ToolName, ToolModel], ...]] = {
    "job_discovery": (_PREFERENCES,),
    "job_evaluation": (
        _PREFERENCES,
        ("professional_evidence", EvidenceRequest(categories=["skill", "experience", "education"])),
    ),
    "resume_tailoring": (
        ("professional_evidence", EvidenceRequest(categories=["experience", "project", "skill", "achievement"])),
        _RESUMES,
    ),
    "application": (_PREFERENCES, _RESUMES),
    "communication": (
        ("professional_evidence", EvidenceRequest(categories=["experience", "project"])),
    ),
    "career_intelligence": (
        ("professional_evidence", EvidenceRequest(categories=["skill", "certification", "education", "experience", "project"])),
    ),
}


class SpecialistReport(ToolModel):
    agent: Agent
    tools: list[ToolExecution] = Field(min_length=1, max_length=2)
    deferred: DeferredAction | None
    memory: dict[Literal["working", "episodic", "semantic", "procedural"], NonNegativeInt] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    learned: str | None = Field(default=None, max_length=40, exclude_if=lambda value: value is None)
    outcomes: dict[Literal["submitted", "responded", "interviewed", "offered", "pending"], NonNegativeInt] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    guidance: dict[Literal["sample", "with_skills", "priority_gaps", "adjacent_roles"], NonNegativeInt] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )


class SpecialistSummary(ToolModel):
    agents: NonNegativeInt
    successful_tools: NonNegativeInt
    unsuccessful_tools: NonNegativeInt


def select_specialists(objective: str) -> list[Agent]:
    if objective == "prepare_application":
        return ["application"]
    if objective == "prepare_documents":
        return ["job_evaluation", "resume_tailoring"]
    if objective == "discover_opportunities":
        return ["job_discovery", "job_evaluation"]
    if objective == "career_review":
        return list(_ASSIGNMENTS)
    return [agent for agent in _ASSIGNMENTS if agent == objective]


def _assignments(agent: Agent, include_catalogue: bool, include_matching: bool,
                 include_recruitment: bool) -> tuple[tuple[ToolName, ToolModel], ...]:
    if agent == "job_discovery" and include_catalogue:
        return (*_ASSIGNMENTS[agent], ("job_catalogue", PreferenceRequest()))
    if agent == "job_evaluation" and include_matching:
        return (("job_matching", PreferenceRequest()), _ASSIGNMENTS[agent][1])
    if agent == "communication" and include_recruitment:
        return (*_ASSIGNMENTS[agent], ("recruitment_summary", PreferenceRequest()))
    return _ASSIGNMENTS[agent]


def planned_tools(agents: list[Agent], include_catalogue: bool = False, include_matching: bool = False, *,
                  discovery_refresh: bool | None = None, preparation: bool = False, application: bool = False,
                  include_recruitment: bool = False, career: bool = False) -> list[ToolName]:
    if application:
        return ["prepare_application_record"]
    if preparation:
        return ["evaluate_preparation_job", "prepare_job_documents"]
    if discovery_refresh is not None:
        return ["refresh_job_source", "rank_opportunities"] if discovery_refresh else ["rank_opportunities"]
    tools = list(dict.fromkeys(name for agent in agents for name, _ in _assignments(
        agent, include_catalogue, include_matching, include_recruitment)))
    return [*tools, "coordinate_career_review"] if career else tools


def _deferred(agent: Agent, include_catalogue: bool, include_matching: bool) -> DeferredAction | None:
    if agent == "job_evaluation" and include_matching:
        return None
    return "scheduled_discovery" if agent == "job_discovery" and include_catalogue else _DEFERRED[agent]


async def delegate(
    agent: Agent, tools: ToolRegistry, *,
    include_catalogue: bool,
    before: Callable[[ToolName], None], after: Callable[[ToolExecution], None],
    include_matching: bool = False,
    include_recruitment: bool = False,
) -> SpecialistReport:
    results = []
    for name, args in _assignments(agent, include_catalogue, include_matching, include_recruitment):
        before(name)
        result = await tools.execute(agent, name, args)
        after(result)
        results.append(result)
    return SpecialistReport(agent=agent, tools=results, deferred=_deferred(agent, include_catalogue, include_matching))


def summarize(assigned: list[Agent], reports: list[SpecialistReport], include_catalogue: bool = False,
              include_matching: bool = False, *, include_recruitment: bool = False, career: bool = False) -> SpecialistSummary | None:
    if [report.agent for report in reports] != assigned:
        return None
    successes = 0
    failures = 0
    for report in reports:
        names = [name for name, _ in _assignments(report.agent, include_catalogue, include_matching, include_recruitment)]
        deferred = None if career and report.agent == "career_intelligence" else _deferred(report.agent, include_catalogue, include_matching)
        if [call.tool for call in report.tools] != names or report.deferred != deferred:
            return None
        for call in report.tools:
            if call.status == "succeeded":
                if call.result is None or call.result.kind != call.tool:
                    return None
                successes += 1
            elif call.result is not None:
                return None
            else:
                failures += 1
    return SpecialistSummary(agents=len(reports), successful_tools=successes, unsuccessful_tools=failures)
