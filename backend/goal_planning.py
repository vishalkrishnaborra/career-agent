"""Bounded, local task choices for goals entered by the owner."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from backend.job_models import JobModel, OpportunitySearch
from backend.specialist_tools import Agent, ToolExecution, ToolName

GoalTask = Literal["catalogue", "evidence", "documents", "recruitment", "ranking", "semantic"]
GOAL_TOOLS: dict[GoalTask, tuple[Agent, ToolName]] = {
    "catalogue": ("job_discovery", "job_catalogue"),
    "evidence": ("career_intelligence", "professional_evidence"),
    "documents": ("resume_tailoring", "document_inventory"),
    "recruitment": ("communication", "recruitment_summary"),
    "ranking": ("job_evaluation", "rank_opportunities"),
    "semantic": ("job_evaluation", "review_job_evidence"),
}


class GoalScope(JobModel):
    tasks: list[GoalTask] = Field(min_length=1, max_length=6)
    search: OpportunitySearch = Field(default_factory=OpportunitySearch)
    limit: int = Field(default=10, strict=True, ge=1, le=20, exclude_if=lambda value: value == 10)
    job_id: UUID | None = None
    career_id: UUID | None = None
    local_ai: StrictBool = False

    @model_validator(mode="after")
    def valid_selection(self):
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError("Choose distinct goal tasks.")
        if ("semantic" in self.tasks) != self.local_ai or self.local_ai and (
            not self.job_id or "ranking" not in self.tasks or "evidence" not in self.tasks
        ):
            raise ValueError("Local AI review needs a selected job, ranking, and evidence review.")
        return self


class GoalStep(JobModel):
    task: GoalTask
    after: list[GoalTask] = Field(default_factory=list, max_length=2)
    available: StrictBool = True


class GoalProgress(JobModel):
    task: GoalTask
    status: Literal["running", "completed", "failed", "skipped"]
    reason: Literal["unavailable", "read_failed", "using_saved_catalogue", "no_evidence", "review_inputs_changed",
                    "model_unavailable", "model_result_invalid"] | None = None
    result: ToolExecution | None = None


def steps_for(scope: GoalScope, available: set[GoalTask]) -> list[GoalStep]:
    return [
        GoalStep(task=task, available=task in available, after=(
            ["ranking", "evidence"] if task == "semantic" else
            ["catalogue"] if task == "ranking" and "catalogue" in scope.tasks else []
        ))
        for task in scope.tasks
    ]


def goal_tools(steps: list[GoalStep]) -> list[ToolName]:
    return [GOAL_TOOLS[step.task][1] for step in steps if step.available]
