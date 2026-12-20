"""Encrypted conversations that reference real supervisor workflows."""

import asyncio
from datetime import UTC, date, datetime, time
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
from backend.conversation_intent import ConversationIntent, interpretation_prompt, named_reviews
from backend.routing import RoutePermit, RoutingPaused
from backend.external_tracking import ExternalImport, public_job_url
from backend.goal_planning import GoalScope, GoalTask
from backend.job_models import DiscoveryScope, JobError, OpportunitySearch
from backend.job_workspace import interpret_search
from backend.memory import _PRIVATE_TEXT
from backend.resume_preparation import PreparationCommand, PreparationScope, interpret_preparation
from backend.resume_templates import TemplateError, TemplateModel
from backend.workflow_store import WorkflowStart

HELP = "Try finding jobs, evaluating a selected job, preparing a resume or application, or asking for career advice."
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
    interpreted_locally: bool = False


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
                "selected_application": turn.selected_application, "interpreted_locally": turn.interpreted_locally}

    def _plan(self, identifier, message, previous, interpreted=None, prior=None, matches=()):
        intent, option = classify(message.text)
        def inherit(field, explicit):
            return explicit or (getattr(previous[0], field) if previous else None)

        turn = Turn(message=message, intent=intent,
                    selected_job=None if message.clear_job else inherit("selected_job", message.job_id),
                    selected_career=inherit("selected_career", message.career_id),
                    selected_application=inherit("selected_application", message.application_id))
        request = {"request_id": message.request_id}
        if not interpreted and re.fullmatch(r"(?:hi|hello|hey|good (?:morning|afternoon|evening))(?: friday)?[.!?]?", message.text.casefold().strip()):
            turn.note = "Hello. I can find jobs, explain how a role fits, prepare document drafts, or help plan your next career step."
            return turn
        if re.fullmatch(r"(?:help|what can you do|how can you help(?: me)?)[.!?]?", message.text.casefold().strip()):
            turn.note = "Ask me to find internships, evaluate a selected job, prepare documents for shortlisted jobs, or suggest skills to work on. You can review final drafts in Resume Studio."
            return turn
        if intent == "onboarding" and not interpreted:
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
        if interpreted and intent != "management":
            try:
                return self._interpreted_plan(identifier, turn, interpreted, prior, matches, previous)
            except (TemplateError, JobError) as error:
                if error.status >= 500:
                    raise
                turn.note = str(error)
            except ValidationError:
                turn.note = "Check your filters or choose a valid job or career profile."
            return turn
        clauses = goal_clauses(message.text)
        if len(clauses) == 2 and intent == "discovery" and re.search(r"\b(?:and rank|and score)\b", message.text, re.I):
            clauses = [" ".join(clauses)]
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
                text = re.sub(r"\b(?:and (?:rank|score)|the \d+ best|the best|for my profile)\b", "", message.text, flags=re.I)
                search = interpret_search(re.sub(r"^(?:please )?discover\s+", "", text, flags=re.I))
                turn.plan = WorkflowStart(objective="discover_opportunities", discovery=DiscoveryScope(
                    search=search, source_ids=message.source_ids, career_id=turn.selected_career,
                    limit=self._result_limit(message.text, 20)), **request)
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

    @staticmethod
    def _result_limit(text, default):
        count = re.search(r"\b(?:top\s+|the\s+)([1-9]\d?)(?:\s+best)?\b", text, re.I)
        return min(int(count[1]), 20) if count else default

    def _interpreted_plan(self, identifier, turn, choice, prior, matches, previous):
        action = choice.action
        reviews = choice.reviews
        if (action == "career" and re.search(r"\bevidence\b", turn.message.text, re.I)
                and re.search(r"\b(?:inventory|take stock|overview|summarize|list)\b", turn.message.text, re.I)
                and not re.search(r"\b(?:advice|recommend|improve|strategy)\b", turn.message.text, re.I)):
            action, reviews = "review", ["evidence"]
        if action == "chat":
            turn.intent = "clarification"
            answer = (choice.answer or "").strip()
            turn.note = answer if answer and not _PRIVATE_TEXT.search(answer) and not re.search(r"https?://", answer) else HELP
            return turn
        if action == "handoff":
            turn.note = "Open the relevant workspace to review this action and authorize it there."
            return turn
        if action == "onboarding":
            turn.intent = "onboarding"
            turn.note = "Open Settings → General → Guided onboarding to review your saved details and evidence."
            return turn
        if action == "workflow":
            turn.intent = "management"
            target = next((item for item in previous if item.workflow_id), None)
            if target:
                turn.target_turn = target.message.request_id
                turn.action = choice.workflow_action if choice.workflow_action in ("pause", "resume", "cancel") else None
                turn.note = "Here is the attached workflow. Use its controls to change its state."
            else:
                turn.note = "There is no workflow attached to this conversation yet."
            return turn
        policy, stopped = self.workflows.store.policy()
        if stopped or not policy.allow_workspace_reads:
            turn.note = "Supervisor controls currently block new workspace runs."
            return turn
        request = {"request_id": turn.message.request_id}
        positional_reference = re.search(
            r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th))\b"
            r"|\b(?:result|option|listing|number)\s*#?\d+|#\d+", turn.message.text, re.I,
        )
        if (action in {"evaluate", "draft"} and choice.result_number
                and positional_reference and not turn.message.job_id):
            if choice.result_number > len(matches):
                turn.note = "That position is outside the last displayed results. Choose a job or run another search."
                return turn
            turn.selected_job = matches[choice.result_number - 1].id
        if not turn.selected_career:
            careers = self.apps.tailoring.configured_careers()
            if len(careers) == 1:
                turn.selected_career = careers[0].id
        career_focus = choice.career_focus
        if action in {"evaluate", "draft"} and not turn.selected_job and not choice.prior_search:
            # A position-level action cannot run without a position. Use the applicable career
            # assessment for interview preparation or a general advice request instead.
            if re.search(r"\binterviews?\b", turn.message.text, re.I):
                action, career_focus = "career", "interview"
            elif re.match(r"(?:please\s+)?(?:how|what|which|any)\b", turn.message.text, re.I):
                try:
                    focus = question_focus(turn.message.text)
                    if focus in ("resume", "skills", "assessment"):
                        action, career_focus = "career", focus
                except TemplateError:
                    pass
        if action in {"search", "evaluate", "review"}:
            turn.intent = {"search": "discovery", "evaluate": "evaluation", "review": "goal"}[action]
            job_id = turn.selected_job if action == "evaluate" else None
            if action == "evaluate" and not job_id and not (choice.prior_search and prior):
                turn.note = "Which job should I evaluate? Choose one or refer to a position in the last results."
                return turn
            criteria = choice.search(turn.message.text, prior)
            limit = 1 if job_id else self._result_limit(turn.message.text, choice.limit or 10)
            if job_id:
                job, _ = self.workspace.jobs.identity(str(job_id))
                job_id = job.id
                criteria = OpportunitySearch(view="all", show_filtered=True)
            clauses = re.split(r"\b(?:and|also|alongside|plus|then|as well)\b|;", turn.message.text, flags=re.I)
            compound = len(clauses) > 1
            excluded = {review for part in clauses if re.search(r"\b(?:not|never|without|skip|exclude)\b|don't", part, re.I)
                        for review in named_reviews(part)}
            if action == "review":
                reviews = [*reviews, *named_reviews(turn.message.text)]
            elif compound:
                reviews = [*reviews, *named_reviews(" ".join(clauses[1:]))]
            reviews = [review for review in reviews if review not in excluded]
            if action == "review" or (reviews and compound):
                if turn.message.source_ids:
                    turn.note = "Run the source refresh first, then ask for the combined review."
                    return turn
                tasks = list(dict.fromkeys(reviews))
                if action != "review":
                    tasks = ["catalogue", "ranking", *tasks]
                if not tasks:
                    turn.note = "Which records should I review: your evidence, resumes or recruitment activity?"
                    return turn
                turn.intent = "goal"
                turn.plan = WorkflowStart(objective="adaptive_goal", goal=GoalScope(
                    tasks=tasks, search=criteria, limit=limit, job_id=job_id, career_id=turn.selected_career,
                ), **request)
            else:
                turn.plan = WorkflowStart(objective="discover_opportunities", discovery=DiscoveryScope(
                    search=criteria, limit=limit, job_id=job_id, career_id=turn.selected_career,
                    source_ids=turn.message.source_ids if action == "search" else [],
                ), **request)
        elif action == "draft":
            turn.intent = "documents"
            if choice.view == "shortlisted":
                scope = self.workflows.preparation.command_scope(PreparationCommand(
                    command="Prepare resumes for shortlisted jobs", career_id=turn.selected_career, **request))
            elif turn.selected_job:
                scope = PreparationScope(job_ids=[turn.selected_job], career_id=turn.selected_career)
            else:
                turn.note = "Which job should I prepare documents for? Select one from Opportunities or the last results."
                return turn
            turn.plan = WorkflowStart(objective="prepare_documents", preparation=scope, **request)
        elif action == "application":
            turn.intent = "application"
            if not turn.selected_application:
                turn.note = "Select an existing application so I can check its readiness."
                return turn
            with self.apps._db() as db:
                row, data = self.apps._application(db, turn.selected_application)
            if not turn.message.application_id and turn.selected_job and str(turn.selected_job) != row["job_id"]:
                turn.note = "Select an application for the job you want to review."
                return turn
            turn.selected_career = data.career_id
            turn.plan = WorkflowStart(objective="prepare_application",
                application=ApplicationScope(application_id=row["id"], version=row["version"]), **request)
        elif action == "career":
            turn.intent = "career"
            if not turn.selected_career or not self.apps._career(turn.selected_career):
                turn.note = "Which career profile should I use for this advice? Choose it in the conversation controls."
                return turn
            turn.plan = WorkflowStart(objective="career_intelligence", career_focus=career_focus or "assessment",
                memory_career_id=turn.selected_career, memory_thread_id=identifier, **request)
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

    async def record(self, identifier, message):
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
        prior, matches = self._result_context(recent)
        choice = await self.interpret(message, recent, prior, matches)
        turn = await run_in_threadpool(self._plan, identifier, message, recent, choice, prior, matches)
        turn.interpreted_locally = choice is not None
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
        if turn.plan is None or turn.workflow_id:
            return self.public(turn)
        try:
            run = self.workflows.start(turn.plan)
        except WorkflowError as error:
            return await run_in_threadpool(self.failed_start, identifier, turn.message.request_id, str(error))
        return await run_in_threadpool(self.attach, identifier, turn.message.request_id, run.id)

    def _result_context(self, recent):
        for turn in recent:
            if not turn.plan or not turn.workflow_id:
                continue
            scope = turn.plan.discovery or turn.plan.goal
            if not scope or scope.job_id or (turn.plan.goal and "ranking" not in turn.plan.goal.tasks):
                continue
            state = self.workflows.store.get(str(turn.workflow_id))
            if state.status == "completed" and state.opportunities:
                return scope.search, state.opportunities.matches
        return None, []

    async def interpret(self, message, recent, prior, matches):
        if MANAGEMENT.fullmatch(message.text) or (self.external and message.text.casefold().startswith(
            ("i applied", "i manually applied", "record my application")
        )):
            return None
        router = self.workflows._approved_router

        def check_policy(*_):
            policy, stopped = self.workflows.store.policy()
            if (stopped or policy.mode == "manual" or not policy.routine_autonomy
                    or not policy.allow_model_generation or not policy.allow_workspace_reads):
                raise WorkflowError(403, "Routine local chat is disabled.")

        try:
            check_policy()
        except WorkflowError:
            return None
        if router is None or router.credentials.configured_model("ollama") is None:
            return None
        prefs = router.store.preferences()
        if "ollama" not in prefs.planning:
            return None
        context = {
            "recent": [{"request": item.message.text[:220], "reply": (item.note or "")[:700 if index == 0 else 200]}
                       for index, item in reversed(list(enumerate(recent[:3])))],
            "last_search": prior.model_dump(mode="json") if prior else None,
            "last_results": [{"number": index, "title": (item.title or "")[:90]}
                             for index, item in enumerate(matches, 1)],
            "job_selected": bool(message.job_id or recent and recent[0].selected_job) and not message.clear_job,
        }
        try:
            async with asyncio.timeout(48):
                choice = await router.generate(interpretation_prompt(message.text, context), ConversationIntent, privacy="local", permit=RoutePermit(
                    "ollama", check_policy, lambda event, ok, _: self.workflows.store.append_event(
                        AuditEvent(event="provider_checked" if event == "check" else "provider_result",
                                   provider="ollama", provider_ok=ok)),
                ))
            check_policy()
            return choice
        except (ProviderError, RoutingPaused, TimeoutError, WorkflowError):
            return None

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
            result["summary"] = self._result_summary(result)
        return result

    @staticmethod
    def _result_summary(result):
        summary = []
        if listing := result["discovery"]:
            if not listing.matches:
                summary.append("I found no saved listings that match these filters.")
            elif result["intent"] == "evaluation" and len(listing.matches) == 1:
                summary.append("I evaluated the selected listing against your profile. Here is its estimated fit and eligibility.")
            else:
                summary.append(f"I ranked {listing.total} matching listings from the catalogue. Here are the top {len(listing.matches)}.")
        if documents := result.get("documents"):
            ready = sum(bool(item.get("draft_id")) for item in documents)
            waiting = len(documents) - ready
            outcome = f"I prepared drafts for {ready} of {len(documents)} jobs."
            if waiting:
                outcome += f" {waiting} still need information or a template."
            summary.append(outcome + " Review and approve final documents in Resume Studio.")
        if result.get("application"):
            summary.append("I checked the application against its saved documents, screening answers and eligibility.")
        if result.get("career"):
            summary.append("I reviewed the available career evidence. Here are the recommendations and their reasons.")
        for step in result["goal_progress"]:
            details = step.result.result if step.result else None
            if step.status == "failed":
                summary.append(f"I couldn’t finish the {step.task} check.")
            if details and details.kind == "professional_evidence":
                confirmed = sum(category.confirmed for category in details.categories)
                entries = sum(category.entries for category in details.categories)
                summary.append(f"Your evidence library has {confirmed} confirmed entries out of {entries} reviewed.")
            elif details and details.kind == "document_inventory":
                summary.append(f"Your resume evidence library has {sum(details.by_status.values())} uploaded documents.")
            elif details and details.kind == "recruitment_summary":
                summary.append(f"Recruitment records show {details.matched} matched messages and {details.pending} awaiting review.")
        return " ".join(summary) or None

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
        turn = await service.record(identifier, message)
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
