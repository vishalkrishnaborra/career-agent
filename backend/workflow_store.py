from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Iterator, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from backend.specialist_tools import Agent
from backend.specialists import SpecialistObjective, SpecialistReport, SpecialistSummary

Stage = Literal["planning", "execution", "validation", "completion"]
Status = Literal["running", "interrupted", "completed", "cancelled", "failed", "timed_out"]
Objective = Literal["sum", "maximum"]
WorkflowObjective = Objective | SpecialistObjective
ErrorCode = Literal[
    "interrupted", "provider_unavailable", "rate_limited", "provider_error",
    "attempt_timeout", "deadline", "attempt_limit", "invalid_result", "execution_error",
    "routing_paused",
]
Sample = Annotated[int, Field(strict=True, ge=-1000, le=1000)]


def now() -> datetime:
    return datetime.now(UTC)


class WorkflowError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        super().__init__(detail)


class WorkflowStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: WorkflowObjective
    values: list[Sample] = Field(default_factory=list, max_length=32)
    pause_after_plan: StrictBool = False

    @model_validator(mode="after")
    def validate_context(self) -> WorkflowStart:
        if bool(self.values) != (self.objective in ("sum", "maximum")):
            raise ValueError("Sample workflows require numbers. Specialist workflows use local records.")
        return self


class WorkflowIssue(BaseModel):
    stage: Stage
    code: ErrorCode
    at: datetime = Field(default_factory=now)


class WorkflowPlan(BaseModel):
    operation: WorkflowObjective
    item_count: int = Field(ge=0, le=32)
    delegates: list[Agent] = Field(default_factory=list, max_length=6)


class WorkflowState(BaseModel):
    id: str
    objective: WorkflowObjective
    context: list[Sample]
    pause_after_plan: bool
    status: Status = "running"
    stage: Stage = "planning"
    completed_stages: list[Stage] = Field(default_factory=list)
    plan: WorkflowPlan | None = None
    attempts: int = 0
    result: int | None = None
    specialist_reports: list[SpecialistReport] = Field(default_factory=list, max_length=6)
    specialist_summary: SpecialistSummary | None = None
    errors: list[WorkflowIssue] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None
    retry_after: datetime | None = None

    def add_issue(self, code: ErrorCode) -> None:
        self.errors = [*self.errors[-7:], WorkflowIssue(stage=self.stage, code=code)]


class WorkflowStore:
    """Keep one JSON checkpoint per workflow and guard writes with a short-lived owner ID."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "workflows.sqlite3"

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=0.5)
            connection.row_factory = sqlite3.Row
            try:
                with connection:
                    connection.execute("""
                        CREATE TABLE IF NOT EXISTS workflows (
                            id TEXT PRIMARY KEY, state TEXT NOT NULL, updated_at TEXT NOT NULL,
                            owner TEXT, lease_until REAL
                        )
                    """)
                    if write:
                        connection.execute("BEGIN IMMEDIATE")
                    yield connection
            finally:
                connection.close()
        except (OSError, sqlite3.Error, ValidationError):
            raise WorkflowError(503, "Workflow storage is unavailable.") from None

    @staticmethod
    def _load(row: sqlite3.Row) -> WorkflowState:
        state = WorkflowState.model_validate_json(row["state"])
        if state.status == "running" and row["lease_until"] <= time.time():
            state.status = "interrupted"
            state.add_issue("interrupted")
            state.errors[-1].at = datetime.fromtimestamp(row["lease_until"], UTC)
            state.updated_at = state.errors[-1].at
        return state

    @staticmethod
    def _find(connection: sqlite3.Connection, workflow_id: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
        if row is None:
            raise WorkflowError(404, "Workflow not found.")
        return row

    def get(self, workflow_id: str) -> WorkflowState:
        with self._connection() as connection:
            return self._load(self._find(connection, workflow_id))

    def recent(self) -> list[WorkflowState]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM workflows ORDER BY updated_at DESC, id LIMIT 20"
            ).fetchall()
            return [self._load(row) for row in rows]

    @staticmethod
    def _save(
        connection: sqlite3.Connection, state: WorkflowState,
        owner: str | None, lease_until: float | None,
    ) -> None:
        state.updated_at = now()
        if state.status != "running":
            owner = None
            lease_until = None
        connection.execute("""
            INSERT INTO workflows (id, state, updated_at, owner, lease_until)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at,
                owner = excluded.owner, lease_until = excluded.lease_until
            """, (state.id, state.model_dump_json(), state.updated_at.isoformat(), owner, lease_until))

    def claim(
        self, workflow: WorkflowStart | str, lease_seconds: float,
    ) -> tuple[WorkflowState, str]:
        with self._connection(write=True) as connection:
            if isinstance(workflow, str):
                state = self._load(self._find(connection, workflow))
                if state.status != "interrupted":
                    raise WorkflowError(409, "Only interrupted workflows can resume.")
                if state.retry_after and state.retry_after > now():
                    raise WorkflowError(409, "The provider is still in its cooldown period.")
            else:
                state = WorkflowState(
                    id=str(uuid4()), objective=workflow.objective, context=workflow.values,
                    pause_after_plan=workflow.pause_after_plan,
                )
            timestamp = time.time()
            if connection.execute(
                "SELECT 1 FROM workflows WHERE lease_until > ? LIMIT 1", (timestamp,)
            ).fetchone():
                raise WorkflowError(409, "A workflow is already running.")
            state.status = "running"
            state.retry_after = None
            owner = uuid4().hex
            self._save(connection, state, owner, timestamp + lease_seconds)
            return state, owner

    def checkpoint(self, state: WorkflowState, owner: str) -> bool:
        with self._connection(write=True) as connection:
            row = self._find(connection, state.id)
            if row["owner"] != owner or row["lease_until"] <= time.time():
                return False
            self._save(connection, state, owner, row["lease_until"])
            return True

    def stop(self, workflow_id: str, *, cancel: bool) -> WorkflowState:
        with self._connection(write=True) as connection:
            state = self._load(self._find(connection, workflow_id))
            desired: Status = "cancelled" if cancel else "interrupted"
            if state.status == desired:
                return state
            if state.status not in ("running", "interrupted"):
                raise WorkflowError(409, "This workflow has already ended.")
            state.status = desired
            if cancel:
                state.finished_at = now()
            self._save(connection, state, None, None)
            return state
