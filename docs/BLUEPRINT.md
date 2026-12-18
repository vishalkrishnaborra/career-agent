# FRIDAY Project Blueprint

- **Working name:** FRIDAY
- **Description:** Agentic Career Intelligence System
- **Internal identifier:** `career-agent`

This is the approved direction for a personal-first, extensible career intelligence system. It targets a minimal, futuristic JARVIS-inspired interface, local-first development, and eventual cloud-first hybrid deployment. Additional monetary cost is zero. Requirements below are goals, not implemented functionality.

FRIDAY is a future public product operating in single-user mode. Complete and validate the core workflows end to end before adding public hosting, accounts, billing, or native clients. Build for one user today and keep the boundaries needed for multiple users later. The [architecture notes](./ARCHITECTURE.md) document current limits and possible migration paths.

## Functional requirements

1. **Job discovery:** Find opportunities from supported job boards, public APIs, company career pages, ATS platforms, GitHub repositories, and manual input, respecting source permissions. Cover early-stage startups, growth-stage companies, mid-sized businesses, unicorns, MAANG, established enterprises, research organizations, and non-tech employers.
2. **Job assessment:** Verify eligibility, deduplicate listings, and rank opportunities by role fit, evidence, and user preferences. Preserve configurable geographic preferences, including country weights. Avoid favoring employers based on company size or prestige.
3. **Knowledge base:** Maintain a dynamic professional evidence base for resumes, certificates, projects, education, skills, and supporting evidence.
4. **Private profile vault:** Protect contact details, addresses, work authorization, visa status, and reusable application information.
5. **Document preparation:** Tailor resumes and cover letters using evidence, align keywords for ATS readability, use locked LaTeX templates, generate PDFs, retain versions, and compare before/after changes. Provide resume preview and editing, and require explicit authorization for the exact reviewed version before submission. Edits invalidate the earlier approval. Resume approval and application authorization are separate decisions. A combined review may record both after the document has been reviewed, with distinct scopes.
6. **Application assistance:** Support permitted application paths across all employer groups covered by discovery, including direct employer and ATS forms and manual handoff where needed. Recognize forms, perform verified autofill, use approved answers, escalate unknown questions, permit manual takeover, verify submissions, and prevent duplicates. Support batch application review with a distinct authorization and independently tracked outcome for each application. Keep a persistent manual intervention queue that shows what blocked each item and lets the user resolve or dismiss it.
7. **Autonomy:** Support manual, assisted, and configurable autonomous execution; assisted is the default.
8. **Application lifecycle:** Track applications; support Gmail monitoring, recruiter communication, follow-ups, calendar integration, and interview preparation where authorized. M6.1 uses Gmail read-only OAuth and local, deterministic recruitment analysis. Keep credentials and extracted private details encrypted, treat messages as untrusted, and require review of ambiguous matches. Keep recruitment updates independent of submission approvals and records.
9. **Career intelligence:** Provide skill-gap analysis, resume feedback, learning recommendations, and outcome analytics.
10. **Memory:** Provide persistent, editable, exportable, and deletable memory that learns from approved corrections without model retraining.
11. **Background work:** Support on-demand execution and, when available, continuous discovery, adaptive peak-hour scheduling, email monitoring, priority alerts, application preparation, deadline monitoring, follow-ups, personalized briefings, and weekly reports. Let users set briefing times and topics, and use their active career profile to prioritize relevant jobs, deadlines, and items needing attention. Show current local time and upcoming runs. Apply edits to run schedules and time zones immediately, and support quiet hours, resource-aware limits, pause and resume, and missed-task recovery.
12. **Dashboard:** Provide conversational commands, a job feed, application tracking, approvals, resume previews, analytics, execution logs, notifications, and configurable themes.
13. **AI providers:** Support BYOK through independent provider adapters, encrypted credential storage, quota monitoring, caching, model routing, and optional local inference. Strict zero-cost routing requires verified pricing and billing eligibility. Preserve the task's privacy restrictions across fallback routes.
14. **Protection and control:** Require current human approval for consequential actions in every execution mode. Bind approval to the previewed scope and enforce permission and execution limits at dispatch. Apply least privilege, prompt-injection defenses, an emergency stop, audit logs, sensitive-data redaction, secure browser sessions, and user data export/deletion. Reconcile uncertain deliveries before any retry.
15. **Evaluation:** Measure factual consistency, job ranking, resume quality, workflow reliability, time saved, resource consumption, and security using practical evaluations. Do not invent performance claims.
16. **Career profiles:** Support editable career profiles for arbitrary professions. Each profile has its own target roles, preferences, and resume configuration and can draw from confirmed professional evidence.
17. **Adaptive resume tailoring:** Keep master resumes, working templates, professional evidence, and tailoring policies independently managed. Import and replace private master LaTeX locally. Preserve the locked typography, geometry, colours, spacing, and design while adjusting relevant content in editable slots. Version global and career-specific rules for page limits, visuals, writing style, summaries, section order, and missing-metric questions. Require confirmation before applying feedback-driven preferences and surface conflicting rules.
18. **Metrics and current approvals:** Ask for missing measurements about time, speed, scale, volume, accuracy, efficiency, and reliability. Use confirmed measurements as entered, preferring outcome, measure, and action wording where the evidence supports it. Evaluate factuality, job relevance, conciseness, metric integrity, and formatting fidelity. Changes to a relevant policy, master, template, or evidence must flag affected resumes and their linked application records. Exact-document approval and renderer security remain mandatory. Any future visual asset support must comply with renderer isolation.

## Planned technical approach

- Python and FastAPI for the backend; Pydantic for structured data.
- Next.js and TypeScript for the frontend.
- LangGraph only for workflows that genuinely require agentic orchestration.
- SQLite initially; introduce no larger database without a demonstrated requirement.
- Gemini BYOK first; add other providers through independent adapters when required.
- Ollama as optional local inference.
- Add retrieval and embeddings when the knowledge base requires them.
- Use Playwright only for permitted browser automation; LaTeX for resume generation.
- Use lightweight scheduling and Pytest for backend testing.
- Use Git and GitHub for version control.

These are planned technologies, not assertions that tools are installed or functionality exists. Paid API usage is disabled by default. Do not introduce PostgreSQL, vector databases, Docker, distributed task queues, MCP, or other infrastructure until justified by an approved milestone.

## Architecture

Use a simple **modular monolith**, not microservices. Keep the frontend, backend API, conditional agent orchestration, functional modules, shared model gateway, private storage, and external tool integrations as clear responsibilities. Prefer deterministic functions over LLM calls where practical. Add abstractions only for concrete requirements.

Keep branding, themes, templates, prompts, model configuration, preferences, and personal information independent from business logic.

```mermaid
flowchart LR
    U[User] --> F[Frontend]
    F --> A[Backend API]
    A --> M[Functional modules]
    M <--> D[(Private storage)]
    M --> O[Agent orchestration when needed]
    O --> G[Shared model gateway]
    G --> P[Independent provider adapters]
    M --> X[Permitted external tools]
    C[Branding, themes, templates, prompts, preferences] -. independent configuration .-> F
```

## Roadmap

Testing and security are part of every milestone, not deferred to the end.

| Milestone | Direction |
|---|---|
| M0 | Environment and repository foundations |
| M1 | Profile, knowledge base, and private vault |
| M2 | Agent orchestration and BYOK |
| M3 | Job discovery and ranking |
| M4 | Resume tailoring and document generation |
| M5 | Application preparation, automation, and approvals |
| M6 | Communication, scheduling, and tracking |
| M7 | Career intelligence and adaptive memory |
| M8 | Complete dashboard and conversational interface |
| M9 | Hybrid deployment and local worker |
| M10 | Evaluation and security hardening |
| M10.1 | Automatic local worker execution |
| M10.2 | Real AI integration and evidence-backed resume tailoring |
| M10.3 | Application workflow and external tracking |
| M10.4 | Security and privacy hardening |
| M10.5 | Reliability, performance and recovery |
| M10.6 | Personal deployment readiness and consolidated onboarding |
| M10.7 | Functional acceptance across M0–M10 |
| M11 | Advanced agentic capabilities where justified |
| M11.1 | Expanded public job discovery and employer coverage |
| M11.2 | Adaptive planning and bounded specialist orchestration |
| M11.3 | Model routing and evidence-preserving context optimization |
| M11.4 | Outcome-driven intelligence and agent evaluation |
| M11.5 | Premium UI/UX redesign |
| M11.5.1 | Approved visual identity, mascot and design system |
| M11.5.2 | Minimal homepage and conversational workflows |
| M11.5.3 | Dedicated workspaces and grouped navigation |
| M11.5.4 | Live agent visualization and execution timeline |
| M11.5.5 | Responsive mobile and installable web app experience |
| M11.5.6 | Final interface polish and cloud consistency |
| M12 | Benchmarks, documentation, and final demonstration |
| M12.1 | Personal deployment readiness, security review, and recovery rehearsal |
| M12.2 | Free-tier Cloudflare deployment and outbound worker connectivity |
| M12.3 | Personal production onboarding, public development access, and live verification |

### M12.3 personal production onboarding

- Choose the shortest clean Workers Free hostname available, preferring `friday.ai.workers.dev`. Keep the existing D1 database, scheduled discovery and queued work through the cutover.
- During development, open the hosted dashboard directly in public read-only mode. Limit anonymous requests to published job listings and public workspace metadata.
- Preserve configurable owner sign-in and revocable sessions for later activation. Keep worker access and protected operations separate, and keep recovery credentials out of the interface in public mode.
- Derive OAuth callbacks and PWA paths from the deployed origin. Update the existing Debian worker endpoint without exposing the loopback-only Python backend.
- Verify direct hosted access from a fresh browser, rejection of anonymous privileged requests, PWA installation readiness and worker synchronization. Keep deployment on free services without buying a domain.

The roadmap gives direction only; milestone-specific instructions and architect approval define implementation scope.

### M11.5 premium UI/UX redesign

- Create an original interface inspired by Cloudflare's technical minimalism and Claude's conversational design. Use near-black backgrounds, restrained warm accents, thin borders and dotted graphics. Make conversation a clear entry point to existing workflows, with readable responses and inline actions.
- Use dedicated workspaces and progressive disclosure to keep information focused. Show actual agent activity where it helps users track work. Use the mascot for restrained state feedback and provide static alternatives for reduced motion.
- Design a lightweight startup animation with a loading bar that completes or dismisses within three seconds. Let users reach the workspace as soon as it's ready and show continued loading in context when needed.
- Refine responsive desktop, tablet and mobile layouts and the PWA's install, standalone and offline experiences. Preserve keyboard access, accessible contrast and existing private-data caching restrictions.
- Keep branding assets and identity settings configurable independently of theme tokens, layouts and application logic.
- Apply the approved identity and mascot in M11.5.1. Obtain explicit approval of visual mockups before implementing further workspace redesigns.
- M11.5.2 uses a protected, read-only daily briefing on the conversational homepage. Keep detailed records in dedicated workspaces, disclose execution and exact approvals in context, and route evidence attachments through the existing local document review flow.
- M11.5.3 groups the local dashboard under Main, Career and System. Preserve old links, browser history, open workspace state and access to the Approval center. Place theme and installation controls in Settings, connection checks in Agent Activity, and authenticated session controls in Security. Use a modal navigation drawer on narrow screens.
- M11.5.4 shows the supervisor and six specialists in Agent Activity. Derive activity from the selected workflow's saved plan, checkpoints, approval records and redacted events. Animate connections only for recorded work in progress. Keep Workflows, History and Diagnostics separate from the live view.
- M11.5.5 adapts navigation, the conversation composer, application reviews and PDF comparison to smaller viewports. Preserve theme across startup and standalone launch. Show distinct browser connectivity and cloud worker states. Keep offline launch limited to a generic retry page.
- M11.5.6 shares the workspace shell, mobile navigation, theme and visual feedback across local and cloud builds. Keep cloud navigation limited to supported capabilities, distinguish worker handoffs from cloud reads, and preserve local review for private data and exact approvals.

### M5.2 application form inspection

- The Application Agent inspects the exact link for a selected application after an explicit site-permission confirmation. The supervisor's workspace-read policy and emergency stop apply.
- Fetch public HTTPS documents with bounded, anonymous GET requests. Validate the destination and its robots rules. Redirects, login, verification, and unsupported forms go to manual review.
- Render an isolated, inert snapshot in visible Chromium. Recognize fields from their DOM structure, accessible labels, and surrounding context. Use platform-specific form selectors where applicable and a generic fallback.
- Consult the existing vault and answer bank locally and expose only field mappings and availability. Keep records, question answers, and document approvals unchanged during inspection. Persist redacted session status, and resume interrupted work only on a fresh user request.
- Manual takeover opens the original link in the user's browser after ending the isolated session. Session data and private profile data stay local. Answer entry, uploads, agreements, and submission require separate milestones.

### M5.3 filling and attachment review

- Fill confirmed, unambiguous personal and professional details and current contextual answers in the isolated preview. Validate native controls and show unresolved questions, ambiguous options, and unsupported steps together.
- Attach only the exact current approved PDF for the selected job and career profile. Resolve each approved document again at attachment time and keep its bytes separate from logs and persisted browser status.
- Reveal locally available numbered sections without invoking employer page actions. Never run untrusted form scripts alongside private data or automate agreement acceptance or submission.
- Before assisted handoff, confirm the reviewed scope explicitly and recheck the selected link, staged answers, and PDF approvals. Use manual entry and upload in the separate employer tab where remote behavior cannot be verified. Approved local PDF downloads use the existing protected document endpoints.

### M5.4 live execution

- Live submission is opt-in by exact HTTPS origin and requires a portal that implements the supported submission and receipt contract. Use the Playwright preview for control validation while keeping employer scripts separate from private data.
- Review the exact destination, answers, PDF hashes, and omitted fields. Require separate submission authorization, recheck the portal and approval scope, and reserve the application before sending one multipart request.
- Store redacted status and a matching receipt. Treat incomplete or unverified outcomes as uncertain and prevent another automated attempt. A restart recovers interrupted dispatches as uncertain.
- Leave gated, restricted, consent-dependent, or unsupported workflows to manual handling. Cancellation and emergency stop can stop a dispatch before data leaves the local system.

### M5.5 batch execution

- Persist encrypted, revisioned per-application reviews. Authorize one review or an explicit selection, then start or resume the authorized queue.
- Reuse single-application dispatch, approval validation, attempt reservation, receipts, and emergency stop. Bound concurrent requests and share the UTC daily attempt limit across individual and batch dispatches. Isolate failures and require fresh review when inputs change.
- Preserve terminal attempts during restart and never repeat uncertain or submitted applications. Keep unresolved work paused until a user resumes it.
- Provide an assisted queue with the original link, current approved documents, prepared answers, and unresolved requirements. Explicitly recorded manual submissions also block duplicate dispatch.

### M5.6 applicant-side compatibility

- Distinguish employer API credentials from permission to automate a public applicant workflow. Use the public form only within a verified and explicitly configured scope.
- Render eligible public inline scripts in a disposable, network-blocked Chromium context that receives no applicant data. Map finite accessible controls and loaded tab panels into the separate offline review.
- Permit a configured ordinary native form to use the existing reviewed dispatch and batch controls without requiring FRIDAY markup or a JSON receipt contract. Bind the exact action, answers, and approved document bytes to separate transfer and submission authorizations. Verify the configured HTML confirmation marker and reserve ambiguous attempts.
- Use manual handling for login, CAPTCHA, consent, hidden state, external scripts or application APIs that the public renderer cannot safely load, and steps requiring remote interaction.

### M6.2 recruiter outreach and follow-ups

- Draft outreach locally using the saved role and employer, user-confirmed contacts, and confirmed professional evidence. Keep versioned previews, approvals, reminder preferences, and delivery history linked to the application.
- Hold follow-ups when replies or recruitment outcomes are detected, when a conversation is closed, or while a prior delivery is uncertain. Require a recent inbox sync for Gmail follow-ups.
- Use a distinct Gmail send OAuth client for the same mailbox. Bind sending to the approved revision and sender. Reserve an attempt before dispatch and reconcile uncertain outcomes through a read-only Sent search. Keep LinkedIn assisted.

### M6.3 Google Calendar and interview management

- Keep interviews, assessments, and deadlines linked to applications. Use recruitment email as reviewable evidence and ask the user to resolve incomplete dates, times, timezones, or links.
- Use a separate OAuth grant for events on the owner's primary Calendar. Preview the exact private event, detect conflicts, and require explicit authorization for creation, rescheduling, and cancellation.
- Preserve uncertain changes for read-only reconciliation. Assemble preparation briefs locally from saved jobs, employer records, and confirmed professional evidence.

### M6.4 scheduler and continuous discovery

- Run opt-in background tasks only while the supervisor allows autonomous workspace reads. Use UTC task deadlines, local quiet hours, durable claims, bounded concurrency, and provider cooldowns.
- Refresh permitted sources and rank their listings. Adapt source polling to recent posting hours where enough timestamped evidence exists. Monitor Gmail through the existing read-only grant, and surface local reminders for recruitment and job deadlines.
- Prepare local text drafts for shortlisted high-fit jobs. Keep rendering, document approvals, sending, external calendar changes, submission, and cloud generation on their existing authorization paths.

### M6.5 notifications and personalized briefings

- Keep a private notification inbox with priorities, read states, dismissal, and links to the relevant review panels. Consolidate active application intervention into one notice without changing application execution.
- Summarize newly discovered relevant listings since the last visit. Use the actual local time and a confirmed name when available. Compose daily and weekly reports from stored records and current, timestamped review counts.
- Reuse the scheduler for alert and report generation. Honor notification quiet hours and deduplicate mail, deadline, and reporting events. After downtime, produce the latest eligible report for each cadence.

### M7.1 persistent agent memory

- Keep temporary conversation notes, previous decisions, structured preferences, procedures, and references to confirmed source records in encrypted local memory. Retain provenance and expiry metadata. Flag conflicting, withdrawn, and changed references.
- Scope recall by career, agent, task, and conversation. Review memory as advisory context. Keep approvals and authoritative profile, knowledge, and answer records under their existing controls.
- Let the user inspect, edit, delete, export, disable, or reset memory. Opt-in capture uses typed metadata from completed local workflows. Private note text and source record contents stay out of agent recall and cloud prompts.

### M7.2 adaptive learning

- Record typed feedback from user actions and explicit choices. Keep recommendations scoped to a career and task where appropriate. Show repeated support, opposing evidence, and provenance.
- Authorize changes against the reviewed evidence and current revision. Preserve rollback history and apply resume summary changes through the existing tailoring policy. Keep qualification, answer, and delivery approvals under their existing controls.
- Use only supported local settings. Untrusted content and private document, answer, and message wording stay out of learning evidence.

### M7.3 application outcome analytics

- Measure first recorded activity per listing and compare submission cohorts using only matched outcomes. Keep acknowledgments, substantive replies, pending submissions, rejections, and offers distinct. Show sample sizes, incomplete data, and observation periods.
- Compare profiles, roles, locations, industries, employers, and source types. Associate document versions and tailoring policy with a confirmed submission only when recorded at dispatch. Keep exact context in the existing encrypted application store.
- Show the funnel, weekly trends, and evidence for recommendations in the dashboard. Summarize aggregate outcomes in local Career Intelligence reviews and weekly briefings. Use outcome evidence to inform user-reviewed adaptive learning decisions. Preserve explicit preference approval and keep analytics out of cloud prompts.

### M7.4 skill-gap analysis and career recommendations

- Compare explicit skill requirements from recent, deduplicated discovery records with confirmed knowledge. Give role, location, and industry context. Distinguish an absent record, an unconfirmed record, a confirmed qualification, and demonstrated use. Show coverage and minimum sample rules.
- Recommend practice projects and adjacent roles where observed demand and verified transferable capabilities support them. Treat certification mentions as leads to verify. Use confirmed evidence and exact-version outcome associations to guide resume review.
- Track career-scoped learning goals in encrypted local storage. Check linked evidence on review. Require explicit confirmation before adding a skill to the authoritative Knowledge Base. Report local aggregate findings through Career Intelligence and weekly briefings.

### M7.5 personalized career intelligence workflows

- Route bounded natural-language career questions through the supervisor to a local Career Intelligence assessment. Bind review approval to the selected profile, topic, and memory scope. Compose existing professional evidence, learned preferences, demand, outcomes, and confirmed progress into prioritized recommendations with record references.
- Save encrypted assessments for comparison and reuse the weekly briefing cadence. Keep action plans separately versioned with dated user-controlled progress. Make interruption recovery idempotent.
- Reuse application interview briefs for local practice questions and offer explainable feedback on answer structure and relevance. Discard practice answers after evaluation and preserve the separate approval paths for profile, resume, calendar, and application changes.

### M8.1 centralized dashboard sessions

- Authenticate the dashboard at a single sign-in gate and route API requests through the dashboard origin. Require a live session for workspace routes, including the professional profile.
- Use Secure, HttpOnly, host-only cookies with SameSite Strict. Verify the origin and a session-bound CSRF token before cookie-authenticated writes. Store session and setup code hashes locally and enforce expiry and revocation across restarts.
- Issue a single-use setup code from the local backend environment. Keep existing vault data and key files in place. Preserve explicit workflow authorization and support configuration for a future single-owner HTTPS deployment.

### M8.2 dashboard navigation and workspace organization

- Organize the authenticated dashboard around overview, opportunities, resumes, applications, workflows and insights, evidence, and settings. Provide responsive workspace navigation and an overview with briefings and access to common tasks.
- Preserve existing fragment links and browser history. Route nested review links to their owning workspace, keep in-progress views mounted on section changes, and carry selected jobs through existing preparation handoffs. Workspace navigation retains the existing session and action approval boundaries.

### M8.3 conversational agent interface

- Provide encrypted conversation history and thread-scoped context. Route supported natural-language commands through the existing supervisor and specialist workflows. Use deterministic routing and clarify ambiguous commands.
- Show live workflow stages, redacted tool activity, actual results, and the exact approval preview. Preserve the supervisor’s approval and recovery boundaries. Link jobs, document previews, and unresolved application work to the authenticated dashboard workspaces.

### M8.4 integrated job, resume, and application workspace

- Connect ranked listings and job evidence to resume review and application preparation. Retain selections during workspace handoffs and keep conversation links available for the selected job.
- Allow a user-selected application batch to create or reopen existing records and plan local readiness checks. Bind approval to each record version and its preparation inputs. Record each result independently and persist progress through interruptions.
- Group application records by workflow and recruitment status. Include deadlines, matched communication history, per-job batch outcomes, and links to unresolved questions and exact approved documents. Keep document approval, data transfer, and submission authorization separate.

### M8.5 simplified onboarding, settings, and approvals

- Guide the user through setup on one editable review page. Prefill saved profile values and unambiguous resume and career preferences. Show extracted skills by name and let users select or remove them in bulk. Show the content of each unconfirmed evidence entry for individual correction and review. Save the reviewed profile with one explicit confirmation and leave optional fields skippable.
- Reuse saved LaTeX masters and working templates. Inspect the saved PDF before locking the first default template and preserve an existing default if another session has already set it.
- Provide one Settings entry point with existing editors, read-only integration readiness, and a background activation checklist. Keep Google authorization, profile confirmation, and activation explicit.
- Bring pending document, application, communication, calendar, learning, and supervisor reviews into one entry point. Route each review to the existing exact preview and authorization controls. Batch actions reuse the scoped document and application authorizers.

### M8.6 visual refinement and installable web app

- Use a shared graphite and cyan dark theme and an off-white light theme. Keep appearance preferences local to the browser. Adapt workspace navigation and document previews to the viewport while retaining keyboard focus, reduced-motion behavior, and labels that convey status without relying on colour.
- Publish a configurable standalone web app manifest and launcher icons. Keep installation compatible with desktop browsers and mobile home-screen flows where supported. The service worker may provide a generic offline launch screen, with private data and actions requiring a live connection. Do not cache authenticated responses or replay private actions.

### M9.1 hybrid deployment foundation

- Keep one owner-controlled application and vault. Use private HTTPS remote access from enrolled devices, with the usual FRIDAY authentication. Preserve a standalone loopback fallback.
- Treat public catalogue operations and coarse service health as eligible for future cloud execution. Keep private processing, heavy local tools, and final approved dispatch on the owner host.
- Define an outbound worker contract with scoped device credentials, leased tasks, deduplication, and redacted synchronization. Deploy no worker transport until its authentication and recovery controls are implemented. See the [deployment runbook](./DEPLOYMENT.md).

### M9.2 independent cloud execution

- Run bounded public discovery, title ranking, and separately authorized recruitment monitoring on a scheduled serverless runtime. Store public records, coarse status, and leased task state in a durable free-tier database. Keep the full private workspace on the owner host.
- Use an authenticated cloud dashboard and an independent worker credential. Import validated public records through a resumable cursor and fence task receipts with the current lease. Keep sensitive execution and exact approvals on the local runner.
- Preserve loopback and optional Tailscale access. Treat exhausted quotas, missed schedules, and expired upstream grants as recoverable interruptions. See the [deployment runbook](./DEPLOYMENT.md).

### M9.3 cloud frontend

- Deploy a static build of the shared frontend alongside the cloud API. Reuse the session interface, branding, themes and installable shell. Route authenticated data through uncached Worker endpoints and keep local services private.
- Distinguish cloud results, local worker contact and queued imports. Keep private processing and approvals in the existing local workspace. See the [deployment runbook](./DEPLOYMENT.md).

### M9.4 outbound local worker

- Authenticate an enrolled owner worker separately from dashboard sessions. Bound polling and claim one task at a time. Fence receipts and credential changes with the active lease.
- Import public listing handoffs and stage document preparation through the local supervisor. Require local scope review for browser, inference and consequential actions. Synchronize redacted metadata only.

### M9.5 background synchronization

Cloud discovery uses bounded public employer feeds and durable per-source schedules. A designated cloud-owned board is skipped by the local background scheduler, with manual local refresh and an explicit return to local scheduling available. Synchronization sends only public job observations, redacted task statuses and aggregate background notifications. Apply incremental changes atomically, preserve local job identifiers and prefer local evidence in conflicts. Retire cloud observations only when a complete feed confirms their absence. Keep private records, credentials, approvals and sensitive processing local.

### M9.6 hybrid validation and recovery

Rehearse independent scheduling, local reconnection, private document preparation, and backup recovery with synthetic data before owner-authorized deployment. Preserve the local fallback. Verify credential rotation across restoration and reconcile task IDs and sync cursors before restarting work after rollback. Track manual handoffs and distinguish emulator results from hosted validation.

### M10.1 automatic local worker execution

Dispatch supported, locally approved application batch items and Ollama semantic reviews through existing services. Keep the queue and coarse status in the cloud and all execution inputs, approvals and results on the owner host. Bound resource use, preserve open sessions when work can continue independently, and surface CAPTCHA and other intervention reasons. Require assisted handling for unsupported sites and leave uncertain actions available for reconciliation.

### M10.2 real AI integration and resume tailoring

Validate Gemini with public synthetic input under a saved free-tier confirmation. Validate real structured local inference and quota handling without exposing private data. Resume wording review uses bounded options drawn from confirmed evidence and preserves job relevance, the locked template and exact-document approval. Verify conversation tool execution and recovery alongside the model checks.

### M10.3 application workflow and external tracking

Import explicitly confirmed manual submissions into the existing tracker and duplicate ledger. Record the submitted date and exact resume reference when available. Reconcile verified Gmail updates and permitted public status observations with human review for ambiguous or conflicting outcomes. Keep private status links encrypted on the owner host and include external records in analytics, reminders and briefings.

### M10.4 security and privacy hardening

Review session and worker access, external action approvals, encrypted storage, untrusted inputs, renderer isolation, dependency risks, and recovery. Keep security boundaries compatible with future tenant isolation and document residual risks before deploying publicly.

### M10.5 reliability, performance and recovery

Warm local models within bounded resource limits. Separate readiness failures from model dispatch and keep uncertain external effects fenced across restarts. Keep routine status polling independent of workflow writes. Rehearse backup reconciliation before releasing the supervisor stop and report measured behavior and unresolved dependency risks.

### M10.6 personal deployment readiness and consolidated onboarding

Rehearse the authenticated Workers and D1 dashboard using synthetic state. Keep the private backend, vault, Google grants, inference and execution on the owner host. Consolidate account, integration and device approvals in the [deployment checklist](./DEPLOYMENT.md). Require a current dependency review before exposing the Python backend and explicit owner approval before activating hosted services or migrating private data.

### M10.7 functional acceptance

Run the integrated local workflows, real Ollama and isolated LaTeX rendering, controlled application portals and the hybrid deployment rehearsal. Record which capabilities passed, which used simulated services and which still need authorized live validation in the [acceptance matrix](./ACCEPTANCE.md).

### M11.1 expanded employer discovery

Discover supported board identifiers from known public links and existing job observations. Require permission confirmation before fetching a new source. Use career-specific search strategies and local preference-based scheduling without ranking by employer size or prestige. Rotate bounded cloud sources under per-board leases and provider cooldowns. Retire missing listings only after a complete snapshot and preserve provenance across local sources.

### M11.2 adaptive agent planning

Decompose supported compound Conversation goals into local catalogue, ranking, evidence, resume inventory and recruitment reviews. Run independent reads in pairs and checkpoint each result under the existing supervisor lease. Continue with saved records or report a skipped prerequisite when a tool is unavailable. An optional job evidence review uses only approved loopback Ollama with pinned inputs. Keep document generation, submissions and sending in their existing workflows.

### M11.3 model routing and context optimization

Keep the configured order for each task and offer adaptive ordering for unpinned requests with verified compatible routes. Use observed latency for small requests and context headroom for larger ones. Bound serialized inputs, keep approved private reviews local, compact repeated wording without changing the available choices and retain scoped memory retrieval. Coalesce duplicate public requests through the existing validated cache. Record redacted routing decisions and provider usage.

### M11.4 outcome-driven intelligence

Use comparable, mature, same-career cohorts to surface source and tailoring associations. Require observed outcome coverage and present uncertainty alongside each finding. Let owner-approved learning settings adjust local discovery tie-breaking and pending draft order within existing constraints. Use fixed datasets and the live local runtime to measure representative outcomes. See the [evaluation fixtures](./EVALUATION.md).

## Operational limitations

- BYOK does not remove provider quotas or availability limits.
- Free hosting cannot guarantee continuous execution.
- Paid API usage is disabled by default; do not activate paid services or trials requiring payment details.
- External integrations must follow platform permissions and receive required authorization.
- Never invent unknown personal information.
- Local inference and browser tasks depend on local resource availability.
- Do not claim unimplemented features or fabricate performance metrics.
