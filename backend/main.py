import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from typing import Annotated, Literal
from urllib.parse import unquote
from uuid import UUID

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Path as PathParameter, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, field_validator

from backend.ai import CredentialStore, ModelProvider, ProviderError, ProviderSettings
from backend.config import CONFIG_DIR, load_public_branding, validate_deployment
from backend.documents import (
    DocumentCandidate,
    DocumentError,
    DocumentPreview,
    DocumentReviewRequest,
    DocumentStore,
    DocumentSummary,
    DocumentTooLargeError,
    InvalidDocumentError,
    MAX_UPLOAD_BYTES,
)
from backend.knowledge import (
    EvidenceStatus,
    KnowledgeBase,
    KnowledgeCategory,
    KnowledgeEntry,
    KnowledgeEntryInput,
    KnowledgeError,
)
from backend.gemini import GeminiProvider
from backend.job_models import (
    BoardReference, BoardToken, EmployerInput, EmployerUpdate, EmployerView,
    JobError, JobStatus, JobSummary, JobView, ManualJob, RefreshResult, SourceInput, SourceUpdate, SourceView,
)
from backend.jobs import JobDiscovery, JobStore
from backend.gmail import GmailAgent, gmail_router
from backend.interviews import Interviews, calendar_router
from backend.memory import Memory, memory_router
from backend.learning import Learning, Scope as LearningScope, learning_router
from backend.briefings import Briefings, briefing_router
from backend.scheduler import Scheduler, machine_busy, scheduler_router
from backend.scheduled_tasks import alert_titles, handlers as scheduled_handlers
from backend.outreach import Outreach, outreach_router
from backend.job_matching import AuthorizationInput, Eligibility, JobMatch, JobMatching, MatchSettings, RankedMatches, SemanticInput
from backend.job_models import OpportunitySearch
from backend.job_workspace import BulkJobs, JobWorkspace, NaturalSearch, OpportunityDetail, OpportunityPage, SavedSearch, SavedSearchInput, interpret_search
from backend.execution import Approval, ApprovalDecision, AuditEvent, EmergencySwitch, ExecutionPolicy
from backend.onboarding import (
    FinalConfirmation,
    OnboardingError,
    OnboardingState,
    OnboardingStep,
    OnboardingStore,
    ReviewReport,
    ReviewSubmission,
)
from backend.profile import (
    ProfileAlreadyExistsError,
    ProfileCreate,
    ProfileDataError,
    ProfileNotFoundError,
    ProfilePatch,
    ProfileStorageError,
    ProfileStore,
    ProfileView,
    ProfessionalProfile,
    SensitiveProfileUpdate,
    VaultError,
)
from backend.workflow_store import WorkflowError, WorkflowStart, WorkflowState
from backend.workflows import WorkflowEngine
from backend.specialist_tools import ToolRegistry
from backend.providers import GroqProvider, OllamaProvider, OpenRouterProvider
from backend.routing import ModelRouter, ProviderID, ProviderView, RoutingDecision, RoutingPreferences, Usage
from backend.resume_templates import TemplateError, TemplateStore, VersionGuard, _body, resume_name_hint, template_router
from backend.resume_tailoring import (
    CareerConfig, CareerEdit, DeleteVersion, DraftScope, EditDraft, RenderDecision, RenderReview,
    RenderScope, ReviewRequest, StartDraft, TailoringStore, VersionOperation,
)
from backend.cover_letters import LetterEdit
from backend.application_answers import AnswerEdit, AnswerUpdate
from backend.browser_inspection import BrowserHandoff, BrowserSessions, BrowserStart, BrowserTarget
from backend.application_batches import ApplicationBatches, BatchApproval, BatchItem, ManualSubmission
from backend.live_applications import LiveApplications, LiveReview, LiveSubmit
from backend.external_tracking import ExternalImport, ExternalTracking, TrackingMonitor, TrackingUpdate
from backend.applications import ApplicationBatchPlan, ApplicationDocuments, ApplicationRun, ApplicationScope, ApplicationStart, ApplicationUpdate, QuestionEdit
from backend.application_analytics import OutcomeAnalytics, analytics_router
from backend.career_guidance import CareerGuidance, guidance_router
from backend.career_workflows import CareerWorkflows, career_router
from backend.conversations import Conversations, conversation_router
from backend.sessions import CSRF_HEADER, Sessions, dashboard_auth_mode, dashboard_origins, session_router
from backend.resume_preparation import PreparationCommand
from backend.tailoring_policy import PolicyFeedback, PolicyRestore, PolicySave, PolicyScope


class AISettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=160)
    timeout_seconds: int = Field(default=10, strict=True, ge=1, le=30)
    api_key: SecretStr | None = None

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, key: SecretStr | None) -> SecretStr | None:
        if key is not None:
            value = key.get_secret_value()
            if not 16 <= len(value) <= 512 or any(not 33 <= ord(char) <= 126 for char in value):
                raise ValueError("Enter a valid API key without spaces.")
        return key


class ConnectionTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool


def _reject_untrusted_knowledge_metadata(
    professional: ProfessionalProfile | None, confirmed_fields: list[str]
) -> None:
    if professional is not None and professional.model_fields_set:
        raise HTTPException(
            status_code=422,
            detail="Professional information must be managed through protected knowledge operations.",
        )
    if any(path.partition(".")[0] == "professional" for path in confirmed_fields):
        raise HTTPException(
            status_code=422,
            detail="Professional information must be confirmed through protected operations.",
        )


def create_app(
    config_dir: Path = CONFIG_DIR,
    profile_store: ProfileStore | None = None,
    local_auth_token: str | None = None,
    document_store: DocumentStore | None = None,
    ai_provider: ModelProvider | None = None,
    template_store: TemplateStore | None = None,
) -> FastAPI:
    data_dir = os.environ.get("FRIDAY_DATA_DIR")
    dashboard_origin = os.environ.get("FRIDAY_DASHBOARD_ORIGIN")
    auth_mode = os.environ.get("FRIDAY_AUTH_MODE", "required")
    configured_token = local_auth_token if local_auth_token is not None else os.environ.get("FRIDAY_PROFILE_TOKEN")
    validate_deployment(os.environ.get("FRIDAY_DEPLOYMENT", "local"), origin=dashboard_origin,
                        auth=auth_mode, data_dir=data_dir, bearer=bool(configured_token))
    mode = dashboard_auth_mode(auth_mode, dashboard_origin)
    recovery_mode = os.environ.get("FRIDAY_RECOVERY_MODE") == "1"
    origins = dashboard_origins(dashboard_origin)
    public_branding: dict[str, str] = load_public_branding(config_dir)
    profiles = profile_store or (ProfileStore(Path(data_dir)) if data_dir else ProfileStore())
    documents = document_store or DocumentStore(profiles.data_dir)
    knowledge = KnowledgeBase(profiles, documents)
    jobs = JobStore(profiles.data_dir)
    matching = JobMatching(jobs, profiles, knowledge)
    workspace = JobWorkspace(jobs, matching)
    templates = template_store if template_store is not None else (
        TemplateStore(Path(data_dir)) if data_dir else TemplateStore()
    )
    tailoring = TailoringStore(workspace, knowledge, templates, profiles.data_dir)
    matching.career_preferences = lambda career_id: next(
        (career.preferences for career in tailoring.configured_careers() if career.id == career_id), None
    )
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        warmup = None
        try:
            workflows.store.recover()
            if recovery_mode:
                workflows.emergency(True)
            browsers.recover()
            live_applications.recover()
            batches.recover()
            outreach.recover()
            interviews.recover()
            scheduler.start()
            policy, stopped = workflows.store.policy()
            if policy.allow_model_generation and not stopped and credentials.configured_model("ollama") and not machine_busy():
                async def warm_local():
                    try:
                        model, _, key, _ = credentials.snapshot("ollama")
                        await providers["ollama"].warm_model(model, key)
                    except (ProviderError, VaultError):
                        pass

                warmup = asyncio.create_task(warm_local())
            app.state.ready = True
            yield
        finally:
            app.state.ready = False
            if warmup:
                warmup.cancel()
                await asyncio.gather(warmup, return_exceptions=True)
            await scheduler.close()
            await batches.close()
            await browsers.close()
            await workflows.close()

    app = FastAPI(lifespan=lifespan)
    app.state.ready = False
    app.state.profile_store = profiles
    app.state.document_store = documents
    app.state.knowledge_base = knowledge
    app.state.onboarding_store = OnboardingStore(
        app.state.profile_store, app.state.document_store, app.state.knowledge_base
    )
    providers: dict[str, ModelProvider] = {
        "gemini": ai_provider if ai_provider is not None else GeminiProvider(),
        "groq": GroqProvider(),
        "openrouter": OpenRouterProvider(),
        "ollama": OllamaProvider(),
    }
    credentials = CredentialStore(app.state.profile_store.data_dir)
    router = ModelRouter(providers, credentials, generation_enabled=True, require_approval=True)
    discovery = JobDiscovery(jobs, stopped=lambda: workflows.store.policy()[1])
    specialist_tools = ToolRegistry(profiles, knowledge, documents, jobs, matching=matching)
    workflows = WorkflowEngine(
        profiles.data_dir, tools=specialist_tools, approved_router=router,
        matching=matching, discovery=discovery, workspace=workspace, tailoring=tailoring,
    )
    app.state.job_discovery = discovery
    app.state.model_gateway = router
    app.state.workflows = workflows
    preparation_service = workflows.preparation
    applications = workflows.applications
    analytics = OutcomeAnalytics(applications)
    guidance = CareerGuidance(applications, analytics)
    workflows.analytics = analytics
    workflows.guidance = guidance
    app.state.analytics = analytics
    app.state.guidance = guidance
    memory = Memory(applications, workflows.store.policy)
    learning = Learning(tailoring, workflows.store.policy)
    matching.learning = learning
    workflows.learning = learning
    applications.learning = learning
    app.state.learning = learning
    workflows.memory = memory
    app.state.memory = memory
    browsers = BrowserSessions(applications, workflows.store)
    live_applications = LiveApplications(browsers)
    batches = ApplicationBatches(live_applications)
    app.state.browser_sessions = browsers
    app.state.live_applications = live_applications
    app.state.application_batches = batches
    sessions = Sessions(profiles.data_dir, origins=origins, bearer=configured_token, mode=mode)
    app.state.sessions = sessions
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Document-Filename",
            "X-Document-Category",
            CSRF_HEADER,
        ],
    )

    authorize_sensitive_operation = sessions.authorize

    app.include_router(session_router(sessions))
    app.include_router(template_router(templates, authorize_sensitive_operation))
    app.include_router(memory_router(memory, authorize_sensitive_operation))
    app.include_router(learning_router(learning, authorize_sensitive_operation))
    app.include_router(analytics_router(analytics, authorize_sensitive_operation))
    app.include_router(guidance_router(guidance, authorize_sensitive_operation))
    communications = GmailAgent(applications, stopped=lambda: workflows.store.policy()[1])
    outreach = Outreach(communications, workflows.store.policy)
    interviews = Interviews(applications, workflows.store.policy, communications, outreach.sender)
    career_reviews = CareerWorkflows(guidance, interviews, memory, learning, workflows.store.policy)
    workflows.career_reviews = career_reviews
    app.state.career_reviews = career_reviews
    app.include_router(career_router(career_reviews, workflows, authorize_sensitive_operation))
    external = ExternalTracking(applications, workflows.store)
    app.include_router(conversation_router(Conversations(workflows, external), authorize_sensitive_operation))
    background = scheduled_handlers(discovery, workspace, communications, interviews, outreach, preparation_service, external,
                                    learning=learning, analytics=analytics)
    scheduler = Scheduler(profiles.data_dir, workflows.store.policy, background)
    briefings = Briefings(scheduler, applications, workflows.store, background["alerts"], analytics=analytics, guidance=guidance,
                          career_reviews=career_reviews)
    background["alerts"] = briefings.refresh

    def communication_summary():
        summary = communications.recruitment_summary()
        reminders = outreach.overview()
        if reminders["drafts"] or reminders["due"]:
            summary.update(outreach_drafts=reminders["drafts"], follow_ups_due=reminders["due"])
        if counts := interviews.summary()["calendar_records"]:
            summary["calendar_records"] = counts
        if unread := briefings.unread():
            summary["unread_notifications"] = unread
        return summary

    specialist_tools.register_recruitment(lambda: communications.connection() is not None or outreach.has_activity()
                                         or bool(interviews.summary()["calendar_records"]) or bool(briefings.unread()),
                                         communication_summary)
    app.state.communications = communications
    app.state.outreach = outreach
    app.state.interviews = interviews
    app.state.scheduler = scheduler
    app.state.briefings = briefings
    app.include_router(gmail_router(communications, authorize_sensitive_operation, outreach, interviews))
    app.include_router(outreach_router(outreach, authorize_sensitive_operation))
    app.include_router(calendar_router(interviews, authorize_sensitive_operation))
    app.include_router(scheduler_router(scheduler, authorize_sensitive_operation,
                                       lambda alerts: alert_titles(applications, alerts)))
    app.include_router(briefing_router(briefings, authorize_sensitive_operation))

    @app.middleware("http")
    async def prevent_private_response_caching(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        if request.url.path.startswith("/api/conversations"):
            return JSONResponse(status_code=422, content={"detail": "Check the conversation message and selected context."})
        if request.url.path.startswith("/api/career-workflows"):
            return JSONResponse(status_code=422, content={"detail": "Check the career scope, question, or review fields."})
        if request.url.path.startswith("/api/career-guidance"):
            return JSONResponse(status_code=422, content={"detail": "Check the guidance filters, goal or confirmation."})
        if request.url.path.startswith("/api/analytics"):
            return JSONResponse(status_code=422, content={"detail": "Check the date range and analytics filters."})
        if request.url.path.startswith("/api/learning"):
            return JSONResponse(status_code=422, content={"detail": "Check the learning scope, choice and confirmation."})
        if request.url.path.startswith("/api/memory"):
            return JSONResponse(status_code=422, content={"detail": "Check the memory scope, fields and confirmation."})
        if request.url.path.startswith("/api/scheduler"):
            return JSONResponse(status_code=422, content={"detail": "Check the scheduler frequencies, timezone, limits and quiet hours."})
        if request.url.path.startswith("/api/briefings"):
            return JSONResponse(status_code=422, content={"detail": "Check the notification preferences or action."})
        if request.url.path.startswith("/api/communications"):
            return JSONResponse(status_code=422, content={"detail": "Check the Gmail configuration or review fields."})
        if request.url.path.startswith("/api/workflows"):
            return JSONResponse(status_code=422, content={"detail": "Invalid workflow request."})
        if request.url.path.startswith("/api/jobs"):
            return JSONResponse(status_code=422, content={"detail": "Check the job or source fields."})
        if request.url.path.startswith("/api/templates"):
            return JSONResponse(status_code=422, content={"detail": "Check the template ID and version."})
        if request.url.path.startswith("/api/tailoring"):
            return JSONResponse(status_code=422, content={"detail": "Check the resume draft, profile, or version."})
        if request.url.path.startswith("/api/applications"):
            return JSONResponse(status_code=422, content={"detail": "Check the application fields and version."})
        details = [
            {
                "loc": item.get("loc", ()),
                "msg": item.get("msg", "Invalid request."),
                "type": item.get("type", "value_error"),
            }
            for item in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(ProfileAlreadyExistsError)
    async def profile_exists_handler(
        request: Request, error: ProfileAlreadyExistsError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=409, content={"detail": "A profile already exists."}
        )

    @app.exception_handler(ProfileNotFoundError)
    async def profile_not_found_handler(
        request: Request, error: ProfileNotFoundError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=404, content={"detail": "Profile has not been created."}
        )

    @app.exception_handler(ProfileDataError)
    async def profile_data_error_handler(
        request: Request, error: ProfileDataError
    ) -> JSONResponse:
        del request
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @app.exception_handler(VaultError)
    async def vault_error_handler(
        request: Request, error: VaultError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=503,
            content={
                "detail": (
                    "Vault unavailable. Restore the original key or data backup; "
                    "a new key was not created."
                )
            },
        )

    @app.exception_handler(ProfileStorageError)
    async def profile_storage_error_handler(
        request: Request, error: ProfileStorageError
    ) -> JSONResponse:
        del request, error
        return JSONResponse(
            status_code=500, content={"detail": "Profile storage is unavailable."}
        )

    @app.exception_handler(DocumentError)
    async def document_error_handler(
        request: Request, error: DocumentError
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": error.public_message},
        )

    @app.exception_handler(KnowledgeError)
    async def knowledge_error_handler(
        request: Request, error: KnowledgeError
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": error.public_message},
        )

    @app.exception_handler(OnboardingError)
    async def onboarding_error_handler(
        request: Request, error: OnboardingError
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": str(error)},
        )

    @app.exception_handler(ProviderError)
    async def provider_error_handler(request: Request, error: ProviderError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status,
            content={"code": error.code, "detail": str(error)},
        )

    @app.exception_handler(WorkflowError)
    async def workflow_error_handler(request: Request, error: WorkflowError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    @app.exception_handler(JobError)
    async def job_error_handler(request: Request, error: JobError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    @app.exception_handler(TemplateError)
    async def template_error_handler(request: Request, error: TemplateError) -> JSONResponse:
        content = {"detail": str(error)}
        if error.diagnostic is not None:
            content["issues"] = error.diagnostic
        return JSONResponse(status_code=error.status, content=content)

    preparation = APIRouter(prefix="/api/tailoring", dependencies=[Depends(authorize_sensitive_operation)])

    @preparation.get("")
    def preparation_workspace(draft_offset: int = Query(default=0, ge=0, le=2_000_000_000)):
        return tailoring.bootstrap(draft_offset)

    @preparation.get("/policies/{scope}")
    def tailoring_policy(scope: PolicyScope):
        return tailoring.policies.view(scope)

    @preparation.put("/policies/{scope}")
    async def save_tailoring_policy(scope: PolicyScope, request: Request):
        return await run_in_threadpool(tailoring.policies.save, scope, await _body(request, PolicySave, label="policy"))

    @preparation.post("/policies/{scope}/restore")
    async def restore_tailoring_policy(scope: PolicyScope, request: Request):
        return await run_in_threadpool(tailoring.policies.restore, scope, await _body(request, PolicyRestore, label="policy"))

    @preparation.post("/policies/{scope}/feedback")
    async def propose_tailoring_policy(scope: PolicyScope, request: Request):
        command = await _body(request, PolicyFeedback, label="policy feedback")
        result = await run_in_threadpool(tailoring.policies.propose, scope, command)
        if command.action in {"omit_summary", "keep_summary"}:
            await run_in_threadpool(learning.capture, LearningScope(career_id=None if scope == "global" else scope,
                                    setting="resume_summary", task="resume_tailoring"),
                                    command.action.split("_", 1)[0], "explicit", "policy-summary-feedback")
        return result

    @preparation.post("/careers", status_code=201)
    async def create_career(request: Request):
        return await run_in_threadpool(tailoring.save_career, await _body(request, CareerConfig))

    @preparation.put("/careers/{career_id}")
    async def edit_career(career_id: UUID, request: Request):
        edit = await _body(request, CareerEdit)
        config = CareerConfig.model_validate(edit.model_dump(exclude={"expected_version"}))
        return await run_in_threadpool(tailoring.save_career, config, career_id, edit.expected_version)

    @preparation.post("/drafts", status_code=201)
    async def create_resume_draft(request: Request):
        return await run_in_threadpool(tailoring.create, await _body(request, StartDraft))

    @preparation.get("/drafts/{draft_id}")
    def resume_detail(draft_id: UUID, version: int | None = Query(default=None, ge=1, le=2_000_000_000),
                      against: int | None = Query(default=None, ge=1, le=2_000_000_000)):
        return tailoring.detail(draft_id, version, against)

    @preparation.put("/drafts/{draft_id}")
    async def edit_resume_draft(draft_id: UUID, request: Request):
        result = await run_in_threadpool(tailoring.edit, draft_id, await _body(request, EditDraft))
        await run_in_threadpool(learning.resume_signal, draft_id, result["version"], "resume_edit")
        return result

    @preparation.post("/drafts/{draft_id}/regenerate")
    async def regenerate_resume(draft_id: UUID, request: Request):
        return await run_in_threadpool(tailoring.regenerate, draft_id, await _body(request, VersionGuard))

    @preparation.post("/drafts/{draft_id}/duplicate", status_code=201)
    async def duplicate_resume(draft_id: UUID, request: Request):
        return await run_in_threadpool(tailoring.copy_version, draft_id, await _body(request, VersionOperation), duplicate=True)

    @preparation.post("/drafts/{draft_id}/restore")
    async def restore_resume(draft_id: UUID, request: Request):
        return await run_in_threadpool(tailoring.copy_version, draft_id, await _body(request, VersionOperation), duplicate=False)

    @preparation.post("/drafts/{draft_id}/delete-version")
    async def delete_resume_version(draft_id: UUID, request: Request):
        return await run_in_threadpool(tailoring.delete_version, draft_id, await _body(request, DeleteVersion))

    @preparation.get("/drafts/{draft_id}/preview")
    def resume_preview(draft_id: UUID, version: int = Query(ge=1, le=2_000_000_000)):
        return tailoring.preview(draft_id, version)

    @preparation.post("/drafts/{draft_id}/render")
    async def render_resume(draft_id: UUID, request: Request):
        return await run_in_threadpool(tailoring.render, draft_id, await _body(request, VersionGuard))

    @preparation.post("/drafts/{draft_id}/render/approve")
    async def approve_render(draft_id: UUID, request: Request):
        command = await _body(request, RenderScope)
        result = await run_in_threadpool(tailoring.approve_render, draft_id, command)
        await run_in_threadpool(learning.resume_signal, draft_id, command.expected_version, "resume_approval")
        return result

    @preparation.post("/render-review")
    async def review_rendered_resumes(request: Request):
        command = await _body(request, RenderReview)
        result = await run_in_threadpool(tailoring.review_renders, command)
        for draft in command.drafts:
            await run_in_threadpool(learning.resume_signal, draft.draft_id, draft.version,
                                    "resume_approval" if command.decision == "approve" else "resume_rejection")
        return result

    @preparation.get("/drafts/{draft_id}/comparison-pdf")
    def resume_comparison_pdf(draft_id: UUID, version: int = Query(ge=1, le=2_000_000_000), original: bool = False):
        return Response(tailoring.comparison_pdf(draft_id, version, original=original), media_type="application/pdf",
                        headers={"X-Content-Type-Options": "nosniff"})

    @preparation.get("/approved-documents/{job_id}/{draft_id}/{version}/{render_id}")
    def approved_resume(job_id: UUID, draft_id: UUID, version: Annotated[int, PathParameter(ge=1, le=2_000_000_000)],
                        render_id: UUID):
        scope = RenderDecision(draft_id=draft_id, version=version, render_id=render_id)
        return Response(tailoring.approved_document(job_id, scope), media_type="application/pdf",
                        headers={"Content-Disposition": 'attachment; filename="approved-resume.pdf"',
                                 "X-Content-Type-Options": "nosniff"})

    @preparation.get("/drafts/{draft_id}/letter")
    def cover_letter(draft_id: UUID):
        return preparation_service.letters.detail(draft_id)

    @preparation.put("/drafts/{draft_id}/letter")
    async def edit_cover_letter(draft_id: UUID, request: Request):
        return await run_in_threadpool(preparation_service.letters.edit, draft_id, await _body(request, LetterEdit))

    @preparation.post("/drafts/{draft_id}/letter/regenerate")
    async def regenerate_cover_letter(draft_id: UUID, request: Request):
        return await run_in_threadpool(preparation_service.letters.edit, draft_id,
                                       await _body(request, VersionGuard), regenerate=True)

    @preparation.post("/drafts/{draft_id}/letter/render")
    async def render_cover_letter(draft_id: UUID, request: Request):
        return await run_in_threadpool(preparation_service.letters.render, draft_id, await _body(request, VersionGuard))

    @preparation.post("/letter-review")
    async def review_cover_letters(request: Request):
        return await run_in_threadpool(preparation_service.letters.review, await _body(request, RenderReview))

    @preparation.get("/drafts/{draft_id}/letter/{render_id}")
    def cover_letter_pdf(draft_id: UUID, render_id: UUID, version: int = Query(ge=1, le=2_000_000_000)):
        return Response(preparation_service.letters.file(RenderDecision(draft_id=draft_id, version=version, render_id=render_id)),
                        media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"})

    @preparation.get("/approved-cover-letters/{job_id}/{draft_id}/{version}/{render_id}")
    def approved_cover_letter(job_id: UUID, draft_id: UUID, version: Annotated[int, PathParameter(ge=1, le=2_000_000_000)],
                              render_id: UUID):
        scope = RenderDecision(draft_id=draft_id, version=version, render_id=render_id)
        return Response(preparation_service.letters.file(scope, approved_job=job_id), media_type="application/pdf",
                        headers={"Content-Disposition": 'attachment; filename="approved-cover-letter.pdf"',
                                 "X-Content-Type-Options": "nosniff"})

    @preparation.get("/drafts/{draft_id}/renders/{render_id}/{kind}")
    def resume_file(draft_id: UUID, render_id: UUID, kind: Literal["pdf", "tex"],
                    version: int = Query(ge=1, le=2_000_000_000)):
        return Response(tailoring.render_file(draft_id, version, render_id, kind),
                        media_type="application/pdf" if kind == "pdf" else "text/plain",
                        headers={"Content-Disposition": f'attachment; filename="resume-v{version}.{kind}"',
                                 "X-Content-Type-Options": "nosniff"})

    @preparation.post("/review")
    async def review_resumes(request: Request):
        command = await _body(request, ReviewRequest)
        result = await run_in_threadpool(tailoring.review, command)
        for row in result:
            await run_in_threadpool(learning.resume_signal, row["id"], row["version"],
                                    "resume_approval" if command.decision == "approve" else "resume_rejection")
        return result

    @preparation.get("/drafts/{draft_id}/rewrite-input")
    def review_rewrite_input(
        draft_id: UUID, version: int = Query(ge=1, le=2_000_000_000),
        digest: str | None = Query(default=None, pattern=r"^[a-f0-9]{64}$"),
    ):
        inputs = tailoring.rewrite_input(DraftScope(draft_id=draft_id, version=version))
        if digest and digest != inputs.digest():
            raise TemplateError(409, "The rewrite inputs changed.")
        return inputs

    @preparation.post("/drafts/{draft_id}/rewrite/{workflow_id}")
    def apply_resume_rewrite(draft_id: UUID, workflow_id: UUID):
        state = workflows.store.get(str(workflow_id))
        if (state.objective != "resume_rewrite" or state.status != "completed" or state.resume is None
                or state.resume.draft_id != draft_id or not state.input_digest or state.rewrite_result is None):
            raise TemplateError(409, "Complete the local rewrite for this draft first.")
        return tailoring.apply_rewrite(state.resume, state.input_digest, state.rewrite_result)

    app.include_router(preparation)

    application = APIRouter(prefix="/api/applications", dependencies=[Depends(authorize_sensitive_operation)])

    @application.get("")
    def application_workspace(offset: int = Query(default=0, ge=0, le=2_000_000_000)):
        view = applications.workspace_view(offset)
        upcoming = interviews.upcoming([item["id"] for item in view["applications"]])
        for item in view["applications"]:
            item["upcoming"] = upcoming.get(item["id"])
        return view

    @application.post("", status_code=201)
    async def create_application(request: Request):
        return await run_in_threadpool(applications.create, await _body(request, ApplicationStart, label="application"))

    @application.post("/external", status_code=201)
    async def import_external_application(request: Request):
        return await run_in_threadpool(external.import_submission, await _body(request, ExternalImport, label="external application"))

    @application.get("/{application_id}/external")
    def external_application(application_id: UUID):
        return external.view(application_id)

    @application.post("/{application_id}/external/status")
    async def update_external_status(application_id: UUID, request: Request):
        return await run_in_threadpool(external.update, application_id,
                                       await _body(request, TrackingUpdate, label="external status"))

    @application.put("/{application_id}/external/monitor")
    async def update_external_monitor(application_id: UUID, request: Request):
        return await run_in_threadpool(external.monitor, application_id,
                                       await _body(request, TrackingMonitor, label="external monitoring"))

    @application.get("/review")
    def application_review_queue(offset: int = Query(default=0, ge=0, le=2_000_000_000)):
        return applications.review_queue(offset)

    @application.post("/preparation-batch", status_code=202)
    async def prepare_application_batch(command: ApplicationBatchPlan):
        policy, stopped = workflows.store.policy()
        if stopped or not policy.allow_workspace_reads:
            raise WorkflowError(403, "Supervisor controls currently block application preparation.")
        scopes, issues = await run_in_threadpool(applications.intake_batch, command)
        if not scopes:
            return {"workflow": None, "issues": issues}
        state = workflows.start(WorkflowStart(objective="prepare_application", request_id=command.request_id,
                                              application_batch=scopes))
        return {"workflow": state, "issues": issues}

    @application.get("/{application_id}/timeline")
    def application_timeline(application_id: UUID):
        return applications.timeline(application_id)

    @application.get("/answers")
    def answer_bank():
        return applications.answer_bank()

    @application.post("/answers", status_code=201)
    async def add_answer(request: Request):
        return await run_in_threadpool(applications.save_answer, await _body(request, AnswerEdit, label="answer"))

    @application.get("/answers/{answer_id}")
    def answer_history(answer_id: UUID):
        return applications.answer_bank(answer_id)

    @application.put("/answers/{answer_id}")
    async def edit_answer(answer_id: UUID, request: Request):
        return await run_in_threadpool(applications.save_answer, await _body(request, AnswerUpdate, label="answer"), answer_id)

    @application.post("/answers/{answer_id}/confirmation")
    async def confirm_answer(answer_id: UUID, request: Request, confirmed: bool = True):
        return await run_in_threadpool(applications.confirm_answer, answer_id, await _body(request, VersionGuard, label="answer"),
                                       confirmed=confirmed)

    @application.get("/batches")
    def list_application_batches():
        return batches.index()

    @application.post("/batches", status_code=201)
    def create_application_batch():
        return batches.create()

    @application.get("/batches/{batch_id}")
    def application_batch(batch_id: UUID):
        return batches.status(batch_id)

    @application.post("/batches/{batch_id}/items")
    async def add_application_batch_item(batch_id: UUID, request: Request):
        return batches.add(batch_id, await _body(request, BatchItem, label="batch item"))

    @application.get("/batches/{batch_id}/items/{application_id}")
    def application_batch_item(batch_id: UUID, application_id: UUID):
        return batches.item(batch_id, application_id)

    @application.delete("/batches/{batch_id}/items/{application_id}")
    async def cancel_application_batch_item(batch_id: UUID, application_id: UUID):
        return batches.cancel_item(batch_id, application_id)

    @application.post("/batches/{batch_id}/items/{application_id}/manual-submission")
    async def record_manual_batch_submission(batch_id: UUID, application_id: UUID, request: Request):
        command = await _body(request, ManualSubmission, label="manual submission")
        return batches.record_manual_submission(batch_id, application_id, command)

    @application.post("/batches/{batch_id}/authorize")
    async def authorize_application_batch(batch_id: UUID, request: Request):
        return batches.authorize(batch_id, await _body(request, BatchApproval, label="batch authorization"))

    @application.post("/batches/{batch_id}/start")
    async def start_application_batch(batch_id: UUID):
        return batches.start(batch_id)

    @application.post("/batches/{batch_id}/pause")
    async def pause_application_batch(batch_id: UUID):
        return batches.stop(batch_id)

    @application.post("/batches/{batch_id}/cancel")
    async def cancel_application_batch(batch_id: UUID):
        return batches.stop(batch_id, cancel=True)

    @application.get("/{application_id}")
    def application_detail(application_id: UUID, options: bool = False):
        detail = applications.detail(application_id, options=options)
        try:
            detail["external"] = external.view(application_id)
        except TemplateError as error:
            if error.status != 404:
                raise
        return detail

    @application.put("/{application_id}")
    async def edit_application(application_id: UUID, request: Request):
        return await run_in_threadpool(applications.settings, application_id, await _body(request, ApplicationUpdate, label="application"))

    @application.post("/{application_id}/questions")
    async def add_application_question(application_id: UUID, request: Request):
        return await run_in_threadpool(applications.question, application_id, await _body(request, QuestionEdit, label="question"))

    @application.put("/{application_id}/questions/{question_id}")
    async def edit_application_question(application_id: UUID, question_id: UUID, request: Request):
        return await run_in_threadpool(applications.question, application_id, await _body(request, QuestionEdit, label="question"), question_id)

    @application.put("/{application_id}/documents")
    async def attach_application_documents(application_id: UUID, request: Request):
        return await run_in_threadpool(applications.set_documents, application_id,
                                       await _body(request, ApplicationDocuments, label="document"))

    @application.post("/{application_id}/prepare", status_code=202)
    async def start_application_preparation(application_id: UUID, request: Request):
        command = await _body(request, ApplicationRun, label="application")
        scope = ApplicationScope(application_id=application_id, version=command.expected_version)
        return workflows.start(WorkflowStart(objective="prepare_application", request_id=command.request_id, application=scope))

    @application.get("/{application_id}/browser")
    async def inspect_browser(application_id: UUID):
        return browsers.inspect(application_id)

    @application.post("/{application_id}/browser", status_code=202)
    async def start_browser(application_id: UUID, request: Request):
        return browsers.start(application_id, await _body(request, BrowserStart, label="browser inspection"))

    @application.delete("/{application_id}/browser/{session_id}")
    async def cancel_browser(application_id: UUID, session_id: UUID):
        result = await browsers.cancel(application_id, session_id)
        live_applications.cancel(application_id)
        return result

    @application.post("/{application_id}/browser/{session_id}/fill")
    async def fill_browser(application_id: UUID, session_id: UUID, request: Request):
        command = await _body(request, BrowserTarget, label="filled preview")
        return await browsers.fill(application_id, session_id, command)

    @application.post("/{application_id}/browser/manual")
    async def takeover_browser(application_id: UUID, request: Request):
        command = await _body(request, BrowserHandoff, label="browser handoff")
        return await browsers.takeover(application_id, command)

    @application.get("/{application_id}/execution")
    async def application_execution(application_id: UUID):
        return live_applications.status(application_id)

    @application.post("/{application_id}/execution/review")
    async def review_application_execution(application_id: UUID, request: Request):
        command = await _body(request, LiveReview, label="submission review")
        return await live_applications.stage(application_id, command)

    @application.post("/{application_id}/execution")
    async def submit_application_execution(application_id: UUID, request: Request):
        command = await _body(request, LiveSubmit, label="submission authorization")
        return await live_applications.submit(application_id, command)

    @application.delete("/{application_id}/execution")
    async def cancel_application_execution(application_id: UUID):
        return live_applications.cancel(application_id)

    app.include_router(application)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/ready")
    def readiness(request: Request) -> dict[str, str]:
        if not request.app.state.ready:
            raise HTTPException(503, "Workspace is not ready.")
        return {"status": "ready"}

    @app.get("/api/branding")
    def branding() -> dict[str, str]:
        return dict(public_branding)

    @app.post("/api/profile", response_model=ProfileView, status_code=201, dependencies=[Depends(authorize_sensitive_operation)])
    def create_profile(payload: ProfileCreate) -> ProfileView:
        _reject_untrusted_knowledge_metadata(
            payload.professional, payload.confirmed_fields
        )
        return app.state.profile_store.create_profile(payload)

    @app.get("/api/profile", response_model=ProfileView, dependencies=[Depends(authorize_sensitive_operation)])
    def get_profile() -> ProfileView:
        profile = app.state.profile_store.get_profile()
        if profile is None:
            raise ProfileNotFoundError()
        return profile

    @app.patch("/api/profile", response_model=ProfileView, dependencies=[Depends(authorize_sensitive_operation)])
    def update_profile(payload: ProfilePatch) -> ProfileView:
        _reject_untrusted_knowledge_metadata(
            payload.professional, payload.confirmed_fields
        )
        return app.state.profile_store.update_profile(payload)

    @app.get(
        "/api/knowledge",
        response_model=list[KnowledgeEntry],
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def list_knowledge(
        category: KnowledgeCategory | None = None,
        query: str | None = None,
        evidence_status: EvidenceStatus | None = None,
        confirmed: bool | None = None,
    ) -> list[KnowledgeEntry]:
        return app.state.knowledge_base.retrieve(
            category=category,
            query=query,
            evidence_status=evidence_status,
            confirmed=confirmed,
        )

    @app.get(
        "/api/knowledge/retrieve",
        response_model=list[KnowledgeEntry],
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def retrieve_knowledge_for_agent(
        query: str,
        category: KnowledgeCategory | None = None,
    ) -> list[KnowledgeEntry]:
        return app.state.knowledge_base.retrieve_for_agent(
            query, category=category
        )

    @app.post(
        "/api/knowledge",
        response_model=KnowledgeEntry,
        status_code=201,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def add_knowledge(payload: KnowledgeEntryInput) -> KnowledgeEntry:
        return app.state.knowledge_base.add(payload)

    @app.patch(
        "/api/knowledge/{entry_id}",
        response_model=KnowledgeEntry,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def update_knowledge(
        entry_id: str, payload: KnowledgeEntryInput
    ) -> KnowledgeEntry:
        return app.state.knowledge_base.update(entry_id, payload)

    @app.delete(
        "/api/knowledge/{entry_id}",
        status_code=204,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def delete_knowledge(entry_id: str, confirm: bool = False) -> Response:
        app.state.knowledge_base.delete(entry_id, confirmed=confirm)
        return Response(status_code=204)

    @app.put(
        "/api/profile/sensitive",
        response_model=ProfileView,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def update_sensitive_profile(payload: SensitiveProfileUpdate) -> ProfileView:
        return app.state.profile_store.update_sensitive(
            payload, authorized=True
        )

    @app.delete(
        "/api/profile",
        status_code=204,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def delete_profile(
        confirm: bool = False,
    ) -> Response:
        if not confirm:
            raise HTTPException(
                status_code=400,
                detail="Set confirm=true to permanently delete the profile.",
            )
        app.state.profile_store.delete_profile(authorized=True, confirmed=True)
        return Response(status_code=204)

    @app.post(
        "/api/documents",
        response_model=DocumentSummary,
        status_code=201,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    async def upload_document(
        request: Request,
        filename: Annotated[str, Header(alias="X-Document-Filename")],
        category: Annotated[str, Header(alias="X-Document-Category")] = "other",
    ) -> DocumentSummary:
        try:
            decoded_filename = unquote(filename, encoding="utf-8", errors="strict")
        except UnicodeDecodeError as error:
            raise InvalidDocumentError() from error
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared_length = int(content_length)
            except ValueError as error:
                raise InvalidDocumentError() from error
            if declared_length < 0:
                raise InvalidDocumentError()
            if declared_length > MAX_UPLOAD_BYTES:
                raise DocumentTooLargeError()
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_UPLOAD_BYTES:
                raise DocumentTooLargeError()
            content.extend(chunk)
        return await run_in_threadpool(app.state.document_store.upload, decoded_filename, category, bytes(content))

    @app.get(
        "/api/documents",
        response_model=list[DocumentSummary],
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def list_documents() -> list[DocumentSummary]:
        return app.state.document_store.list_documents()

    @app.get(
        "/api/documents/{document_id}/preview",
        response_model=DocumentPreview,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def preview_document(document_id: str) -> DocumentPreview:
        return app.state.document_store.preview(document_id)

    @app.get(
        "/api/documents/{document_id}/candidates",
        response_model=list[DocumentCandidate],
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def list_document_candidates(document_id: str) -> list[DocumentCandidate]:
        return app.state.document_store.list_candidates(document_id)

    @app.patch(
        "/api/documents/{document_id}/candidates/{candidate_id}",
        response_model=DocumentCandidate,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def review_document_candidate(
        document_id: str,
        candidate_id: str,
        payload: DocumentReviewRequest,
    ) -> DocumentCandidate:
        return app.state.document_store.review_candidate(
            document_id,
            candidate_id,
            payload.decision,
            profile_store=app.state.profile_store,
            authorized=True,
        )

    @app.delete(
        "/api/documents/{document_id}",
        status_code=204,
        dependencies=[Depends(authorize_sensitive_operation)],
    )
    def delete_document(document_id: str) -> Response:
        app.state.document_store.delete(document_id)
        app.state.knowledge_base.remove_document_evidence(document_id)
        return Response(status_code=204)

    onboarding = APIRouter(
        prefix="/api/onboarding", dependencies=[Depends(authorize_sensitive_operation)]
    )

    @onboarding.get("/state", response_model=OnboardingState)
    def onboarding_state() -> OnboardingState:
        return app.state.onboarding_store.get_state()

    @onboarding.post("/step", response_model=OnboardingState)
    def onboarding_set_step(step: OnboardingStep = Body(...)) -> OnboardingState:
        return app.state.onboarding_store.update_step(step)

    @onboarding.post("/complete-step", response_model=OnboardingState)
    def onboarding_complete_step(step: OnboardingStep = Body(...)) -> OnboardingState:
        return app.state.onboarding_store.complete_step(step)

    @onboarding.post("/skip", response_model=OnboardingState)
    def onboarding_skip_fields(fields: Annotated[list[str], Body(max_length=32)]) -> OnboardingState:
        return app.state.onboarding_store.skip_fields(fields)

    @onboarding.post("/finalize", response_model=OnboardingState)
    def onboarding_finalize(confirmation: FinalConfirmation) -> OnboardingState:
        return app.state.onboarding_store.finalize()

    @onboarding.post("/reopen", response_model=OnboardingState)
    def onboarding_reopen() -> OnboardingState:
        return app.state.onboarding_store.reopen()

    @onboarding.get("/review", response_model=ReviewReport)
    def onboarding_review() -> ReviewReport:
        return app.state.onboarding_store.get_review()

    @onboarding.get("/editor")
    def onboarding_editor() -> dict:
        default = next((item for item in templates.list() if item.is_default and item.locked), None)
        name = resume_name_hint(templates.get(default.id).snapshot) if default else None
        careers = tailoring.configured_careers()
        return app.state.onboarding_store.review_editor(
            name,
            careers[0].preferences if len(careers) == 1 else None,
        )

    @onboarding.post("/editor", response_model=OnboardingState)
    def onboarding_submit_review(review: ReviewSubmission) -> OnboardingState:
        return app.state.onboarding_store.submit_review(review)

    app.include_router(onboarding)

    ai = APIRouter(prefix="/api/ai", dependencies=[Depends(authorize_sensitive_operation)])

    @ai.get("/providers")
    def provider_status() -> list[ProviderView]:
        return [router.view(provider) for provider in providers.values()]

    @ai.get("/routing")
    def routing_preferences() -> RoutingPreferences:
        return router.store.preferences()

    @ai.put("/routing", status_code=204)
    def save_routing_preferences(preferences: RoutingPreferences) -> Response:
        router.store.save_preferences(preferences)
        return Response(status_code=204)

    @ai.get("/usage")
    def routing_usage() -> list[Usage]:
        return router.store.usage(providers)

    @ai.get("/routing/decisions")
    def routing_decisions() -> list[RoutingDecision]:
        return router.store.decisions()

    @ai.get("/settings", response_model=ProviderSettings)
    def ai_settings(provider: ProviderID = "gemini") -> ProviderSettings:
        return credentials.settings(providers[provider])

    @ai.put("/settings", status_code=204)
    def save_ai_settings(payload: AISettingsUpdate, provider: ProviderID = "gemini") -> Response:
        credentials.save(providers[provider], payload.model, payload.timeout_seconds, payload.api_key)
        return Response(status_code=204)

    @ai.delete("/key", status_code=204)
    def remove_ai_key(provider: ProviderID = "gemini") -> Response:
        credentials.remove_key(provider)
        return Response(status_code=204)

    @ai.put("/gemini-free-tier", status_code=204)
    def confirm_gemini_free_tier(payload: ConnectionTest) -> Response:
        router.store.confirm_gemini(payload.confirmed)
        return Response(status_code=204)

    @ai.post("/test", status_code=204)
    async def test_ai_connection(payload: ConnectionTest, provider: ProviderID = "gemini") -> Response:
        if not payload.confirmed:
            raise HTTPException(status_code=422, detail="Confirm the connection test first.")
        if workflows.store.policy()[1]:
            raise WorkflowError(409, "Emergency stop is engaged.")
        workflows.store.append_event(AuditEvent(event="provider_check_started", provider=provider))
        ok = False
        try:
            await router.check(providers[provider])
            ok = True
        finally:
            workflows.store.append_event(AuditEvent(event="provider_checked", provider=provider, provider_ok=ok))
        return Response(status_code=204)

    app.include_router(ai)

    workflow = APIRouter(
        prefix="/api/workflows", dependencies=[Depends(authorize_sensitive_operation)]
    )

    @workflow.post("/local-worker/{capability}/{job_id}/{request_id}")
    async def dispatch_local_worker(capability: Literal["browser", "inference"], job_id: UUID,
                                    request_id: UUID, request: Request):
        presented = request.headers.get("Authorization", "")
        if (os.environ.get("FRIDAY_WORKER_AUTOMATION") != "1" or not configured_token
                or not request.client or request.client.host not in ("127.0.0.1", "::1")
                or request.headers.get("Origin") or request.headers.get("Sec-Fetch-Site")
                or request.url.hostname not in ("127.0.0.1", "::1", "localhost")
                or not compare_digest(presented.encode(), f"Bearer {configured_token}".encode())):
            raise HTTPException(403, "Local worker automation is unavailable.")
        policy, stopped = workflows.store.policy()
        if stopped or not policy.allow_workspace_reads:
            return {"status": "paused"}
        if machine_busy():
            return {"status": "busy"}
        if capability == "browser":
            return {"status": batches.dispatch_job(job_id)}
        if not credentials.configured_model("ollama"):
            return {"status": "configure_local_model"}
        if not policy.allow_model_generation:
            return {"status": "paused"}
        try:
            matching.semantic_input(str(job_id))
        except JobError as error:
            if error.status in (404, 409):
                return {"status": "needs_job_evidence"}
            raise
        try:
            state = workflows.start(WorkflowStart(objective="job_semantics", request_id=request_id,
                                                  job_id=job_id, model_provider="ollama"))
            if state.status == "interrupted":
                approval = workflows.store.approval(state.id)
                before_dispatch = not state.errors or state.errors[-1].code == "routing_paused"
                if approval and approval.status == "approved" and before_dispatch:
                    state = workflows.start(state.id)
                else:
                    return {"status": "paused"}
        except WorkflowError as error:
            if error.status == 409:
                return {"status": "busy"}
            raise
        status = {"completed": "succeeded", "awaiting_approval": "needs_review"}.get(state.status, state.status)
        if any(issue.code == "delivery_uncertain" for issue in state.errors):
            status = "uncertain"
        return {"status": status}

    @workflow.get("/control")
    def execution_control() -> dict:
        policy, stopped = workflows.store.policy()
        return {"policy": policy, "emergency_stop": stopped}

    @workflow.put("/control", status_code=204)
    def update_execution_policy(policy: ExecutionPolicy) -> Response:
        workflows.store.set_policy(policy)
        return Response(status_code=204)

    @workflow.post("/emergency", status_code=204)
    async def emergency_stop(payload: EmergencySwitch) -> Response:
        if recovery_mode and not payload.engaged:
            raise WorkflowError(409, "Complete backup reconciliation and restart without recovery mode before releasing the stop.")
        workflows.emergency(payload.engaged)
        return Response(status_code=204)

    @workflow.get("/approvals")
    def workflow_approvals() -> list[Approval]:
        return workflows.store.approvals()

    @workflow.get("/history")
    def execution_history(workflow_id: UUID | None = None) -> list[AuditEvent]:
        return workflows.store.history(str(workflow_id) if workflow_id else None)

    @workflow.get("")
    async def list_workflows() -> list[WorkflowState]:
        return workflows.store.recent()

    @workflow.post("/prepare", status_code=202)
    async def start_preparation(request: Request):
        command = await _body(request, PreparationCommand)
        scope = await run_in_threadpool(preparation_service.command_scope, command)
        return workflows.start(WorkflowStart(objective="prepare_documents", request_id=command.request_id, preparation=scope))

    @workflow.get("/{workflow_id}/preparation")
    def preparation_report(workflow_id: UUID):
        state = workflows.store.get(str(workflow_id))
        if state.preparation is None:
            raise WorkflowError(404, "Preparation queue not found.")
        return {"status": state.status, "jobs": preparation_service.report(state.preparation_targets, state.preparation_progress)}

    @workflow.post("", status_code=202)
    async def start_workflow(payload: WorkflowStart) -> WorkflowState:
        if payload.goal and payload.goal.career_id and not applications._career(payload.goal.career_id):
            raise WorkflowError(404, "Career profile not found.")
        if payload.memory_career_id and not applications._career(payload.memory_career_id):
            raise TemplateError(404, "Career profile not found.")
        if payload.discovery and payload.discovery.career_id and not applications._career(payload.discovery.career_id):
            raise JobError(404, "Career profile not found.")
        local_specialist = not any((payload.values, payload.model_provider, payload.resume, payload.preparation,
                                   payload.application, payload.discovery, payload.job_id))
        explicit_pause = "pause_after_plan" in payload.model_fields_set
        state = workflows.start(payload)
        if local_specialist and explicit_pause:
            scope = LearningScope(career_id=payload.memory_career_id, setting="workflow_pause", task="specialist_review")
            await run_in_threadpool(learning.capture, scope, "pause" if payload.pause_after_plan else "continue", "workflow_choice", state.id)
        return state

    @workflow.get("/{workflow_id}")
    async def inspect_workflow(workflow_id: UUID) -> WorkflowState:
        return workflows.store.get(str(workflow_id))

    @workflow.post("/{workflow_id}/pause")
    async def pause_workflow(workflow_id: UUID) -> WorkflowState:
        return workflows.stop(str(workflow_id), cancel=False)

    @workflow.post("/{workflow_id}/approval")
    def review_workflow(workflow_id: UUID, decision: ApprovalDecision) -> Approval:
        return workflows.decide(str(workflow_id), decision)

    @workflow.post("/{workflow_id}/cancel")
    async def cancel_workflow(workflow_id: UUID) -> WorkflowState:
        return workflows.stop(str(workflow_id), cancel=True)

    @workflow.post("/{workflow_id}/resume", status_code=202)
    async def resume_workflow(workflow_id: UUID) -> WorkflowState:
        return workflows.start(str(workflow_id))

    app.include_router(workflow)

    job_api = APIRouter(prefix="/api/jobs", dependencies=[Depends(authorize_sensitive_operation)])

    @job_api.post("/opportunities/search")
    def search_opportunities(
        search: OpportunitySearch, limit: int = Query(default=20, ge=1, le=50),
        offset: int = Query(default=0, ge=0, le=20_000), career_id: UUID | None = None,
    ) -> OpportunityPage:
        if career_id and not applications._career(career_id):
            raise TemplateError(404, "Career profile not found.")
        return workspace.search(search, limit, offset, career_id=career_id)

    @job_api.post("/opportunities/interpret")
    def parse_discovery_request(request: NaturalSearch) -> OpportunitySearch:
        return interpret_search(request.text)

    @job_api.get("/opportunities/preferences")
    def opportunity_preferences(career_id: UUID | None = None) -> OpportunitySearch:
        if career_id and not applications._career(career_id):
            raise JobError(404, "Career profile not found.")
        return jobs.opportunity_preferences(career_id=career_id)

    @job_api.put("/opportunities/preferences")
    def save_opportunity_preferences(search: OpportunitySearch, career_id: UUID | None = None) -> OpportunitySearch:
        if career_id and not applications._career(career_id):
            raise JobError(404, "Career profile not found.")
        return jobs.opportunity_preferences(search, career_id=career_id)

    @job_api.get("/opportunities/saved")
    def saved_opportunity_searches() -> list[SavedSearch]:
        return jobs.saved_searches()

    @job_api.post("/opportunities/saved", status_code=201)
    def save_opportunity_search(payload: SavedSearchInput) -> SavedSearch:
        return jobs.save_search(payload.name, payload.search)

    @job_api.delete("/opportunities/saved/{search_id}")
    def delete_opportunity_search(search_id: UUID) -> dict[str, bool]:
        if not jobs.delete_search(str(search_id)):
            raise JobError(404, "Saved search not found.")
        return {"deleted": True}

    @job_api.post("/opportunities/bulk")
    def bulk_opportunities(command: BulkJobs) -> dict[str, int]:
        if command.learning_career_id and not applications._career(command.learning_career_id):
            raise TemplateError(404, "Career profile not found.")
        result = workspace.bulk(command)
        if command.action == "new" or command.action in {"shortlisted", "dismissed"} and learning.settings()["enabled"]:
            scope = LearningScope(career_id=command.learning_career_id, setting="work_mode", task="ranking")
            for identifier in command.ids:
                try:
                    job = jobs.get(str(identifier))
                except JobError:
                    continue
                if command.action == "new":
                    learning.withdraw_job(scope, job.id)
                elif job.details.workplace_type:
                    learning.capture(scope, job.details.workplace_type, "shortlist" if command.action == "shortlisted" else "dismissal",
                                     job.id, positive=command.action == "shortlisted")
        return {"processed": result}

    @job_api.get("/opportunities/{job_id}")
    def opportunity_details(job_id: UUID) -> OpportunityDetail:
        return workspace.detail(str(job_id))

    @job_api.get("/matching/settings")
    def matching_settings() -> MatchSettings:
        return matching.settings()

    @job_api.put("/matching/settings")
    def update_matching_settings(settings: MatchSettings) -> MatchSettings:
        return matching.save_settings(settings)

    @job_api.get("/matching/ranked")
    def ranked_jobs(
        eligibility: Eligibility | None = None, show_filtered: bool = False,
        limit: int = Query(default=20, ge=1, le=50), offset: int = Query(default=0, ge=0, le=10_000),
    ) -> RankedMatches:
        return matching.ranked(eligibility=eligibility, show_filtered=show_filtered, limit=limit, offset=offset)

    @job_api.post("/matching/authorization")
    def save_match_authorization(data: AuthorizationInput) -> dict[str, bool]:
        matching.save_authorization(data)
        return {"saved": True}

    @job_api.get("/matching/{job_id}/semantic-input")
    def match_semantic_input(job_id: UUID, digest: str | None = Query(default=None, pattern=r"^[a-f0-9]{64}$")) -> SemanticInput:
        inputs = matching.semantic_input(str(job_id))
        if digest and digest != inputs.digest():
            raise JobError(409, "The review inputs changed. Start a new review for this job.")
        return inputs

    @job_api.get("/matching/{job_id}/semantic-review/{workflow_id}")
    def match_semantic_result(job_id: UUID, workflow_id: UUID) -> list[tuple[str, str]]:
        state = workflows.store.get(str(workflow_id))
        if state.objective not in ("job_semantics", "adaptive_goal") or state.job_id != str(job_id) or state.status != "completed" or state.semantic_result is None:
            raise JobError(409, "Complete the selected job’s semantic review in Workflows.")
        inputs = matching.semantic_input(str(job_id))
        if inputs.digest() != state.input_digest or not inputs.accepts(state.semantic_result):
            raise JobError(409, "The review inputs changed. Start a new review for this job.")
        return [(inputs.requirements[pair.requirement], inputs.confirmed_skills[pair.skill]) for pair in state.semantic_result.pairs]

    @job_api.get("/matching/{job_id}")
    def evaluate_job(job_id: UUID) -> JobMatch:
        return matching.detail(str(job_id))

    @job_api.get("/employers")
    def list_employers() -> list[EmployerView]:
        return jobs.employers()

    @job_api.get("/employers/{employer_id}/boards")
    def employer_boards(employer_id: BoardToken) -> list[BoardReference]:
        return jobs.board_candidates(employer_id)

    @job_api.post("/employers", status_code=201)
    def add_employer(employer: EmployerInput) -> EmployerView:
        return jobs.add_employer(employer)

    @job_api.patch("/employers/{employer_id}")
    def update_employer(employer_id: BoardToken, changes: EmployerUpdate) -> EmployerView:
        return jobs.set_employer_enabled(employer_id, changes.enabled)

    @job_api.get("/sources")
    def job_sources() -> list[SourceView]:
        return jobs.sources()

    @job_api.post("/sources", status_code=201)
    def add_job_source(source: SourceInput) -> SourceView:
        return jobs.add_source(source)

    @job_api.patch("/sources/{source_id}")
    def update_job_source(source_id: UUID, changes: SourceUpdate) -> SourceView:
        return jobs.update_source(str(source_id), changes)

    @job_api.post("/sources/{source_id}/refresh")
    async def refresh_job_source(source_id: UUID) -> RefreshResult:
        return await discovery.refresh(str(source_id))

    @job_api.post("/manual", status_code=201)
    def import_job(payload: ManualJob) -> JobView:
        return jobs.manual(payload)

    @job_api.get("")
    def browse_jobs(
        status: JobStatus | None = None, limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=1_000_000),
    ) -> list[JobSummary]:
        return jobs.browse(limit, offset, status)

    @job_api.get("/{job_id}")
    def get_job(job_id: UUID) -> JobView:
        return jobs.get(str(job_id))

    app.include_router(job_api)
    return app


app = create_app()
