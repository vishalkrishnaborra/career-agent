from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Iterator, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from backend.specialist_tools import Agent
from backend.specialists import SpecialistReport, SpecialistSummary, planned_tools
from backend.job_matching import SemanticPairs
from backend.job_models import DiscoveryScope, OpportunityRunResult, SourceOutcome
from backend.resume_tailoring import DraftScope, RewriteResult
from backend.resume_preparation import MAX_PREPARATIONS, PreparationProgress, PreparationScope, PreparationTarget
from backend.applications import ApplicationBatchResult, ApplicationBatchTarget, ApplicationScope
from backend.goal_planning import GoalProgress, GoalScope, GoalStep, goal_tools

from backend.execution import (
    ActionPreview, Approval, ApprovalDecision, AuditEvent, CareerFocus, Destination, ErrorCode,
    ExecutionPolicy, Objective, Sample, Stage, Status, WorkflowError, WorkflowObjective,
    approval_row, initialize, log, now, read_policy, write_approval, write_policy,
)

PREPARATION_LEASE_SECONDS = 65


class WorkflowStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: WorkflowObjective
    values: list[Sample] = Field(default_factory=list, max_length=32)
    pause_after_plan: StrictBool = False
    model_provider: Destination | None = None
    request_id: UUID | None = None
    job_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    discovery: DiscoveryScope | None = Field(default=None, exclude_if=lambda value: value is None)
    resume: DraftScope | None = Field(default=None, exclude_if=lambda value: value is None)
    preparation: PreparationScope | None = Field(default=None, exclude_if=lambda value: value is None)
    application: ApplicationScope | None = Field(default=None, exclude_if=lambda value: value is None)
    application_batch: list[ApplicationScope] | None = Field(default=None, min_length=1, max_length=MAX_PREPARATIONS,
                                                           exclude_if=lambda value: value is None)
    memory_career_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    memory_thread_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    career_focus: CareerFocus | None = Field(default=None, exclude_if=lambda value: value is None)
    goal: GoalScope | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def validate_context(self) -> WorkflowStart:
        if self.objective == "adaptive_goal":
            if not self.goal or not self.request_id or any((self.values, self.model_provider, self.job_id,
                    self.discovery, self.resume, self.preparation, self.application, self.application_batch,
                    self.memory_career_id, self.memory_thread_id, self.career_focus)):
                raise ValueError("An adaptive goal requires only its local task scope and request ID.")
            return self
        if self.goal is not None:
            raise ValueError("Only adaptive goals accept a goal scope.")
        if self.career_focus and (self.objective != "career_intelligence" or not self.memory_career_id or not self.request_id):
            raise ValueError("A coordinated career review requires a profile and request ID.")
        if (self.memory_career_id or self.memory_thread_id) and (self.model_provider or self.values or self.preparation
                                                               or self.application or self.application_batch or self.resume or self.discovery):
            raise ValueError("Memory scope is available for local specialist reviews.")
        if self.objective == "prepare_application":
            if (bool(self.application) == bool(self.application_batch) or self.values or self.job_id or self.discovery or self.resume
                    or self.preparation or self.model_provider or self.request_id is None):
                raise ValueError("Application preparation requires an application version and request ID.")
            if self.application_batch and len({item.application_id for item in self.application_batch}) != len(self.application_batch):
                raise ValueError("Choose distinct application records.")
            return self
        if self.application is not None or self.application_batch:
            raise ValueError("Only application preparation accepts an application scope.")
        if self.objective == "prepare_documents":
            if (self.preparation is None or self.values or self.job_id or self.discovery or self.resume
                    or self.model_provider or self.request_id is None):
                raise ValueError("Document preparation requires a local job selection and request ID.")
            return self
        if self.preparation is not None:
            raise ValueError("Only document preparation accepts a preparation scope.")
        if self.objective == "resume_rewrite":
            if self.resume is None or self.values or self.job_id or self.discovery or self.model_provider != "ollama" or self.request_id is None:
                raise ValueError("Resume rewriting requires a draft version, request ID, and local Ollama.")
            return self
        if self.resume is not None:
            raise ValueError("Only resume rewriting accepts a resume draft.")
        if self.objective == "discover_opportunities":
            if self.values or self.model_provider or self.job_id or self.discovery is None or self.request_id is None:
                raise ValueError("Discovery requires a search scope and request ID.")
            return self
        if self.discovery is not None:
            raise ValueError("Only opportunity discovery accepts a discovery scope.")
        if self.objective == "job_semantics":
            if self.values or self.model_provider != "ollama" or self.job_id is None or self.request_id is None:
                raise ValueError("Semantic review requires a job, a request ID, and a local Ollama model.")
            return self
        if self.job_id is not None:
            raise ValueError("Only semantic review accepts a job ID.")
        if bool(self.values) != (self.objective in ("sum", "maximum")):
            raise ValueError("Sample workflows require numbers. Specialist workflows use local records.")
        if self.model_provider is not None and not self.values:
            raise ValueError("Only numeric samples support model execution.")
        if self.model_provider is not None and self.request_id is None:
            raise ValueError("Model samples require a request ID.")
        return self


class WorkflowIssue(BaseModel):
    stage: Stage
    code: ErrorCode
    at: datetime = Field(default_factory=now)


class WorkflowPlan(BaseModel):
    operation: WorkflowObjective
    item_count: int = Field(ge=0, le=32)
    delegates: list[Agent] = Field(default_factory=list, max_length=6)
    job_catalogue: bool = False
    job_matching: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    recruitment_summary: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    goal_steps: list[GoalStep] = Field(default_factory=list, max_length=6, exclude_if=lambda value: not value)


class WorkflowState(BaseModel):
    id: str
    objective: WorkflowObjective
    context: list[Sample]
    pause_after_plan: bool
    use_learned_pause: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    status: Status = "running"
    stage: Stage = "planning"
    completed_stages: list[Stage] = Field(default_factory=list)
    plan: WorkflowPlan | None = None
    attempts: int = 0
    tool_calls: int = 0
    model_provider: Destination | None = None
    memory_career_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    memory_thread_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    career_focus: CareerFocus | None = Field(default=None, exclude_if=lambda value: value is None)
    career_assessment_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    job_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    input_digest: str | None = Field(default=None, exclude_if=lambda value: value is None)
    semantic_result: SemanticPairs | None = Field(default=None, exclude_if=lambda value: value is None)
    resume: DraftScope | None = Field(default=None, exclude_if=lambda value: value is None)
    rewrite_result: RewriteResult | None = Field(default=None, exclude_if=lambda value: value is None)
    discovery: DiscoveryScope | None = Field(default=None, exclude_if=lambda value: value is None)
    active_source: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    source_outcomes: list[SourceOutcome] = Field(default_factory=list, max_length=4, exclude_if=lambda value: not value)
    opportunities: OpportunityRunResult | None = Field(default=None, exclude_if=lambda value: value is None)
    preparation: PreparationScope | None = Field(default=None, exclude_if=lambda value: value is None)
    preparation_targets: list[PreparationTarget] = Field(default_factory=list, max_length=MAX_PREPARATIONS, exclude_if=lambda value: not value)
    preparation_progress: list[PreparationProgress] = Field(default_factory=list, max_length=MAX_PREPARATIONS, exclude_if=lambda value: not value)
    preparation_tools: list[str] = Field(default_factory=list, max_length=2 * MAX_PREPARATIONS, exclude_if=lambda value: not value)
    application: ApplicationScope | None = Field(default=None, exclude_if=lambda value: value is None)
    application_prepared: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    application_batch: list[ApplicationScope] = Field(default_factory=list, max_length=MAX_PREPARATIONS, exclude_if=lambda value: not value)
    application_targets: list[ApplicationBatchTarget] = Field(default_factory=list, max_length=MAX_PREPARATIONS, exclude_if=lambda value: not value)
    application_results: list[ApplicationBatchResult] = Field(default_factory=list, max_length=MAX_PREPARATIONS, exclude_if=lambda value: not value)
    result: int | None = None
    specialist_reports: list[SpecialistReport] = Field(default_factory=list, max_length=6)
    specialist_summary: SpecialistSummary | None = None
    errors: list[WorkflowIssue] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None
    retry_after: datetime | None = None
    goal: GoalScope | None = Field(default=None, exclude_if=lambda value: value is None)
    goal_progress: list[GoalProgress] = Field(default_factory=list, max_length=6, exclude_if=lambda value: not value)

    def add_issue(self, code: ErrorCode) -> None:
        self.errors = [*self.errors[-7:], WorkflowIssue(stage=self.stage, code=code)]


class WorkflowStore:
    """Persist checkpoints, approvals, idempotency keys and audit events together."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "workflows.sqlite3"
        self._schema_lock = Lock()
        self._initialized = False

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=0.5)
            connection.row_factory = sqlite3.Row
            try:
                with connection:
                    if not self._initialized:
                        with self._schema_lock:
                            if not self._initialized:
                                connection.execute("""
                                    CREATE TABLE IF NOT EXISTS workflows (
                                        id TEXT PRIMARY KEY, state TEXT NOT NULL, updated_at TEXT NOT NULL,
                                        owner TEXT, lease_until REAL
                                    )
                                """)
                                initialize(connection)
                                connection.execute("CREATE INDEX IF NOT EXISTS workflow_leases ON workflows(lease_until) "
                                                   "WHERE owner IS NOT NULL")
                                self._initialized = True
                    if write:
                        connection.execute("BEGIN IMMEDIATE")
                    yield connection
            finally:
                connection.close()
        except (OSError, sqlite3.Error, ValidationError):
            raise WorkflowError(503, "Workflow storage is unavailable.") from None

    @staticmethod
    def _load(row: sqlite3.Row) -> WorkflowState:
        return WorkflowState.model_validate_json(row["state"])

    @staticmethod
    def _find(db: sqlite3.Connection, workflow_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
        if row is None:
            raise WorkflowError(404, "Workflow not found.")
        return row

    @staticmethod
    def _owns(row: sqlite3.Row, owner: str) -> bool:
        return row["owner"] == owner and row["lease_until"] > time.time()

    @staticmethod
    def _save(db: sqlite3.Connection, state: WorkflowState, owner: str | None, lease_until: float | None) -> None:
        state.updated_at = now()
        if state.status != "running":
            owner, lease_until = None, None
        db.execute("""
            INSERT INTO workflows (id, state, updated_at, owner, lease_until)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at,
                owner = excluded.owner, lease_until = excluded.lease_until
            """, (state.id, state.model_dump_json(), state.updated_at.isoformat(), owner, lease_until))

    @staticmethod
    def _audit_state(db: sqlite3.Connection, state: WorkflowState, event: str = "checkpoint", issue=None) -> None:
        log(db, AuditEvent(
            event=event, workflow_id=state.id, objective=state.objective, stage=state.stage,
            status=state.status, issue=issue, agents=state.plan.delegates if state.plan else [],
        ))

    @staticmethod
    def _approval_change(db, approval, configuration, status, *, event=None) -> None:
        approval.status = status
        approval.revision += 1
        approval.decided_at = now()
        write_approval(db, approval, configuration)
        log(db, AuditEvent(event="approval", workflow_id=approval.workflow_id, approval=event or status))

    def _interrupt(self, db, state: WorkflowState, *, reason: ErrorCode, cancel: bool = False) -> None:
        if state.active_source is not None:
            state.source_outcomes.append(SourceOutcome(
                source_id=state.active_source, status="interrupted",
                message="The refresh was interrupted. Check source health or refresh it separately.",
            ))
            state.active_source = None
        entry = approval_row(db, state.id)
        if entry and entry[0].status == "dispatching":
            self._approval_change(db, *entry, "uncertain")
            state.status = "failed"
            reason = "delivery_uncertain"
        elif cancel:
            state.status = "cancelled"
            if entry and entry[0].status in ("pending", "approved"):
                self._approval_change(db, *entry, "cancelled")
        else:
            state.status = "interrupted"
        if reason != "interrupted" or not cancel:
            state.add_issue(reason)
        if state.status in ("cancelled", "failed"):
            state.finished_at = now()
        self._save(db, state, None, None)

    def recover(self) -> None:
        with self._connection() as db:
            timestamp = time.time()
            due = db.execute("""SELECT EXISTS(SELECT 1 FROM workflows WHERE owner IS NOT NULL AND lease_until<=?)
                OR EXISTS(SELECT 1 FROM execution_approvals WHERE status IN ('pending','approved') AND expires<=?)""",
                             (timestamp, timestamp)).fetchone()[0]
        if not due:
            return
        with self._connection(write=True) as db:
            timestamp = time.time()
            stale = db.execute(
                "SELECT * FROM workflows WHERE owner IS NOT NULL AND lease_until <= ?", (timestamp,)
            ).fetchall()
            for row in stale:
                state = self._load(row)
                self._interrupt(db, state, reason="interrupted")
                self._audit_state(db, state, "lease_recovered", state.errors[-1].code)
            expired = db.execute("""
                SELECT workflow_id FROM execution_approvals
                WHERE status IN ('pending', 'approved') AND expires <= ?
            """, (timestamp,)).fetchall()
            for row in expired:
                entry = approval_row(db, row["workflow_id"])
                self._approval_change(db, *entry, "expired")
                state = self._load(self._find(db, row["workflow_id"]))
                if state.status in ("running", "interrupted", "awaiting_approval"):
                    self._interrupt(db, state, reason="approval_expired", cancel=True)
                    self._audit_state(db, state, issue="approval_expired")

    def policy(self) -> tuple[ExecutionPolicy, bool]:
        with self._connection() as db:
            return read_policy(db)

    def set_policy(self, policy: ExecutionPolicy) -> None:
        with self._connection(write=True) as db:
            _, stopped = read_policy(db)
            write_policy(db, policy, stopped)
            log(db, AuditEvent(event="policy_changed"))

    def emergency(self, engaged: bool) -> None:
        self.recover()
        with self._connection(write=True) as db:
            policy, stopped = read_policy(db)
            if stopped == engaged:
                return
            write_policy(db, policy, engaged)
            log(db, AuditEvent(event="stop_engaged" if engaged else "stop_released"))
            if engaged:
                for row in db.execute("SELECT * FROM workflows WHERE owner IS NOT NULL").fetchall():
                    state = self._load(row)
                    self._interrupt(db, state, reason="emergency_stop")
                    self._audit_state(db, state, issue=state.errors[-1].code)

    def get(self, workflow_id: str) -> WorkflowState:
        self.recover()
        with self._connection() as db:
            return self._load(self._find(db, workflow_id))

    def recent(self) -> list[WorkflowState]:
        self.recover()
        with self._connection() as db:
            return [self._load(row) for row in db.execute(
                "SELECT * FROM workflows ORDER BY updated_at DESC, id LIMIT 20"
            ).fetchall()]

    def pending_approval_count(self, at: float) -> int:
        with self._connection() as db:
            return db.execute("SELECT count(*) FROM execution_approvals WHERE status='pending' AND expires>?", (at,)).fetchone()[0]

    def approvals(self) -> list[Approval]:
        self.recover()
        with self._connection() as db:
            return [Approval.model_validate_json(row["data"]) for row in db.execute("""
                SELECT data FROM execution_approvals
                ORDER BY (status = 'pending') DESC, expires DESC LIMIT 50
            """).fetchall()]

    def history(self, workflow_id: str | None = None) -> list[AuditEvent]:
        self.recover()
        with self._connection() as db:
            if workflow_id is None:
                rows = db.execute("SELECT data FROM execution_events ORDER BY sequence DESC LIMIT 100")
            else:
                rows = db.execute("""SELECT data FROM execution_events
                    WHERE json_extract(data, '$.workflow_id') = ? ORDER BY sequence DESC LIMIT 100""", (workflow_id,))
            return [AuditEvent.model_validate_json(row["data"]) for row in rows]

    @staticmethod
    def _check_policy(policy: ExecutionPolicy, state: WorkflowState) -> None:
        if state.model_provider and (
            not policy.allow_model_generation
            or (state.model_provider in ("openrouter", "gemini") and not policy.allow_cloud_samples)
        ):
            raise WorkflowError(403, "Model execution is outside the configured permissions.")
        if not state.context and not policy.allow_workspace_reads:
            raise WorkflowError(403, "Workspace reads are outside the configured permissions.")

    @staticmethod
    def needs_review(policy: ExecutionPolicy, state: WorkflowState) -> bool:
        if (policy.routine_autonomy and policy.mode != "manual" and not state.application
                and not state.application_batch and state.model_provider in (None, "ollama")
                and state.objective in {
                    "discover_opportunities", "job_discovery", "job_evaluation", "job_semantics",
                    "prepare_documents", "resume_rewrite", "career_intelligence", "career_review", "adaptive_goal",
                } and (not state.goal or "recruitment" not in state.goal.tasks)):
            return False
        return (
            state.model_provider is not None or state.preparation is not None or state.application is not None or bool(state.application_batch) or policy.mode == "manual"
            or (policy.mode == "assisted" and not state.context)
        )

    def claim(self, workflow: WorkflowStart | str, lease_seconds: float, *,
              discovery_lease_seconds: float | None = None,
              local_model_lease_seconds: float | None = None) -> tuple[WorkflowState, str | None]:
        self.recover()
        with self._connection(write=True) as db:
            policy, stopped = read_policy(db)
            if isinstance(workflow, str):
                state = self._load(self._find(db, workflow))
                if state.status != "interrupted":
                    raise WorkflowError(409, "Only interrupted or approved workflows can resume.")
                if state.retry_after and state.retry_after > now():
                    raise WorkflowError(409, "The provider is still in its cooldown period.")
            else:
                fingerprint = sha256(workflow.model_dump_json(exclude={"request_id"}).encode()).hexdigest()
                if workflow.request_id:
                    row = db.execute(
                        "SELECT fingerprint, workflow_id FROM workflow_requests WHERE request_id = ?",
                        (str(workflow.request_id),),
                    ).fetchone()
                    if row:
                        if row["fingerprint"] != fingerprint:
                            raise WorkflowError(409, "This request ID belongs to a different workflow.")
                        return self._load(self._find(db, row["workflow_id"])), None
                state = WorkflowState(
                    id=str(uuid4()), objective=workflow.objective, context=workflow.values,
                    pause_after_plan=workflow.pause_after_plan, model_provider=workflow.model_provider,
                    use_learned_pause=True if "pause_after_plan" not in workflow.model_fields_set and not any((
                        workflow.values, workflow.model_provider, workflow.preparation, workflow.application, workflow.application_batch,
                        workflow.resume, workflow.discovery, workflow.job_id, workflow.goal,
                    )) else None,
                    job_id=str(workflow.job_id) if workflow.job_id else None,
                    discovery=workflow.discovery,
                    resume=workflow.resume,
                    preparation=workflow.preparation,
                    application=workflow.application,
                    application_batch=workflow.application_batch or [],
                    memory_career_id=workflow.memory_career_id, memory_thread_id=workflow.memory_thread_id, career_focus=workflow.career_focus,
                    goal=workflow.goal,
                )
            if stopped:
                raise WorkflowError(409, "Emergency stop is engaged.")
            self._check_policy(policy, state)
            timestamp = time.time()
            if db.execute("SELECT 1 FROM workflows WHERE lease_until > ? LIMIT 1", (timestamp,)).fetchone():
                raise WorkflowError(409, "A workflow is already running.")
            state.status = "running"
            state.retry_after = None
            owner = uuid4().hex
            lease = discovery_lease_seconds if state.discovery is not None and discovery_lease_seconds else lease_seconds
            if (state.model_provider == "ollama" or state.goal) and local_model_lease_seconds:
                lease = local_model_lease_seconds
            if state.preparation is not None or state.application_batch:
                lease = PREPARATION_LEASE_SECONDS
            self._save(db, state, owner, timestamp + lease)
            if isinstance(workflow, WorkflowStart) and workflow.request_id:
                db.execute("INSERT INTO workflow_requests VALUES (?, ?, ?)",
                           (str(workflow.request_id), fingerprint, state.id))
            self._audit_state(db, state, "resumed" if isinstance(workflow, str) else "started")
            return state, owner

    def checkpoint(self, state: WorkflowState, owner: str, *, preview=None, configuration=None,
                   model_finished: bool = False, abandon_dispatch: bool = False) -> bool:
        with self._connection(write=True) as db:
            row = self._find(db, state.id)
            policy, stopped = read_policy(db)
            if not self._owns(row, owner) or stopped:
                return False
            previous = self._load(row)
            state.tool_calls = previous.tool_calls
            state.preparation_tools = previous.preparation_tools
            entry = approval_row(db, state.id)
            if preview is not None and entry is None:
                approval = Approval(workflow_id=state.id, preview=preview, expires_at=now() + timedelta(seconds=policy.approval_seconds))
                write_approval(db, approval, configuration)
                log(db, AuditEvent(event="approval", workflow_id=state.id, approval="pending"))
                state.status = "awaiting_approval"
            if model_finished and (not entry or entry[0].status != "dispatching"):
                raise WorkflowError(409, "No approved model dispatch can be completed.")
            if entry and (model_finished or (state.status == "completed" and entry[0].status == "approved")):
                self._approval_change(db, *entry, "used")
            elif entry and entry[0].status == "dispatching" and (abandon_dispatch or state.status != "running"):
                self._approval_change(db, *entry, "uncertain")
                state.status = "failed"
                state.add_issue("delivery_uncertain")
                state.finished_at = now()
            lease_until = time.time() + PREPARATION_LEASE_SECONDS if state.preparation or state.application_batch else row["lease_until"]
            self._save(db, state, owner, lease_until)
            if previous.stage != state.stage or previous.status != state.status or previous.errors != state.errors:
                issue = state.errors[-1].code if previous.errors != state.errors else None
                self._audit_state(db, state, issue=issue)
            return True

    def approval(self, workflow_id: str) -> Approval | None:
        with self._connection() as db:
            item = approval_row(db, workflow_id)
            return item[0] if item else None

    def decide(self, workflow_id: str, decision: ApprovalDecision, *, model=None, configuration=None) -> Approval:
        self.recover()
        with self._connection(write=True) as db:
            row = self._find(db, workflow_id)
            state = self._load(row)
            entry = approval_row(db, workflow_id)
            if not entry or entry[0].status != "pending" or entry[0].revision != decision.revision or entry[0].expires_at <= now():
                raise WorkflowError(409, "The approval changed or expired. Refresh the preview.")
            approval, approved_config = entry
            policy, stopped = read_policy(db)
            if decision.decision == "modify":
                if state.objective in ("job_semantics", "resume_rewrite", "prepare_application", "adaptive_goal"):
                    raise WorkflowError(422, "Start a new review to change its scope.")
                if decision.provider is None and decision.values is None:
                    raise WorkflowError(422, "Choose a revised destination or sample values.")
                if decision.provider is not None:
                    if not state.model_provider or not model or not configuration:
                        raise WorkflowError(422, "Choose a configured model destination.")
                    state.model_provider = approval.preview.provider = decision.provider
                    approval.preview.model = model
                    approved_config = configuration
                if decision.values is not None:
                    if not state.context:
                        raise WorkflowError(422, "This preview has no numeric sample.")
                    state.context = approval.preview.values = decision.values
                    state.plan.item_count = len(state.context)
                self._approval_change(db, approval, approved_config, "pending", event="modified")
            elif decision.decision == "approve":
                if decision.provider is not None or decision.values is not None:
                    raise WorkflowError(422, "Save the revised preview before approving it.")
                if stopped:
                    raise WorkflowError(409, "Emergency stop is engaged.")
                self._check_policy(policy, state)
                self._approval_change(db, approval, approved_config, "approved")
                state.status = "interrupted"
            else:
                if decision.provider is not None or decision.values is not None:
                    raise WorkflowError(422, "Reject the current preview without modifications.")
                self._approval_change(db, approval, approved_config, "rejected")
                state.status = "cancelled"
                state.finished_at = now()
                state.add_issue("approval_rejected")
            self._save(db, state, None, None)
            self._audit_state(db, state, issue="approval_rejected" if decision.decision == "reject" else None)
            return approval

    def authorize(self, workflow_id: str, owner: str, *, provider=None, configuration=None,
                  dispatch: bool = False, event: AuditEvent | None = None, preparation_key: str | None = None) -> None:
        with self._connection(write=True) as db:
            row = self._find(db, workflow_id)
            policy, stopped = read_policy(db)
            if stopped or not self._owns(row, owner):
                raise WorkflowError(409, "The workflow no longer owns execution.")
            state = self._load(row)
            self._check_policy(policy, state)
            if state.attempts > policy.max_attempts:
                raise WorkflowError(403, "The workflow reached its execution attempt limit.")
            if self.needs_review(policy, state):
                entry = approval_row(db, workflow_id)
                if not entry or entry[0].status != "approved" or entry[0].expires_at <= now():
                    raise WorkflowError(409, "Current approval is required.")
                preview = entry[0].preview
                if (
                    preview.objective != state.objective or preview.values != state.context
                    or preview.provider != state.model_provider
                    or preview.job_id != state.job_id or preview.input_digest != state.input_digest
                    or preview.discovery != state.discovery
                    or preview.resume != state.resume
                    or preview.preparation != (state.preparation_targets if state.preparation else None)
                    or preview.application != state.application
                    or preview.application_batch != (state.application_targets if state.application_batch else None)
                    or preview.career_focus != state.career_focus
                    or preview.career_id != (str(state.memory_career_id) if state.career_focus else None)
                    or preview.career_thread_id != (str(state.memory_thread_id) if state.career_focus and state.memory_thread_id else None)
                    or preview.goal != state.goal
                    or preview.goal_steps != (state.plan.goal_steps if state.goal and state.plan else None)
                    or preview.agents != (state.plan.delegates if state.plan else [])
                    or preview.tools != (goal_tools(state.plan.goal_steps) if state.goal and state.plan else planned_tools(
                        preview.agents, bool(state.plan and state.plan.job_catalogue), bool(state.plan and state.plan.job_matching),
                        discovery_refresh=bool(state.discovery.source_ids) if state.discovery is not None else None,
                        preparation=state.preparation is not None,
                        application=state.application is not None or bool(state.application_batch),
                        include_recruitment=bool(state.plan and state.plan.recruitment_summary),
                        career=bool(state.career_focus),
                    ))
                ):
                    raise WorkflowError(409, "The workflow differs from its approved preview.")
                if provider is not None and (provider != entry[0].preview.provider or configuration != entry[1]):
                    raise WorkflowError(409, "The approved provider configuration changed.")
                if dispatch:
                    self._approval_change(db, *entry, "dispatching")
            if event:
                if event.event == "tool_started":
                    if preparation_key in state.preparation_tools:
                        return
                    if state.tool_calls >= policy.max_tools:
                        raise WorkflowError(403, "The workflow reached its tool execution limit.")
                    state.tool_calls += 1
                    if preparation_key:
                        state.preparation_tools.append(preparation_key)
                    self._save(db, state, owner, row["lease_until"])
                log(db, event)

    def append_event(self, event: AuditEvent) -> None:
        with self._connection(write=True) as db:
            log(db, event)

    def stop(self, workflow_id: str, *, cancel: bool) -> WorkflowState:
        self.recover()
        with self._connection(write=True) as db:
            state = self._load(self._find(db, workflow_id))
            desired: Status = "cancelled" if cancel else "interrupted"
            if state.status == desired:
                return state
            if state.status not in ("running", "interrupted", "awaiting_approval"):
                raise WorkflowError(409, "This workflow has already ended.")
            if state.status == "awaiting_approval" and not cancel:
                return state
            self._interrupt(db, state, reason="interrupted", cancel=cancel)
            self._audit_state(db, state, issue=state.errors[-1].code if state.errors else None)
            return state
