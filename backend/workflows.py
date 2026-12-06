from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, Field

from backend.ai import ModelGateway, ProviderError
from backend.routing import ModelRouter, RoutingPaused
from backend.specialist_tools import ToolRegistry
from backend.specialists import delegate, select_specialists, summarize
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

_MAX_ATTEMPTS = 3
_EXECUTION_SECONDS = 10
_ATTEMPT_SECONDS = 2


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
        tools: ToolRegistry | None = None,
    ) -> None:
        self.store = WorkflowStore(data_dir)
        self._model_gateway = model_gateway
        self._tools = tools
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

    def _checkpoint(self, state: WorkflowState, owner: str) -> _GraphState:
        if not self.store.checkpoint(state, owner):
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

    async def _plan(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        state.plan = WorkflowPlan(
            operation=state.objective, item_count=len(state.context),
            delegates=select_specialists(state.objective),
        )
        self._advance(state, "execution")
        if state.pause_after_plan:
            state.status = "interrupted"
        return self._checkpoint(state, runtime.context.owner)

    async def _execute(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        owner = runtime.context.owner
        plan = state.plan
        if (
            plan is None or plan.item_count != len(state.context) or plan.operation != state.objective
            or plan.delegates != select_specialists(state.objective)
        ):
            state.add_issue("invalid_result")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)
        if state.attempts >= _MAX_ATTEMPTS:
            state.add_issue("attempt_limit")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)

        state.attempts += 1
        self._checkpoint(state, owner)
        if plan.delegates:
            return await self._execute_specialists(state, owner)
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
            self._retry_or_finish(state, "attempt_timeout")
        except ProviderError as error:
            match error.code:
                case "timeout":
                    self._retry_or_finish(state, "attempt_timeout")
                case "unavailable":
                    self._retry_or_finish(state, "provider_unavailable")
                case "rate_limited":
                    self._retry_or_finish(state, "rate_limited")
                case _:
                    state.add_issue("provider_error")
                    self._finish(state, "failed")
        else:
            self._advance(state, "validation")
        checkpoint = self._checkpoint(state, owner)
        if state.status == "running" and state.stage == "execution":
            await asyncio.sleep(0.1 * 2 ** (state.attempts - 1))
        return checkpoint

    async def _execute_specialists(self, state: WorkflowState, owner: str) -> _GraphState:
        assigned = select_specialists(state.objective)
        finished = [report.agent for report in state.specialist_reports]
        if self._tools is None or finished != assigned[:len(finished)]:
            state.add_issue("execution_error")
            self._finish(state, "failed")
            return self._checkpoint(state, owner)
        for agent in assigned[len(finished):]:
            state.specialist_reports.append(await delegate(agent, self._tools))
            self._checkpoint(state, owner)
        self._advance(state, "validation")
        return self._checkpoint(state, owner)

    @staticmethod
    def _retry_or_finish(state: WorkflowState, code: ErrorCode) -> None:
        state.add_issue(code)
        if state.attempts >= _MAX_ATTEMPTS:
            WorkflowEngine._finish(state, "timed_out" if code == "attempt_timeout" else "failed")

    async def _validate(self, data: _GraphState, runtime: Runtime[_Run]) -> _GraphState:
        state = WorkflowState.model_validate(data["workflow"])
        assigned = select_specialists(state.objective)
        if assigned:
            state.specialist_summary = summarize(assigned, state.specialist_reports)
            valid = state.specialist_summary is not None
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
        return self._checkpoint(state, runtime.context.owner)

    def start(self, workflow: WorkflowStart | str) -> WorkflowState:
        state, owner = self.store.claim(workflow, _EXECUTION_SECONDS + 2)
        task = asyncio.create_task(self._run(state, owner))
        self._tasks[state.id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self._tasks.get(state.id) is done:
                del self._tasks[state.id]

        task.add_done_callback(forget)
        return state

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
                async with asyncio.timeout(_EXECUTION_SECONDS):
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
            self._settle(state.id, owner, "timed_out", "deadline")
        except Exception:
            self._settle(state.id, owner, "failed", "execution_error")

    def _settle(self, workflow_id: str, owner: str, status: Status, code: ErrorCode) -> None:
        try:
            current = self.store.get(workflow_id)
            if current.status == "running":
                current.add_issue(code)
                if status == "interrupted":
                    current.status = status
                else:
                    self._finish(current, status)
                self.store.checkpoint(current, owner)
        except WorkflowError:
            # A failed store remains recoverable when the execution lease expires.
            return
