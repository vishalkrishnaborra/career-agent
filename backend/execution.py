from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

from backend.routing import ProviderID
from backend.specialist_tools import Agent, ToolName, ToolStatus
from backend.specialists import SpecialistObjective
from backend.job_models import DiscoveryScope
from backend.resume_tailoring import DraftScope
from backend.resume_preparation import PreparationTarget
from backend.applications import ApplicationBatchTarget, ApplicationScope
from backend.goal_planning import GoalScope, GoalStep

Stage = Literal["planning", "execution", "validation", "completion"]
Status = Literal["running", "interrupted", "awaiting_approval", "completed", "cancelled", "failed", "timed_out"]
Objective = Literal["sum", "maximum"]
WorkflowObjective = Objective | SpecialistObjective | Literal["job_semantics", "resume_rewrite", "prepare_documents", "prepare_application", "adaptive_goal"]
ErrorCode = Literal[
    "interrupted", "provider_unavailable", "rate_limited", "provider_error",
    "attempt_timeout", "deadline", "attempt_limit", "invalid_result", "execution_error",
    "routing_paused", "permission_denied", "approval_expired", "approval_rejected",
    "emergency_stop", "delivery_uncertain",
]
Sample = Annotated[int, Field(strict=True, ge=-1000, le=1000)]
Destination = Literal["ollama", "openrouter", "gemini"]
CareerFocus = Literal["assessment", "skills", "outcomes", "opportunities", "resume", "interview"]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "dispatching", "used", "uncertain", "cancelled"]


def now() -> datetime:
    return datetime.now(UTC)


class WorkflowError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        super().__init__(detail)


class ExecutionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Literal["manual", "assisted", "autonomous"] = "assisted"
    routine_autonomy: bool = False
    allow_workspace_reads: bool = True
    allow_model_generation: bool = False
    allow_cloud_samples: bool = False
    max_attempts: int = Field(default=3, ge=1, le=3)
    max_tools: int = Field(default=12, ge=1, le=27)
    approval_seconds: int = Field(default=600, ge=5, le=900)


class ActionPreview(BaseModel):
    kind: Literal["local_compute", "workspace_read", "model_generation", "local_preparation"]
    objective: WorkflowObjective
    agents: list[Agent] = Field(default_factory=list, max_length=6)
    tools: list[ToolName] = Field(default_factory=list, max_length=6)
    values: list[Sample] = Field(default_factory=list, max_length=32)
    provider: Destination | None = None
    model: str | None = None
    job_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    input_digest: str | None = Field(default=None, exclude_if=lambda value: value is None)
    discovery: DiscoveryScope | None = Field(default=None, exclude_if=lambda value: value is None)
    resume: DraftScope | None = Field(default=None, exclude_if=lambda value: value is None)
    preparation: list[PreparationTarget] | None = Field(default=None, exclude_if=lambda value: value is None)
    application: ApplicationScope | None = Field(default=None, exclude_if=lambda value: value is None)
    application_batch: list[ApplicationBatchTarget] | None = Field(default=None, exclude_if=lambda value: value is None)
    career_focus: CareerFocus | None = Field(default=None, exclude_if=lambda value: value is None)
    career_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    career_thread_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    goal: GoalScope | None = Field(default=None, exclude_if=lambda value: value is None)
    goal_steps: list[GoalStep] | None = Field(default=None, max_length=6, exclude_if=lambda value: value is None)


class Approval(BaseModel):
    workflow_id: str
    preview: ActionPreview
    status: ApprovalStatus = "pending"
    revision: int = 1
    created_at: datetime = Field(default_factory=now)
    expires_at: datetime
    decided_at: datetime | None = None


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision: int = Field(ge=1)
    decision: Literal["approve", "reject", "modify"]
    provider: Destination | None = None
    values: list[Sample] | None = Field(default=None, min_length=1, max_length=32)


class EmergencySwitch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    engaged: bool


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal[
        "started", "resumed", "checkpoint", "approval", "policy_changed", "stop_engaged",
        "stop_released", "lease_recovered", "tool_started", "tool_finished",
        "provider_checked", "provider_check_started", "provider_dispatched", "provider_result",
        "browser_started", "browser_finished", "browser_handoff", "browser_filled",
        "application_dispatch_authorized", "application_dispatch_finished",
        "application_batch_authorized", "application_manual_submission_recorded",
        "application_batch_started", "application_batch_paused", "application_batch_cancelled",
        "application_batch_item_cancelled",
    ]
    workflow_id: str | None = None
    at: datetime = Field(default_factory=now)
    objective: WorkflowObjective | None = None
    agents: list[Agent] = Field(default_factory=list)
    stage: Stage | None = None
    status: Status | None = None
    approval: ApprovalStatus | Literal["modified"] | None = None
    agent: Agent | None = None
    tool: ToolName | None = None
    tool_status: ToolStatus | None = None
    issue: ErrorCode | None = None
    provider: ProviderID | None = None
    provider_ok: bool | None = None
    tokens_in: NonNegativeInt | None = None
    tokens_out: NonNegativeInt | None = None
    reported_cost_usd: float | None = Field(default=None, allow_inf_nan=False, ge=0)


def initialize(db: sqlite3.Connection) -> None:
    db.executescript("""
        CREATE TABLE IF NOT EXISTS execution_policy (
            id INTEGER PRIMARY KEY CHECK (id = 1), policy TEXT NOT NULL, stopped INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS execution_approvals (
            workflow_id TEXT PRIMARY KEY, status TEXT NOT NULL, expires REAL NOT NULL,
            configuration TEXT, data TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS execution_approvals_expiry
            ON execution_approvals(status, expires);
        CREATE TABLE IF NOT EXISTS workflow_requests (
            request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, workflow_id TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS execution_events (
            sequence INTEGER PRIMARY KEY, data TEXT NOT NULL
        );
    """)


def read_policy(db: sqlite3.Connection) -> tuple[ExecutionPolicy, bool]:
    row = db.execute("SELECT policy, stopped FROM execution_policy WHERE id = 1").fetchone()
    return (ExecutionPolicy.model_validate_json(row["policy"]), bool(row["stopped"])) if row else (ExecutionPolicy(), False)


def write_policy(db: sqlite3.Connection, policy: ExecutionPolicy, stopped: bool) -> None:
    db.execute(
        "INSERT OR REPLACE INTO execution_policy VALUES (1, ?, ?)", (policy.model_dump_json(), stopped)
    )


def approval_row(db: sqlite3.Connection, workflow_id: str) -> tuple[Approval, str | None] | None:
    row = db.execute(
        "SELECT data, configuration FROM execution_approvals WHERE workflow_id = ?", (workflow_id,)
    ).fetchone()
    return (Approval.model_validate_json(row["data"]), row["configuration"]) if row else None


def write_approval(db: sqlite3.Connection, approval: Approval, configuration: str | None) -> None:
    db.execute(
        "INSERT OR REPLACE INTO execution_approvals VALUES (?, ?, ?, ?, ?)",
        (approval.workflow_id, approval.status, approval.expires_at.timestamp(), configuration, approval.model_dump_json()),
    )


def log(db: sqlite3.Connection, event: AuditEvent) -> None:
    # Callers build allowlisted events; free text and arbitrary metadata stay outside the journal.
    cursor = db.execute("INSERT INTO execution_events (data) VALUES (?)", (event.model_dump_json(exclude_none=True),))
    db.execute("DELETE FROM execution_events WHERE sequence <= ?", (cursor.lastrowid - 2000,))
