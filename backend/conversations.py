"""Encrypted conversations that reference real supervisor workflows."""

import asyncio
from datetime import UTC, date, datetime, time
import json
import re
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import Field, StrictBool, ValidationError, field_validator

from backend.applications import ApplicationScope
from backend.career_workflows import question_focus
from backend.ai import ProviderError
from backend.execution import ApprovalDecision, AuditEvent, WorkflowError
from backend.routing import RoutePermit, RoutingPaused
from backend.external_tracking import ExternalImport, public_job_url
from backend.goal_planning import GoalScope, GoalTask
from backend.job_models import DiscoveryScope, JobError, OpportunitySearch
from backend.job_workspace import interpret_search
from backend.memory import _PRIVATE_TEXT
from backend.resume_preparation import PreparationCommand, interpret_preparation
from backend.resume_templates import TemplateError, TemplateModel
from backend.workflow_store import WorkflowStart

HELP = "Try finding jobs, evaluating a selected job, preparing a resume or application, or asking for career advice."
REPLY_UNAVAILABLE = "Local chat could not answer this question. Ask again or try a specific job or career request."
Action = Literal["approve", "reject", "pause", "resume", "cancel", "retry"]
Intent = Literal["onboarding", "discovery", "evaluation", "documents", "application", "career", "management", "clarification", "goal"]
MANAGEMENT = re.compile(r"(?:please )?(pause|resume|continue|cancel|stop|status|show status)(?: (?:the |this |my )?(?:current |last )?(?:workflow|run))?[.!]?", re.I)
MANUAL_APPLICATION = re.compile(r"(?:i applied to|i manually applied to|record my application for)\s+"
                                r"(this job|https://\S+)\s+on\s+(\d{4}-\d{2}-\d{2})[.!]?", re.I)


class Message(TemplateModel):
    request_id: UUID
    text: str = Field(min_length=2, max_length=400)
    job_id: UUID | None = None
    clear_job: StrictBool = False
    career_id: UUID | None = None
    application_id: UUID | None = None
    source_ids: list[UUID] = Field(default_factory=list, max_length=4)

    @field_validator("text")
    @classmethod
    def safe_text(cls, text):
        text = " ".join(text.split())
        if len(text) < 2 or not text.isprintable() or _PRIVATE_TEXT.search(text):
            raise ValueError("Use plain text without credentials or contact addresses.")
        for link in re.findall(r"https://[^\s<>]+", text, re.I):
            public_job_url(link.rstrip(".,!"))
        return text


class Turn(TemplateModel):
    message: Message
    intent: Intent
    note: str | None = None
    plan: WorkflowStart | None = None
    workflow_id: UUID | None = None
    selected_job: UUID | None = None
    selected_career: UUID | None = None
    selected_application: UUID | None = None
    action: Action | None = None
    target_turn: UUID | None = None
    external: ExternalImport | None = None


class OrdinaryReply(TemplateModel):
    answer: str = Field(min_length=1, max_length=1200)


class Control(TemplateModel):
    action: Action
    revision: int | None = Field(default=None, strict=True, ge=1)


def classify(text):
    clean = text.casefold()
    if re.fullmatch(r"(?:please )?(?:(?:start|open|continue|resume) (?:guided )?onboarding|set up friday)[.!?]?", clean):
        return "onboarding", None
    if match := MANAGEMENT.fullmatch(clean):
        return "management", {"stop": "cancel", "continue": "resume", "status": None, "show status": None}.get(match[1], match[1])
    if re.match(r"(?:please )?(?:prepare|tailor|draft|generate) (?:my |a )?(?:resumes?|cover letters?|(?:application )?documents?)\b", clean):
        return "documents", None
    if re.fullmatch(r"(?:please )?(?:prepare|review|check) (?:my |the |this |an? )?application(?: readiness)?[.!?]?", clean):
        return "application", None
    if re.match(r"(?:please )?(?:evaluate|rank|score|compare|assess)\b", clean) and re.search(r"\b(jobs?|roles?|matches|listings?|opportunities|fit)\b", clean):
        return "evaluation", None
    if re.match(r"(?:please )?(?:find|show(?: me)?|search for|look for|list|discover)\b", clean) and re.search(
            r"\b(jobs?|roles?|internships?|listings?|opportunities|positions|openings)\b", clean):
        return "discovery", None
    if re.search(r"\b(fit|match)\b.*\b(this|selected) (?:job|role|listing)\b", clean):
        return "evaluation", None
    if clean.startswith(("what ", "which ", "how ", "why ", "can i ", "assess ", "review ", "career ")):
        try:
            return "career", question_focus(text)
        except TemplateError:
            pass
    return "clarification", None


def goal_clauses(text):
    return re.split(r"\s*(?:;|,?\s+then\s+|\s+and\s+(?=(?:find|rank|review|check|compare|evaluate|summarize|list|use|prepare|submit|send|apply|delete)\b))\s*",
                    text, flags=re.I)


class Conversations:
    def __init__(self, workflows, external=None):
        self.workflows = workflows
        self.apps = workflows.applications
        self.external = external
        self.workspace = self.apps.workspace

    @staticmethod
    def _thread(db, identifier):
        if not db.execute("SELECT 1 FROM conversations WHERE id=?", (str(identifier),)).fetchone():
            raise TemplateError(404, "Conversation not found.")

    def _decode(self, db, row):
        return self.apps._open(db, "conversation", f"{row['conversation_id']}:{row['id']}", 1, row["data"], Turn)

    def _turn(self, db, identifier, turn_id):
        row = db.execute("SELECT * FROM conversation_turns WHERE conversation_id=? AND id=?",
                         (str(identifier), str(turn_id))).fetchone()
        if row is None:
            raise TemplateError(404, "Conversation turn not found.")
        return self._decode(db, row)

    def _save(self, db, identifier, turn):
        stamp = datetime.now(UTC).isoformat()
        key = str(turn.message.request_id)
        data = self.apps._seal(db, "conversation", f"{identifier}:{key}", 1, turn)
        db.execute("""INSERT INTO conversation_turns VALUES (?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET data=excluded.data""", (key, str(identifier), stamp, data))
        db.execute("UPDATE conversations SET updated=? WHERE id=?", (stamp, str(identifier)))

    def index(self):
        with self.apps._db() as db:
            return [dict(row) for row in db.execute("SELECT id,updated FROM conversations ORDER BY updated DESC,id LIMIT 100")]

    def create(self):
        identifier = uuid4()
        with self.apps._db(write=True) as db:
            if db.execute("SELECT count(*) FROM conversations").fetchone()[0] >= 100:
                raise TemplateError(409, "The local conversation limit has been reached.")
            db.execute("INSERT INTO conversations VALUES (?,?)", (str(identifier), datetime.now(UTC).isoformat()))
        return {"id": identifier}

    def history(self, identifier):
        with self.apps._db() as db:
            self._thread(db, identifier)
            return [self.public(self._decode(db, row)) for row in db.execute(
                "SELECT * FROM conversation_turns WHERE conversation_id=? ORDER BY rowid", (str(identifier),))]

    @staticmethod
    def public(turn):
        return {"id": turn.message.request_id, "text": turn.message.text, "intent": turn.intent, "note": turn.note,
                "workflow_id": turn.workflow_id, "retryable": bool(turn.plan and not turn.workflow_id),
                "action": turn.action, "target_turn": turn.target_turn, "selected_job": turn.selected_job,
                "selected_application": turn.selected_application}

    def _plan(self, identifier, message, previous):
        intent, option = classify(message.text)
        def inherit(field, explicit):
            return explicit or (getattr(previous[0], field) if previous else None)

        turn = Turn(message=message, intent=intent,
                    selected_job=None if message.clear_job else inherit("selected_job", message.job_id),
                    selected_career=inherit("selected_career", message.career_id),
                    selected_application=inherit("selected_application", message.application_id))
        request = {"request_id": message.request_id}
        if re.fullmatch(r"(?:hi|hello|hey|good (?:morning|afternoon|evening))(?: friday)?[.!?]?", message.text.casefold().strip()):
            turn.note = "Hello. I can find jobs, explain how a role fits, prepare document drafts, or help plan your next career step."
            return turn
        if re.fullmatch(r"(?:help|what can you do|how can you help(?: me)?)[.!?]?", message.text.casefold().strip()):
            turn.note = "Ask me to find internships, evaluate a selected job, prepare documents for shortlisted jobs, or suggest skills to work on. You can review final drafts in Resume Studio."
            return turn
        if intent == "onboarding":
            turn.note = "Open the setup guide to continue from your saved step. Upload documents and confirm private information there."
            return turn
        if self.external and (match := MANUAL_APPLICATION.fullmatch(message.text)):
            turn.intent = "application"
            target, when = match.groups()
            turn.selected_application = None
            try:
                turn.external = ExternalImport(
                    job_id=turn.selected_job if target.casefold() == "this job" else None,
                    job_url=target if target.casefold() != "this job" else None,
                    submitted_at=datetime.combine(date.fromisoformat(when), time.min, UTC),
                    career_id=turn.selected_career, confirmed=True,
                )
            except ValueError:
                turn.note = "Use a public job URL or select a job, and include its submission date as YYYY-MM-DD."
            else:
                if not turn.external.job_id and not turn.external.job_url:
                    turn.external = None
                    turn.note = "Select the job or include its public job URL."
            return turn
        if self.external and message.text.casefold().startswith(("i applied", "i manually applied", "record my application")):
            turn.intent = "application"
            turn.note = "Tell me “I applied to this job on YYYY-MM-DD” or supply a public job URL. Enter private status links in Applications."
            return turn
        clauses = goal_clauses(message.text)
        if len(clauses) > 1 or re.search(r"\b(?:local ai|ollama)\b", message.text, re.I):
            turn.intent = "clarification"
            policy, stopped = self.workflows.store.policy()
            if stopped or not policy.allow_workspace_reads:
                turn.note = "Supervisor controls currently block new workspace runs."
            else:
                try:
                    self._goal(turn, clauses)
                except (TemplateError, JobError, ValidationError):
                    turn.note = "Choose an available job or career profile and resend the goal."
                if turn.plan:
                    turn.intent = "goal"
            return turn
        if message.source_ids and intent != "discovery":
            turn.note = "Source selections apply to discovery. Clear them for this command."
            return turn
        if intent not in {"management", "clarification"}:
            policy, stopped = self.workflows.store.policy()
            if stopped or not policy.allow_workspace_reads:
                turn.note = "Supervisor controls currently block new workspace runs."
                return turn
        try:
            if intent == "management":
                target = next((item for item in previous if item.workflow_id), None)
                if target:
                    turn.target_turn, turn.action = target.message.request_id, option
                    turn.note = "Use the workflow controls to apply this action to the attached run." if option else "Here is the current state of the attached run."
                else:
                    turn.note = "This conversation has no workflow to manage."
            elif intent == "discovery":
                search = interpret_search(re.sub(r"^(?:please )?discover\s+", "", message.text, flags=re.I))
                turn.plan = WorkflowStart(objective="discover_opportunities", discovery=DiscoveryScope(
                    search=search, source_ids=message.source_ids, career_id=turn.selected_career), **request)
            elif intent == "evaluation":
                prior = next((item.plan.discovery.search for item in previous if item.plan and item.plan.discovery
                              and item.intent == "discovery"), None)
                many = re.search(r"\b(these|those|previous|results|matches)\b", message.text, re.I)
                if many and prior:
                    scope = DiscoveryScope(search=prior)
                elif turn.selected_job:
                    job, _ = self.workspace.jobs.identity(str(turn.selected_job))
                    scope = DiscoveryScope(job_id=job.id, search=OpportunitySearch(view="all", show_filtered=True))
                elif prior and not re.search(r"\b(this|selected|that)\b", message.text, re.I):
                    scope = DiscoveryScope(search=prior)
                else:
                    turn.note = "Choose a job from results or find jobs before asking for an evaluation."
                    return turn
                turn.plan = WorkflowStart(objective="discover_opportunities",
                                          discovery=scope.model_copy(update={"career_id": turn.selected_career}), **request)
            elif intent == "documents":
                shortlist = interpret_preparation(message.text)
                if not shortlist and not turn.selected_job:
                    turn.note = "Choose a job, or ask to prepare resumes for shortlisted jobs."
                    return turn
                scope = self.workflows.preparation.command_scope(PreparationCommand(
                    command=message.text, request_id=message.request_id, career_id=turn.selected_career,
                    job_ids=[] if shortlist else [turn.selected_job]))
                turn.plan = WorkflowStart(objective="prepare_documents", preparation=scope, **request)
            elif intent == "application":
                if not turn.selected_application:
                    turn.note = "Choose an existing application, or open Applications to create a record for the selected job."
                    return turn
                with self.apps._db() as db:
                    row, data = self.apps._application(db, turn.selected_application)
                if (not message.application_id and turn.selected_job and str(turn.selected_job) != row["job_id"]):
                    turn.note = "Choose an existing application for the selected job."
                    return turn
                turn.selected_career = data.career_id
                scope = ApplicationScope(application_id=row["id"], version=row["version"])
                turn.plan = WorkflowStart(objective="prepare_application", application=scope, **request)
            elif intent == "career":
                careers = self.apps.tailoring.configured_careers()
                if not turn.selected_career and len(careers) == 1:
                    turn.selected_career = careers[0].id
                if not turn.selected_career or turn.selected_career not in {item.id for item in careers}:
                    turn.note = "Choose a career profile before starting this review."
                    return turn
                turn.plan = WorkflowStart(objective="career_intelligence", career_focus=option, **request,
                                          memory_career_id=turn.selected_career, memory_thread_id=identifier)
            else:
                turn.note = HELP
        except (TemplateError, JobError) as error:
            if error.status >= 500:
                raise
            turn.note = str(error)
        except ValidationError:
            turn.note = "Narrow the command or choose a valid job, source, or career profile."
        return turn

    def _goal(self, turn, clauses):
        tasks: list[GoalTask] = []
        search = OpportunitySearch()
        job_id = None
        local_ai = False
        if turn.selected_career and not self.apps._career(turn.selected_career):
            turn.note = "Choose an available career profile before starting this goal."
            return
        if turn.message.source_ids:
            turn.note = "Multi-step reviews use the saved catalogue. To refresh selected sources, run discovery separately."
            return
        for clause in clauses:
            clean = clause.casefold().strip(" .!?")
            if re.search(r"\b(?:not|never|don't|without|submit|send|delete|upload|approve|gemini|openrouter)\b", clean):
                turn.note = "Separate this goal into supported review steps. Application submissions and messages have their own approval workflows."
                return
            use_ai = bool(re.search(r"\b(?:local ai|ollama)\b", clean))
            if use_ai and ("job" in clean or "role" in clean or re.fullmatch(r"use (?:local ai|ollama)", clean)):
                local_ai = True
                continue
            intent, _ = classify(clause)
            if intent == "discovery" and "ranking" not in tasks:
                search = interpret_search(clause)
                tasks.extend(("catalogue", "ranking"))
            elif (intent == "evaluation" or re.fullmatch(r"(?:review|rank) (?:this|the selected) (?:job|role)", clean)):
                if re.search(r"\b(?:this|selected)\b", clean):
                    if not turn.selected_job:
                        turn.note = "Choose a job in the conversation controls before reviewing it."
                        return
                    job_id = turn.selected_job
                    search = OpportunitySearch(view="all", show_filtered=True)
                tasks.extend(("catalogue", "ranking"))
            elif re.fullmatch(r"(?:review|check|summarize|list) (?:my |the )?(?:professional )?(?:evidence|skills)", clean):
                tasks.append("evidence")
            elif re.fullmatch(r"(?:review|check|summarize|list) (?:my |the )?(?:resumes?|resume inventory|resume documents)", clean):
                tasks.append("documents")
            elif re.fullmatch(r"(?:review|check|summarize|list) (?:my |the )?(?:recruitment|recruitment status|interviews)", clean):
                tasks.append("recruitment")
            else:
                turn.note = "Try combining job ranking, evidence review, resume inventory or recruitment status."
                return
        if local_ai:
            if not turn.selected_job:
                turn.note = "Choose a job before requesting local AI. Then resend the goal to review the exact evidence scope."
                return
            job_id = turn.selected_job
            search = OpportunitySearch(view="all", show_filtered=True)
            tasks.extend(("ranking", "evidence", "semantic"))
        tasks = list(dict.fromkeys(tasks))
        if job_id:
            job, _ = self.workspace.jobs.identity(str(job_id))
            job_id = job.id
        if len(tasks) < 2:
            turn.note = "Add another review step to this goal."
            return
        turn.plan = WorkflowStart(objective="adaptive_goal", request_id=turn.message.request_id, goal=GoalScope(
            tasks=tasks, search=search, job_id=job_id, career_id=turn.selected_career, local_ai=local_ai,
        ))

    def record(self, identifier, message):
        with self.apps._db() as db:
            self._thread(db, identifier)
            existing = db.execute("SELECT * FROM conversation_turns WHERE id=?", (str(message.request_id),)).fetchone()
            if existing:
                if existing["conversation_id"] != str(identifier):
                    raise TemplateError(409, "This message ID is already in use.")
                turn = self._decode(db, existing)
                if turn.message != message:
                    raise TemplateError(409, "This message ID has different content.")
                return turn
            rows = db.execute("SELECT * FROM conversation_turns WHERE conversation_id=? ORDER BY rowid DESC",
                              (str(identifier),)).fetchall()
            if len(rows) >= 100:
                raise TemplateError(409, "Start a new conversation to continue.")
            recent = [self._decode(db, row) for row in rows]
        turn = self._plan(identifier, message, recent)
        with self.apps._db(write=True) as db:
            latest = db.execute("SELECT id FROM conversation_turns WHERE conversation_id=? ORDER BY rowid DESC LIMIT 1",
                                (str(identifier),)).fetchone()
            if (latest[0] if latest else None) != (rows[0]["id"] if rows else None):
                raise TemplateError(409, "Conversation changed. Refresh it before sending another message.")
            if db.execute("SELECT 1 FROM conversation_turns WHERE id=?", (str(message.request_id),)).fetchone():
                raise TemplateError(409, "This message ID is already in use.")
            self._save(db, identifier, turn)
        return turn

    def attach(self, identifier, turn_id, workflow_id):
        with self.apps._db(write=True) as db:
            turn = self._turn(db, identifier, turn_id)
            if not turn.workflow_id:
                turn.workflow_id, turn.note = UUID(workflow_id), None
                self._save(db, identifier, turn)
        return self.public(turn)

    def failed_start(self, identifier, turn_id, detail):
        with self.apps._db(write=True) as db:
            turn = self._turn(db, identifier, turn_id)
            if not turn.workflow_id:
                turn.note = detail
                self._save(db, identifier, turn)
        return self.public(turn)

    async def launch(self, identifier, turn):
        if turn.external and not turn.selected_application:
            try:
                record = await run_in_threadpool(self.external.import_submission, turn.external)
            except (TemplateError, JobError) as error:
                return await run_in_threadpool(self.failed_start, identifier, turn.message.request_id, str(error))
            with self.apps._db(write=True) as db:
                current = self._turn(db, identifier, turn.message.request_id)
                current.selected_application = UUID(record["id"])
                current.note = "Manual submission recorded. Open Applications to review tracking."
                self._save(db, identifier, current)
            return self.public(current)
        if turn.note == HELP and re.match(r"(?:what|why|how|which|explain|compare|tell me)\b", turn.message.text, re.I):
            return await self.ordinary_reply(identifier, turn)
        if turn.plan is None or turn.workflow_id:
            return self.public(turn)
        try:
            run = self.workflows.start(turn.plan)
        except WorkflowError as error:
            return await run_in_threadpool(self.failed_start, identifier, turn.message.request_id, str(error))
        return await run_in_threadpool(self.attach, identifier, turn.message.request_id, run.id)

    async def ordinary_reply(self, identifier, turn):
        router = self.workflows._approved_router

        def check_policy(*_):
            policy, stopped = self.workflows.store.policy()
            if stopped or policy.mode == "manual" or not policy.routine_autonomy or not policy.allow_model_generation:
                raise WorkflowError(403, "Routine local chat is disabled.")

        try:
            check_policy()
        except WorkflowError:
            return self.public(turn)
        if router is None or router.credentials.configured_model("ollama") is None:
            return self.public(turn)
        with self.apps._db(write=True) as db:
            current = self._turn(db, identifier, turn.message.request_id)
            if current.note != HELP:
                return self.public(current)
            current.note = REPLY_UNAVAILABLE
            self._save(db, identifier, current)
        answer = REPLY_UNAVAILABLE
        try:
            prompt = ("Answer this ordinary question briefly. You have no tools, profile access or current "
                      "external information. Never claim to take actions or know private records. Question: "
                      + json.dumps(current.message.text, ensure_ascii=False))
            async with asyncio.timeout(65):
                reply = await router.generate(prompt, OrdinaryReply, privacy="local", permit=RoutePermit(
                    "ollama", check_policy, lambda event, ok, _: self.workflows.store.append_event(
                        AuditEvent(event="provider_checked" if event == "check" else "provider_result",
                                   provider="ollama", provider_ok=ok)),
                ))
            check_policy()
            if not _PRIVATE_TEXT.search(reply.answer):
                answer = reply.answer
        except (ProviderError, RoutingPaused, TimeoutError, WorkflowError):
            pass
        return await run_in_threadpool(self.failed_start, identifier, turn.message.request_id, answer)

    def load_turn(self, identifier, turn_id):
        with self.apps._db() as db:
            return self._turn(db, identifier, turn_id)

    def run(self, identifier, turn_id):
        turn = self.load_turn(identifier, turn_id)
        if turn.target_turn:
            turn = self.load_turn(identifier, turn.target_turn)
        if not turn.workflow_id:
            raise TemplateError(404, "No workflow is attached to this message.")
        return turn, str(turn.workflow_id)

    def projection(self, identifier, turn_id):
        turn, workflow = self.run(identifier, turn_id)
        state = self.workflows.store.get(workflow)
        result = {"id": workflow, "status": state.status, "stage": state.stage, "attempts": state.attempts,
                  "completed_stages": state.completed_stages, "intent": turn.intent,
                  "agents": state.plan.delegates if state.plan else [], "tool_calls": state.tool_calls,
                  "activity": [item for item in reversed(self.workflows.store.history())
                               if item.workflow_id == workflow and item.tool][-10:],
                  "issues": [item.code for item in state.errors], "approval": self.workflows.store.approval(workflow),
                  "discovery": state.opportunities, "sources": state.source_outcomes,
                  "goal_steps": state.plan.goal_steps if state.plan else [], "goal_progress": state.goal_progress,
                  "semantic_suggestions": len(state.semantic_result.pairs) if state.goal and state.semantic_result else None}
        policy, stopped = self.workflows.store.policy()
        if state.status == "completed" and policy.allow_workspace_reads and not stopped:
            if state.preparation:
                result["documents"] = self.workflows.preparation.report(state.preparation_targets, state.preparation_progress)
            if state.application:
                record = self.apps.detail(state.application.application_id)
                result["application"] = {key: record[key] for key in ("id", "job_id", "title", "company", "ready", "unanswered", "concerns")}
            if state.career_assessment_id:
                report = self.workflows.career_reviews.get(state.memory_career_id, state.career_assessment_id)
                result["career"] = {key: report[key] for key in ("id", "roles", "counts", "recommendations")}
        return result

    def options(self):
        careers = self.apps.tailoring.configured_careers()
        with self.apps._db() as db:
            applications = [self.apps._summary(*self.apps._application(db, row["id"]))
                            for row in db.execute("SELECT id FROM applications ORDER BY updated DESC LIMIT 30")]
        return {"careers": [{"id": item.id, "name": item.name} for item in careers],
                "applications": [{key: item[key] for key in ("id", "title", "company")} for item in applications],
                "sources": [{"id": item.id, "name": item.company} for item in self.workspace.jobs.sources() if item.enabled]}


def conversation_router(service, authorize):
    router = APIRouter(prefix="/api/conversations", dependencies=[Depends(authorize)])

    @router.get("")
    def index():
        return service.index()

    @router.post("", status_code=201)
    def create():
        return service.create()

    @router.get("/options")
    def options():
        return service.options()

    @router.get("/{identifier}")
    def history(identifier: UUID):
        return service.history(identifier)

    @router.post("/{identifier}/messages", status_code=202)
    async def send(identifier: UUID, message: Message):
        turn = await run_in_threadpool(service.record, identifier, message)
        return await service.launch(identifier, turn)

    @router.get("/{identifier}/turns/{turn_id}")
    def projection(identifier: UUID, turn_id: UUID):
        return service.projection(identifier, turn_id)

    @router.post("/{identifier}/turns/{turn_id}")
    async def control(identifier: UUID, turn_id: UUID, command: Control):
        if command.action == "retry":
            turn = await run_in_threadpool(service.load_turn, identifier, turn_id)
            return await service.launch(identifier, turn)
        _, workflow = await run_in_threadpool(service.run, identifier, turn_id)
        if command.action in {"approve", "reject"}:
            if command.revision is None:
                raise TemplateError(422, "Review the current approval revision first.")
            await run_in_threadpool(service.workflows.decide, workflow,
                                    ApprovalDecision(revision=command.revision, decision=command.action))
        elif command.action == "resume":
            service.workflows.start(workflow)
        else:
            service.workflows.stop(workflow, cancel=command.action == "cancel")
        return await run_in_threadpool(service.projection, identifier, turn_id)

    return router
