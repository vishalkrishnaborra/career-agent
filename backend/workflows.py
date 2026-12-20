from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Literal, TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, Field

from backend.ai import ModelGateway, ProviderError
from backend.execution import ActionPreview, ApprovalDecision, AuditEvent, Destination
from backend.job_matching import JobMatching, SemanticPairs
from backend.job_models import JobError, OpportunityRunResult, SourceOutcome
from backend.jobs import JobDiscovery
from backend.job_workspace import JobWorkspace
from backend.resume_tailoring import TailoringStore
from backend.resume_preparation import Preparation, PreparationProgress
from backend.applications import ApplicationBatchResult, ApplicationBatchTarget, Applications
from backend.vault import VaultError
from backend.application_analytics import AnalyticsQuery
from backend.career_guidance import GuidanceQuery
from backend.resume_templates import TemplateError
from backend.routing import LOCAL_MODEL_ROUTE_TIMEOUT, ModelRouter, RoutePermit, RoutingPaused
from backend.specialist_tools import EvidenceRequest, InventoryRequest, PreferenceRequest, ToolRegistry
from backend.goal_planning import GOAL_TOOLS, GoalProgress, GoalTask, goal_tools, steps_for
from backend.specialists import delegate, planned_tools, select_specialists, summarize
from backend.memory import Scope as MemoryScope
from backend.workflow_store import (
    ErrorCode,
    Objective,
    Stage,
    Status,
    WorkflowError,
    WorkflowPlan,
    WorkflowStart,
    WorkflowState,
    WorkflowStore,
    now,
)

_EXECUTION_SECONDS = 10
_LOCAL_MODEL_SECONDS = LOCAL_MODEL_ROUTE_TIMEOUT + 5
_ATTEMPT_SECONDS = 2
_DISCOVERY_SECONDS = 115
_PREPARATION_SECONDS = 340


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int = Field(strict=True, ge=-32_000, le=32_000)


class _GraphState(TypedDict):
    workflow: dict


@dataclass(frozen=True)
class _Run:
    owner: str


class _OwnershipLost(Exception):
    pass


class WorkflowEngine:
    """Run the supervisor on local inputs or an explicitly injected model gateway."""

    def __init__(
        self, data_dir: Path, *, model_gateway: ModelGateway | ModelRouter | None = None,
        tools: ToolRegistry | None = None, approved_router: ModelRouter | None = None, matching: JobMatching | None = None,
        discovery: JobDiscovery | None = None, workspace: JobWorkspace | None = None,
        tailoring: TailoringStore | None = None,
    ) -> None:
        self.store = WorkflowStore(data_dir)
        self._model_gateway = model_gateway
        self._approved_router = approved_router
        self._tools = tools
        self._matching = matching
        self._discovery = discovery
        self._workspace = workspace
        self._tailoring = tailoring
        self.preparation = Preparation(tailoring) if tailoring is not None else None
        self.applications = Applications(tailoring, self.preparation.letters) if self.preparation is not None else None
        self.memory = None
        self.learning = None
        self.analytics = None
        self.guidance = None
        self.career_reviews = None
        self._tasks: dict[str, asyncio.Task[None]] = {}

        graph = StateGraph(_GraphState, context_schema=_Run)
        graph.add_node("planning", self._plan)
        graph.add_node("execution", self._execute)
        graph.add_node("validation", self._validate)
        graph.add_node("completion", self._complete)
        graph.add_conditional_edges(START, self._next)
        for node in ("planning", "execution", "validation", "completion"):
            graph.add_conditional_edges(node, self._next)
        self._graph = graph.compile()

    @staticmethod
    def _next(data: _GraphState) -> Stage | Literal["__end__"]:
        state = WorkflowState.model_validate(data["workflow"])
        return state.stage if state.status == "running" else END

    def _checkpoint(self, state: WorkflowState, owner: str, **changes) -> _GraphState:
        if not self.store.checkpoint(state, owner, **changes):
            raise _OwnershipLost
        return {"workflow": state.model_dump(mode="json")}

    @staticmethod
    def _advance(state: WorkflowState, stage: Stage) -> None:
        state.completed_stages.append(state.stage)
        state.stage = stage

    @staticmethod
    def _finish(state: WorkflowState, status: Status) -> None:
        state.status = status
        state.finished_at = now()

    @staticmethod
    def _calculate(operation: Objective, values: list[int]) -> int:
        return sum(values) if operation == "sum" else max(values)

    def _provider_configuration(self, provider: Destination) -> tuple[str, str]:
        configured = self._approved_router.credentials.configured_model(provider) if self._approved_router else None
        if configured is None:
            raise WorkflowError(409, "Save the provider model and credentials first.")
        return configured

    def _review(self, state: WorkflowState, owner: str) -> _GraphState | None:
        policy, _ = self.store.policy()
        if not self.store.needs_review(policy, state) or self.store.approval(state.id):
            return None
        model, configuration = self._provider_configuration(state.model_provider) if state.model_provider else (None, None)
        kind = ("local_preparation" if state.preparation or state.application or state.application_batch else "model_generation" if state.model_provider else
                "local_compute" if state.context else "workspace_read")
        agents = state.plan.delegates if state.plan else []
        return self._checkpoint(state, owner, preview=ActionPreview(
            kind=kind, objective=state.objective, agents=agents,
            tools=goal_tools(state.plan.goal_steps) if state.goal else planned_tools(
                                agents, bool(state.plan and state.plan.job_catalogue), bool(state.plan and state.plan.job_matching),
                                discovery_refresh=bool(state.discovery.source_ids) if state.discovery is not None else None,
                                preparation=state.preparation is not None, application=state.application is not None or bool(state.application_batch),
                                include_recruitment=bool(state.plan and state.plan.recruitment_summary), career=bool(state.career_focus)),
            values=state.context, provider=state.model_provider, model=model,
            job_id=state.job_id, input_digest=state.input_digest,
            discovery=state.discovery,
            resume=state.resume,
            preparation=state.preparation_targets if state.preparation else None,
            application=state.application,
            application_batch=state.application_targets if state.application_batch else None,
            career_focus=state.career_focus,
            career_id=str(state.memory_career_id) if state.career_focus else None,
            career_thread_id=str(state.memory_thread_id) if state.career_focus and state.memory_thread_id else None,
            goal=state.goal, goal_steps=state.plan.goal_steps if state.goal else None,
        ), configuration=configuration)

    async def _plan(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        if self.learning and state.use_learned_pause:
            try:
                pause = await asyncio.to_thread(self.learning.effective, "workflow_pause", state.memory_career_id, "specialist_review")
                state.pause_after_plan = pause == "pause"
            except Exception:
                logging.getLogger(__name__).warning("Approved workflow preference is unavailable.")
        delegates = select_specialists(state.objective)
        if state.discovery is not None:
            if self._workspace is None:
                raise WorkflowError(409, "Opportunity discovery is unavailable.")
            self._workspace.check_sources(state.discovery.source_ids)
        if state.objective == "job_semantics":
            if not self._matching or not state.job_id:
                raise WorkflowError(409, "Select a job for semantic review.")
            state.input_digest = self._matching.semantic_input(state.job_id).digest()
        if state.resume is not None:
            if not self._tailoring:
                raise WorkflowError(409, "Resume rewriting is unavailable.")
            state.input_digest = self._tailoring.rewrite_input(state.resume).digest()
        if state.preparation is not None:
            if not self.preparation:
                raise WorkflowError(409, "Document preparation is unavailable.")
            state.preparation_targets = self.preparation.plan(state.preparation)
        if state.application is not None:
            if not self.applications:
                raise WorkflowError(409, "Application preparation is unavailable.")
            state.input_digest = self.applications.plan(state.application)
        if state.application_batch:
            for scope in state.application_batch:
                try:
                    digest = await asyncio.to_thread(self.applications.plan, scope)
                except (TemplateError, JobError, VaultError):
                    digest = None
                state.application_targets.append(ApplicationBatchTarget(scope=scope, digest=digest))
        goal_steps = []
        if state.goal:
            available: set[GoalTask] = set()
            if self._tools:
                available.update(("catalogue", "evidence", "documents"))
                if self._tools.has_recruitment():
                    available.add("recruitment")
            if self._workspace:
                available.add("ranking")
            policy, _ = self.store.policy()
            if (state.goal.local_ai and {"ranking", "evidence"} <= available and self._matching and self._approved_router
                    and policy.allow_model_generation and self._approved_router.credentials.configured_model("ollama")):
                try:
                    state.input_digest = self._matching.semantic_input(str(state.goal.job_id)).digest()
                except (JobError, VaultError):
                    pass
                else:
                    state.job_id = str(state.goal.job_id)
                    state.model_provider = "ollama"
                    available.add("semantic")
            goal_steps = steps_for(state.goal, available)
            delegates = list(dict.fromkeys(GOAL_TOOLS[step.task][0] for step in goal_steps if step.available))
        state.plan = WorkflowPlan(
            operation=state.objective, item_count=len(state.goal.tasks if state.goal else
                                                      state.application_batch or state.preparation_targets or state.context),
            delegates=delegates, job_catalogue="job_discovery" in delegates,
            job_matching=True if self._tools and self._tools.has_matching and "job_evaluation" in delegates else None,
            recruitment_summary=True if self._tools and "communication" in delegates and self._tools.has_recruitment() else None,
            goal_steps=goal_steps,
        )
        self._advance(state, "execution")
        if review := self._review(state, runtime.context.owner):
            return review
        if state.pause_after_plan:
            state.status = "interrupted"
        return self._checkpoint(state, runtime.context.owner)

    async def _execute(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        owner = runtime.context.owner
        plan = state.plan
        if (
            plan is None or plan.item_count != len(state.goal.tasks if state.goal else
                                                   state.application_batch or state.preparation_targets or state.context)
            or plan.operation != state.objective
            or (not state.goal and plan.delegates != select_specialists(state.objective))
        ):
            state.add_issue("invalid_result")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)
        if review := self._review(state, owner):
            return review
        self.store.authorize(state.id, owner)
        policy, _ = self.store.policy()
        if state.application_batch:
            return await self._execute_application_batch(state, owner)
        if state.application is not None:
            if not state.attempts:
                state.attempts = 1
                self._checkpoint(state, owner)
            if not self.applications:
                raise WorkflowError(409, "Application preparation is unavailable.")
            event = AuditEvent(event="tool_started", workflow_id=state.id, agent="application", tool="prepare_application_record")
            self.store.authorize(state.id, owner, event=event, preparation_key="prepare_application_record")
            await asyncio.to_thread(self.applications.prepare, state.application, state.input_digest,
                                    lambda: self.store.authorize(state.id, owner))
            self.store.authorize(state.id, owner)
            self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent="application",
                                               tool="prepare_application_record", tool_status="succeeded"))
            state.application_prepared = True
            self._advance(state, "validation")
            return self._checkpoint(state, owner)
        if state.preparation is not None:
            if not state.attempts:
                state.attempts = 1
                self._checkpoint(state, owner)
            return await self._execute_preparation(state, owner)
        if state.attempts >= policy.max_attempts:
            state.add_issue("attempt_limit")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)

        state.attempts += 1
        self._checkpoint(state, owner)
        if state.goal:
            return await self._execute_goal(state, owner)
        if state.discovery is not None:
            return await self._execute_discovery(state, owner)
        if plan.delegates:
            return await self._execute_specialists(state, owner)
        if state.model_provider is not None:
            return await self._execute_approved(state, owner)
        try:
            async with asyncio.timeout(None if isinstance(self._model_gateway, ModelRouter) else _ATTEMPT_SECONDS):
                if self._model_gateway is None:
                    state.result = self._calculate(plan.operation, state.context)
                else:
                    result = await self._model_gateway.generate(
                        f"Compute the {plan.operation} of {state.context}. Return the numeric value.",
                        _Result,
                    )
                    state.result = result.value
        except RoutingPaused as error:
            state.status = "interrupted"
            state.add_issue("routing_paused")
            if error.retry_at is not None:
                state.retry_after = datetime.fromtimestamp(error.retry_at, UTC)
        except TimeoutError:
            self._retry_or_finish(state, "attempt_timeout", policy.max_attempts)
        except ProviderError as error:
            match error.code:
                case "timeout":
                    self._retry_or_finish(state, "attempt_timeout", policy.max_attempts)
                case "unavailable":
                    self._retry_or_finish(state, "provider_unavailable", policy.max_attempts)
                case "rate_limited":
                    self._retry_or_finish(state, "rate_limited", policy.max_attempts)
                case _:
                    state.add_issue("provider_error")
                    self._finish(state, "failed")
        else:
            self._advance(state, "validation")
        checkpoint = self._checkpoint(state, owner)
        if state.status == "running" and state.stage == "execution":
            await asyncio.sleep(0.1 * 2 ** (state.attempts - 1))
        return checkpoint

    async def _execute_approved(self, state: WorkflowState, owner: str) -> _GraphState:
        provider = state.model_provider
        if not provider or not self._approved_router:
            raise WorkflowError(409, "A configured model destination is required.")

        semantic = state.objective == "job_semantics" or state.goal is not None
        rewrite = state.objective == "resume_rewrite"
        dispatched = False

        def reviewed_input():
            if provider != "ollama":
                raise WorkflowError(409, "Review requires a local model.")
            if rewrite and self._tailoring and state.resume:
                inputs = self._tailoring.rewrite_input(state.resume)
            elif semantic and self._matching and state.job_id:
                inputs = self._matching.semantic_input(state.job_id)
            else:
                raise WorkflowError(409, "The review scope is unavailable.")
            if inputs.digest() != state.input_digest:
                raise WorkflowError(409, "The review inputs have changed.")
            return inputs

        def guard(version: str, dispatch: bool) -> None:
            nonlocal dispatched
            if (semantic or rewrite) and dispatch:
                reviewed_input()
            if self._provider_configuration(provider)[1] != version:
                raise WorkflowError(409, "The approved provider configuration changed.")
            self.store.authorize(
                state.id, owner, provider=provider, configuration=version, dispatch=dispatch,
                event=AuditEvent(event="provider_dispatched", workflow_id=state.id, provider=provider) if dispatch else None,
            )
            dispatched |= dispatch

        def observe(event, ok, reply) -> None:
            self.store.append_event(AuditEvent(
                event="provider_checked" if event == "check" else "provider_result",
                workflow_id=state.id, provider=provider, provider_ok=ok,
                tokens_in=reply.input_tokens if reply else None,
                tokens_out=reply.output_tokens if reply else None,
                reported_cost_usd=reply.reported_cost_usd if reply else None,
            ))

        try:
            if semantic or rewrite:
                inputs = reviewed_input()
                prompt = inputs.prompt()
                output = inputs.response_model() if rewrite else SemanticPairs
            else:
                prompt = f"Compute the {state.objective} of {state.context}. Return the numeric value."
                output = _Result
            result = await self._approved_router.generate(
                prompt, output, task="evaluation" if semantic or rewrite else "planning",
                privacy="public" if provider in ("openrouter", "gemini") else "local",
                allowed_cloud=frozenset({provider}) if provider in ("openrouter", "gemini") else frozenset(),
                permit=RoutePermit(provider, guard, observe),
            )
        except RoutingPaused as error:
            if state.goal and not dispatched:
                self._goal_update(state, GoalProgress(task="semantic", status="skipped", reason="model_unavailable"))
                self._advance(state, "validation")
                return self._checkpoint(state, owner)
            state.status = "interrupted"
            state.add_issue("routing_paused")
            if error.retry_at is not None:
                state.retry_after = datetime.fromtimestamp(error.retry_at, UTC)
            return self._checkpoint(state, owner, abandon_dispatch=True)
        except ProviderError as error:
            invalid_response = error.code == "invalid_response"
            if state.goal and invalid_response and dispatched:
                self._goal_update(state, GoalProgress(task="semantic", status="failed", reason="model_result_invalid"))
                self._advance(state, "validation")
                return self._checkpoint(state, owner, model_finished=True)
            state.add_issue("invalid_result" if invalid_response else "provider_error")
            self._finish(state, "failed")
            return self._checkpoint(state, owner, model_finished=invalid_response, abandon_dispatch=not invalid_response)
        if semantic or rewrite:
            selected = inputs.selection(result) if rewrite else result
            if not isinstance(result, output) or not inputs.accepts(selected):
                if state.goal:
                    self._goal_update(state, GoalProgress(task="semantic", status="failed", reason="model_result_invalid"))
                    self._advance(state, "validation")
                    return self._checkpoint(state, owner, model_finished=True)
                state.add_issue("invalid_result")
                self._finish(state, "failed")
                return self._checkpoint(state, owner, model_finished=True)
            if rewrite:
                state.rewrite_result = selected
            else:
                state.semantic_result = result
                if state.goal:
                    self._goal_update(state, GoalProgress(task="semantic", status="completed"))
        else:
            state.result = result.value
        self._advance(state, "validation")
        return self._checkpoint(state, owner, model_finished=True)

    @staticmethod
    def _goal_update(state: WorkflowState, progress: GoalProgress) -> None:
        by_task = {item.task: item for item in state.goal_progress}
        by_task[progress.task] = progress
        state.goal_progress = [by_task[task] for task in state.goal.tasks if task in by_task]

    async def _execute_goal(self, state: WorkflowState, owner: str) -> _GraphState:
        scope, steps = state.goal, state.plan.goal_steps
        if steps != steps_for(scope, {step.task for step in steps if step.available}):
            raise WorkflowError(409, "The goal plan changed.")
        requests = {
            "catalogue": PreferenceRequest(), "recruitment": PreferenceRequest(),
            "documents": InventoryRequest(category="resume"),
            "evidence": EvidenceRequest(categories=["skill", "experience", "education", "project"]),
        }

        async def perform(step):
            agent, tool = GOAL_TOOLS[step.task]
            self.store.authorize(state.id, owner, event=AuditEvent(
                event="tool_started", workflow_id=state.id, agent=agent, tool=tool,
            ))
            self._goal_update(state, GoalProgress(task=step.task, status="running"))
            self._checkpoint(state, owner)
            result = None
            ok, reason = True, None
            if step.task == "ranking":
                cancel = Event()
                try:
                    page = await asyncio.to_thread(self._workspace.search, scope.search, scope.limit, 0, private=False,
                                                   cancelled=cancel, career_id=scope.career_id, job_id=scope.job_id)
                except (JobError, VaultError):
                    ok = False
                else:
                    self.store.authorize(state.id, owner)
                    state.opportunities = OpportunityRunResult(total=page.total, job_ids=[item.id for item in page.items],
                        matches=[item.model_dump(include={"id", "title", "company", "score", "eligibility"}) for item in page.items])
                    if any(item.task == "catalogue" and item.status != "completed" for item in state.goal_progress):
                        reason = "using_saved_catalogue"
                finally:
                    cancel.set()
            else:
                result = await self._tools.execute(agent, tool, requests[step.task])
                ok = result.status == "succeeded"
            self.store.authorize(state.id, owner)
            self._goal_update(state, GoalProgress(task=step.task, status="completed" if ok else "failed",
                                                   reason=reason if ok else "read_failed", result=result))
            self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent=agent, tool=tool,
                                               tool_status="succeeded" if ok else "failed"))
            self._checkpoint(state, owner)

        for step in steps:
            if not step.available:
                self._goal_update(state, GoalProgress(task=step.task, status="skipped", reason="unavailable"))
        self._checkpoint(state, owner)
        for _ in range(len(steps)):
            finished = {item.task: item.status for item in state.goal_progress if item.status != "running"}
            pending = [step for step in steps if step.task not in finished]
            if not pending:
                break
            ready = [step for step in pending if all(parent in finished for parent in step.after)]
            if not ready:
                raise WorkflowError(409, "The goal has an unresolved dependency.")
            reads = [step for step in ready if step.task != "semantic"][:2]
            if reads:
                tasks = [asyncio.create_task(perform(step)) for step in reads]
                try:
                    await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                continue
            if any(finished[parent] != "completed" for parent in ready[0].after):
                self._goal_update(state, GoalProgress(task="semantic", status="skipped", reason="no_evidence"))
                break
            try:
                current = self._matching.semantic_input(state.job_id).digest()
            except (JobError, VaultError):
                current = None
            if current != state.input_digest:
                self._goal_update(state, GoalProgress(task="semantic", status="skipped", reason="review_inputs_changed"))
                break
            agent, tool = GOAL_TOOLS["semantic"]
            self.store.authorize(state.id, owner, event=AuditEvent(event="tool_started", workflow_id=state.id,
                                                                  agent=agent, tool=tool))
            self._goal_update(state, GoalProgress(task="semantic", status="running"))
            self._checkpoint(state, owner)
            return await self._execute_approved(state, owner)
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    async def _execute_specialists(self, state: WorkflowState, owner: str) -> _GraphState:
        assigned = select_specialists(state.objective)
        finished = [report.agent for report in state.specialist_reports]
        if self._tools is None or finished != assigned[:len(finished)]:
            state.add_issue("execution_error")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)
        for agent in assigned[len(finished):]:
            def before(tool) -> None:
                self.store.authorize(state.id, owner, event=AuditEvent(
                    event="tool_started", workflow_id=state.id, agent=agent, tool=tool,
                ))

            def after(result) -> None:
                self.store.append_event(AuditEvent(
                    event="tool_finished", workflow_id=state.id, agent=agent, tool=result.tool,
                    tool_status=result.status,
                ))

            report = await delegate(
                agent, self._tools, include_catalogue=bool(state.plan and state.plan.job_catalogue),
                include_matching=bool(state.plan and state.plan.job_matching),
                include_recruitment=bool(state.plan and state.plan.recruitment_summary),
                before=before, after=after,
            )
            if state.career_focus and agent == "career_intelligence":
                report.deferred = None
            if self.memory and not state.model_provider:
                try:
                    self.store.authorize(state.id, owner)
                    counts = await asyncio.to_thread(self.memory.summary, MemoryScope(
                        agent=agent, task=state.objective, career_id=state.memory_career_id, thread_id=state.memory_thread_id,
                    ))
                    if counts:
                        report.memory = counts
                except Exception:
                    logging.getLogger(__name__).warning("Local memory context is unavailable.")
            if self.learning and not state.model_provider:
                context = {"job_discovery": ("work_mode", "ranking"), "job_evaluation": ("work_mode", "ranking"),
                           "resume_tailoring": ("resume_summary", "resume_tailoring"), "application": ("answer_review", "application"),
                           "communication": ("message_style", "communication"), "career_intelligence": ("workflow_pause", "specialist_review")}[agent]
                try:
                    self.store.authorize(state.id, owner)
                    report.learned = await asyncio.to_thread(self.learning.effective, context[0], state.memory_career_id, context[1])
                except Exception:
                    logging.getLogger(__name__).warning("Approved learning context is unavailable.")
            if agent == "career_intelligence" and self.analytics and not state.model_provider and not state.career_focus:
                try:
                    self.store.authorize(state.id, owner)
                    now = datetime.now(UTC)
                    query = AnalyticsQuery(start=now.date() - timedelta(days=89), end=now.date(),
                                           career_id=state.memory_career_id)
                    result = await asyncio.to_thread(self.analytics.report, query, now=now, include_inventory=False)
                    report.outcomes = {key: result["metrics"][key]
                                       for key in ("submitted", "responded", "interviewed", "offered", "pending")}
                except Exception:
                    logging.getLogger(__name__).warning("Local outcome analytics are unavailable.")
            if agent == "career_intelligence" and self.guidance and state.memory_career_id and not state.model_provider and not state.career_focus:
                try:
                    self.store.authorize(state.id, owner)
                    result = await asyncio.to_thread(
                        self.guidance.report, GuidanceQuery(career_id=state.memory_career_id), detailed=False)
                    report.guidance = {key: result[key] for key in ("sample", "with_skills", "priority_gaps", "adjacent_roles")}
                except Exception:
                    logging.getLogger(__name__).warning("Local career guidance is unavailable.")
            state.specialist_reports.append(report)
            self._checkpoint(state, owner)
        if state.career_focus:
            if self.career_reviews is None:
                raise WorkflowError(409, "Coordinated career assessment is unavailable.")
            event = AuditEvent(event="tool_started", workflow_id=state.id, agent="career_intelligence", tool="coordinate_career_review")
            self.store.authorize(state.id, owner, event=event, preparation_key="coordinate_career_review")
            try:
                assessment = await asyncio.to_thread(
                    self.career_reviews.assess, state.memory_career_id, state.career_focus, state.id, thread=state.memory_thread_id,
                    permit=lambda: self.store.authorize(state.id, owner))
            except TemplateError as error:
                if error.status != 503:
                    raise
                self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent="career_intelligence",
                                                   tool="coordinate_career_review", tool_status="failed"))
                state.add_issue("execution_error")
                state.status = "interrupted"
                return self._checkpoint(state, owner)
            self.store.authorize(state.id, owner)
            state.career_assessment_id = UUID(assessment)
            self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent="career_intelligence",
                                               tool="coordinate_career_review", tool_status="succeeded"))
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    async def _execute_discovery(self, state: WorkflowState, owner: str) -> _GraphState:
        scope = state.discovery
        if scope is None or self._workspace is None or self._discovery is None:
            raise WorkflowError(409, "Opportunity discovery is unavailable.")
        completed = {outcome.source_id for outcome in state.source_outcomes}
        if state.active_source is not None:
            completed.add(state.active_source)
            state.source_outcomes.append(SourceOutcome(
                source_id=state.active_source, status="interrupted", message="The prior refresh did not report a result.",
            ))
            state.active_source = None
            self._checkpoint(state, owner)
        for source_id in scope.source_ids:
            if source_id in completed:
                continue
            self.store.authorize(state.id, owner, event=AuditEvent(
                event="tool_started", workflow_id=state.id, agent="job_discovery", tool="refresh_job_source",
            ))
            state.active_source = source_id
            self._checkpoint(state, owner)
            try:
                result = await self._discovery.refresh(str(source_id), guard=lambda: self.store.authorize(state.id, owner))
                outcome = SourceOutcome(
                    source_id=source_id, status=result.source.status, message=result.source.message,
                    received=result.received, added=result.added, updated=result.updated,
                )
            except JobError as error:
                outcome = SourceOutcome(source_id=source_id, status="skipped", message=str(error))
            state.active_source = None
            state.source_outcomes.append(outcome)
            self._checkpoint(state, owner)
            self.store.append_event(AuditEvent(
                event="tool_finished", workflow_id=state.id, agent="job_discovery", tool="refresh_job_source",
                tool_status="succeeded" if outcome.status in ("complete", "unchanged", "partial") else "failed",
            ))
        self.store.authorize(state.id, owner, event=AuditEvent(
            event="tool_started", workflow_id=state.id, agent="job_evaluation", tool="rank_opportunities",
        ))
        cancel_ranking = Event()
        try:
            page = await asyncio.to_thread(self._workspace.search, scope.search, scope.limit, 0, private=False,
                                           cancelled=cancel_ranking, job_id=scope.job_id, career_id=scope.career_id)
        finally:
            cancel_ranking.set()
        self.store.authorize(state.id, owner)
        self.store.append_event(AuditEvent(
            event="tool_finished", workflow_id=state.id, agent="job_evaluation", tool="rank_opportunities", tool_status="succeeded",
        ))
        state.opportunities = OpportunityRunResult(total=page.total, job_ids=[item.id for item in page.items],
                                                   matches=[item.model_dump(include={"id", "title", "company", "score", "eligibility"})
                                                            for item in page.items])
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    async def _execute_application_batch(self, state, owner):
        if not self.applications or [item.scope for item in state.application_targets] != state.application_batch:
            raise WorkflowError(409, "Application preparation scope changed.")
        if not state.attempts:
            state.attempts = 1
            self._checkpoint(state, owner)
        finished = {item.application_id for item in state.application_results}
        for target in state.application_targets:
            identifier = target.scope.application_id
            if identifier in finished:
                continue
            self.store.authorize(state.id, owner)
            issue = "Application changed or is unavailable."
            if target.digest:
                event = AuditEvent(event="tool_started", workflow_id=state.id, agent="application", tool="prepare_application_record")
                self.store.authorize(state.id, owner, event=event, preparation_key=f"application:{identifier}")
                try:
                    await asyncio.to_thread(self.applications.prepare, target.scope, target.digest,
                                            lambda: self.store.authorize(state.id, owner))
                    issue = None
                except (TemplateError, JobError, VaultError):
                    pass
                self.store.authorize(state.id, owner)
                self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent="application",
                                                   tool="prepare_application_record", tool_status="failed" if issue else "succeeded"))
            state.application_results.append(ApplicationBatchResult(application_id=identifier, prepared=issue is None, issue=issue))
            self._checkpoint(state, owner)
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    async def _execute_preparation(self, state, owner):
        if not self.preparation:
            raise WorkflowError(409, "Document preparation is unavailable.")
        if [target.job_id for target in state.preparation_targets] != state.preparation.job_ids:
            raise WorkflowError(409, "The planned jobs differ from the preparation selection.")
        progress = {item.job_id: item for item in state.preparation_progress}

        def authorize():
            self.store.authorize(state.id, owner)

        def start(item, agent, tool):
            self.store.authorize(state.id, owner, preparation_key=f"{item.job_id}:{tool}", event=AuditEvent(
                event="tool_started", workflow_id=state.id, agent=agent, tool=tool,
            ))

        def finished(agent, tool, ok):
            authorize()
            self.store.append_event(AuditEvent(event="tool_finished", workflow_id=state.id, agent=agent, tool=tool,
                                               tool_status="succeeded" if ok else "failed"))

        for target in state.preparation_targets:
            authorize()
            item = progress.get(target.job_id)
            if item is None:
                item = PreparationProgress(job_id=target.job_id)
                state.preparation_progress.append(item)
            if item.phase == "complete":
                continue
            if target.issue:
                item.issues.append(target.issue)
                item.phase = "complete"
                self._checkpoint(state, owner)
                continue
            if item.phase == "evaluating":
                self._checkpoint(state, owner)
                start(item, "job_evaluation", "evaluate_preparation_job")
                try:
                    item.missing = await asyncio.to_thread(self.preparation.evaluate, target)
                except (JobError, TemplateError):
                    item.phase, item.issues = "complete", ["scope_changed"]
                except Exception:
                    item.phase, item.issues = "complete", ["evaluation_failed"]
                else:
                    item.phase = "evaluated"
                finished("job_evaluation", "evaluate_preparation_job", not item.issues)
                self._checkpoint(state, owner)
            if item.phase == "complete":
                continue
            item.phase = "preparing"
            self._checkpoint(state, owner)
            start(item, "resume_tailoring", "prepare_job_documents")
            try:
                result = await asyncio.to_thread(self.preparation.prepare, target, item.model_copy(deep=True), authorize)
            except WorkflowError:
                raise
            except (TemplateError, JobError):
                item.issues = ["scope_changed"]
            except Exception:
                item.issues = ["resume_failed", "letter_failed"]
            else:
                item.draft_id, item.issues = result.draft_id, result.issues
            item.phase = "complete"
            finished("resume_tailoring", "prepare_job_documents", not item.issues)
            self._checkpoint(state, owner)
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    @staticmethod
    def _retry_or_finish(state: WorkflowState, code: ErrorCode, max_attempts: int) -> None:
        state.add_issue(code)
        if state.attempts >= max_attempts:
            WorkflowEngine._finish(state, "timed_out" if code == "attempt_timeout" else "failed")

    async def _validate(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        assigned = select_specialists(state.objective)
        if state.goal and state.plan:
            valid = {item.task for item in state.goal_progress if item.status != "running"} == set(state.goal.tasks)
        elif state.application is not None:
            valid = state.application_prepared is True
        elif state.application_batch:
            valid = [item.application_id for item in state.application_results] == [item.application_id for item in state.application_batch]
        elif state.preparation is not None:
            valid = ([item.job_id for item in state.preparation_progress] == state.preparation.job_ids and
                     all(item.phase == "complete" for item in state.preparation_progress))
        elif state.discovery is not None:
            valid = state.opportunities is not None and {item.source_id for item in state.source_outcomes} == set(state.discovery.source_ids)
        elif state.objective == "job_semantics":
            valid = state.semantic_result is not None
        elif state.objective == "resume_rewrite":
            valid = state.rewrite_result is not None
        elif assigned:
            state.specialist_summary = summarize(
                assigned, state.specialist_reports, bool(state.plan and state.plan.job_catalogue), bool(state.plan and state.plan.job_matching),
                include_recruitment=bool(state.plan and state.plan.recruitment_summary), career=bool(state.career_focus),
            )
            valid = state.specialist_summary is not None and (not state.career_focus or state.career_assessment_id is not None)
        else:
            valid = state.result == self._calculate(state.objective, state.context)
        if not valid:
            state.result = None
            state.add_issue("invalid_result")
            self._finish(state, "failed")
        else:
            self._advance(state, "completion")
        return self._checkpoint(state, runtime.context.owner)

    async def _complete(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        state.completed_stages.append("completion")
        self._finish(state, "completed")
        completed = self._checkpoint(state, runtime.context.owner)
        if self.memory:
            try:
                await asyncio.to_thread(self.memory.capture, state)
            except Exception:
                logging.getLogger(__name__).warning("Local workflow memory could not be recorded.")
        return completed

    def start(self, workflow: WorkflowStart | str) -> WorkflowState:
        state, owner = self.store.claim(workflow, _EXECUTION_SECONDS + 2, discovery_lease_seconds=_DISCOVERY_SECONDS + 2,
                                        local_model_lease_seconds=_LOCAL_MODEL_SECONDS + 2)
        if owner is None:
            return state
        task = asyncio.create_task(self._run(state, owner))
        self._tasks[state.id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self._tasks.get(state.id) is done:
                del self._tasks[state.id]

        task.add_done_callback(forget)
        return state

    def decide(self, workflow_id: str, decision: ApprovalDecision):
        if decision.provider and self.store.get(workflow_id).objective in ("job_semantics", "resume_rewrite", "adaptive_goal"):
            raise WorkflowError(422, "This review uses the approved local model only.")
        model, configuration = self._provider_configuration(decision.provider) if decision.provider else (None, None)
        return self.store.decide(workflow_id, decision, model=model, configuration=configuration)

    def emergency(self, engaged: bool) -> None:
        self.store.emergency(engaged)
        if engaged:
            for task in self._tasks.values():
                task.cancel()

    def stop(self, workflow_id: str, *, cancel: bool) -> WorkflowState:
        state = self.store.stop(workflow_id, cancel=cancel)
        if task := self._tasks.get(workflow_id):
            task.cancel()
        return state

    async def close(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, state: WorkflowState, owner: str) -> None:
        try:
            with tracing_context(enabled=False):
                deadline = (_PREPARATION_SECONDS if state.preparation is not None or state.application_batch else
                            _DISCOVERY_SECONDS if state.discovery is not None else
                            _LOCAL_MODEL_SECONDS if state.model_provider == "ollama" or state.goal else _EXECUTION_SECONDS)
                async with asyncio.timeout(deadline):
                    await self._graph.ainvoke(
                        {"workflow": state.model_dump(mode="json")},
                        config={"recursion_limit": 12, "callbacks": []},
                        context=_Run(owner),
                    )
        except _OwnershipLost:
            return
        except asyncio.CancelledError:
            self._settle(state.id, owner, "interrupted", "interrupted")
            raise
        except TimeoutError:
            self._settle(state.id, owner, "interrupted" if state.preparation or state.application or state.application_batch or state.career_focus or state.goal else "timed_out", "deadline")
        except (WorkflowError, JobError, TemplateError):
            self._settle(state.id, owner, "failed", "permission_denied")
        except Exception:
            self._settle(state.id, owner, "failed", "execution_error")

    def _settle(self, workflow_id: str, owner: str, status: Status, code: ErrorCode) -> None:
        try:
            current = self.store.get(workflow_id)
            if current.status == "running":
                if current.active_source is not None:
                    current.source_outcomes.append(SourceOutcome(
                        source_id=current.active_source, status="interrupted", message="The active refresh did not finish.",
                    ))
                    current.active_source = None
                current.add_issue(code)
                if status == "interrupted":
                    current.status = status
                else:
                    self._finish(current, status)
                self.store.checkpoint(current, owner)
        except WorkflowError:
            # A failed store remains recoverable when the execution lease expires.
            return
