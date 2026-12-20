# Milestone Progress

| Milestone | Status |
|---|---|
| M0.1 — Development environment audit | Completed |
| M0.2 — Essential development environment setup | Completed |
| M0.3 — Modular repository initialization | Completed |
| M0.4 — Repository simplification and architecture documentation | Completed |
| M0.5 — Backend and frontend foundations | Completed |
| M0.6 — Foundation review | Completed |
| M1.1 — Personal profile and secure vault | Completed |
| M1.2 — Document upload and information extraction | Completed |
| M1.3 — Professional knowledge base | Completed |
| M1.4 — Guided onboarding and profile validation | Completed |
| M2.1 — AI provider integration and secure BYOK | Completed |
| M2.2 — LangGraph orchestration and agent state | Completed |
| M2.3 — Specialist agents and tool calling | Completed |
| M2.4 — Model routing and quota management | Completed |
| M2.5 — Human approval and execution recovery | Completed |
| M3.1 — Job discovery infrastructure | Completed |
| M3.2 — Expanded employer and platform coverage | Completed |
| M3.3 — Eligibility filtering and job matching | Completed |
| M3.4 — Discovery dashboard and agent integration | Completed |
| M4.1 — Independent resume template management | Completed |
| M4.2 — Intelligent resume tailoring and approval | Completed |
| M4.3 — LaTeX compilation and PDF generation | Completed |
| M4.4 — Resume validation, comparison and version management | Completed |
| M4.5 — Resume tailoring agent and workflow integration | Completed |
| M4.6 — Adaptive resume tailoring policy and evaluation | Completed |
| M5.1 — Application preparation and intelligent answer bank | Completed |
| M5.2 — Browser automation and intelligent form recognition | Completed |
| M5.3 — Intelligent form filling and document uploads | Completed with assisted external transfer |
| M5.4 — Live application execution and submission authorization | Completed for compatible, permitted portals |
| M5.5 — Batch application execution and platform coverage | Completed for compatible portals with assisted fallback |
| M5.6 — Real-world application compatibility | Completed with native-form support and assisted fallback |
| M6.1 — Gmail integration and recruitment intelligence | Completed with mocked Google authorization |
| M6.2 — Recruiter outreach and intelligent follow-ups | Completed with mocked OAuth and delivery |
| M6.3 — Google Calendar and interview management | Completed with mocked OAuth and calendar changes |
| M6.4 — Intelligent scheduling and continuous discovery | Completed with simulated clocks and provider tests |
| M6.5 — Notifications and personalized briefings | Completed with local runtime and synthetic records |
| M7.1 — Persistent agent memory | Completed with local encrypted storage |
| M7.2 — Adaptive learning from feedback and corrections | Implemented with explicit approval and rollback |
| M7.3 — Application outcome analytics | Implemented with local reporting and evidence review |
| M7.4 — Skill-gap analysis and career recommendations | Implemented with local evidence and learning goals |
| M7.5 — Personalized career intelligence workflows | Implemented with scoped reviews and persistent action plans |
| M8.1 — Centralized authentication and session management | Implemented with persistent local sessions |
| M8.2 — Dashboard navigation and workspace organization | Implemented with responsive navigation and deep links |
| M8.3 — Conversational agent interface | Implemented with encrypted history and supervisor workflows |
| M8.4 — Integrated job, resume, and application workspace | Implemented with approval-scoped batch preparation and application tracking |
| M8.5 — Simplified onboarding, settings, and approvals | Implemented with local evidence review, integration readiness, and approval handoffs |
| M8.6 — Visual refinement, PWA, and UX validation | Implemented with responsive themes and standalone installation |
| M9.1 — Cloud architecture and free-tier infrastructure | Implemented with a locally verified private HTTPS profile |
| M9.2 — Independent cloud backend and secure storage | Implemented with local Workers and D1 validation |
| M9.3 — Frontend deployment and remote accessibility | Implemented with a shared static frontend and Wrangler validation |
| M9.4 — Local worker and secure cloud communication | Outbound worker and local review handoffs implemented |
| M9.5 — Background execution and synchronization | Cloud discovery, adaptive scheduling and incremental synchronization implemented |
| M9.6 — Hybrid deployment validation and recovery | Local rehearsal complete. Hosted activation awaits owner approval |
| M10.1 — Automatic local worker execution | Supported browser and inference dispatch validated locally |
| M10.2 — Real AI integration and resume tailoring | Gemini, Ollama and evidence-backed PDF preparation validated |
| M10.3 — Application workflow and external tracking | Local import and reconciliation validated with controlled fixtures |
| M10.4 — Security and privacy hardening | Access, input and replay controls tightened. Upstream dependency risk remains |
| M10.5 — Reliability, performance and recovery | Local warm-up, polling and restore fencing implemented |
| M10.6 — Live deployment and consolidated onboarding | Local deployment rehearsal complete. Hosted activation awaits owner approval |
| M10.7 — Final functional acceptance testing | Acceptance matrix records local results and hosted blockers |
| M11.1 — Expanded job discovery and employer coverage | Multi-board scheduling, public source suggestions and career strategies implemented locally |
| M11.2 — Adaptive agent planning and tool orchestration | Bounded compound goals, parallel local reviews and task recovery |
| M11.3 — Intelligent model routing and context optimization | Adaptive routing, compact evidence context and redacted decision metrics |
| M11.4 — Outcome-driven intelligence and agent evaluation | Career-scoped comparisons, approved strategies and reproducible evaluation fixtures |
| M11.5.1 — Visual identity, mascot and design system | Approved identity applied across the shared shell |
| M11.5.2 — Homepage and conversational experience | Focused homepage, composer and conversation history |
| M11.5.3 — Dedicated workspaces and navigation | Grouped sidebar and mobile drawer |
| M11.5.4 — Live agent visualization | Supervisor network and execution timeline |
| M11.5.5 — Mobile and PWA experience | Responsive reviews and installable workspace |
| M11.5.6 — Final interface polish | Shared local and cloud workspace shell |
| M12.1 — Final security and deployment readiness | Local production rehearsal and owner activation checklist |
| M12.2 — Cloud deployment and local worker connectivity | Local preparation verified. Hosted activation awaits Cloudflare OAuth |

## M0.5 verified results

- FastAPI health and branding endpoints implemented; all 9 backend tests passed and `pip check` reported no broken requirements.
- Next.js type checking and production build passed.
- Local production HTTP smoke test returned health, public branding, and frontend successfully. Browser verification confirmed the connected and disconnected/retry states; CORS allowed the local frontend and rejected an untrusted origin.
- `npm audit` reported zero vulnerabilities; OSV reported no critical advisories for the installed Python distributions.
- Development servers were stopped after testing.

## M0.6 verified results

- Backend tests: 9 passed; `pip check` found no broken requirements. Frontend TypeScript type checking passed.
- Current `npm audit` reported zero vulnerabilities at every severity. The existing OSV scan covered 25 Python distributions, reported no critical advisories, and had no query errors; no specific unresolved advisory was listed.
- Review confirmed branding comes from the backend configuration, theme colors are CSS variables, YAML uses `safe_load`, public branding is allowlisted, and CORS is restricted to the local frontend origins. The documented backend command binds to `127.0.0.1`.
- No non-empty secret-like assignments or email addresses were found in the 24 reviewable project files. `.env.example` contains blank credential placeholders; ignored environment files and generated dependency/build directories remain excluded by Git rules.
- Storage measured: `.venv` 43.42 MiB; `frontend/node_modules` 386.59 MiB; `frontend/.next` 64.76 MiB; source/config/docs/lockfiles 98,549 bytes (0.09 MiB); total project contents excluding `.git` 494.99 MiB.
- README PowerShell commands were reviewed and the documented frontend type-check command succeeded from the repository root. Only the FRIDAY development servers were stopped after verification.

## M1.1 verified results

- Added a versioned SQLite profile store under ignored `data/`. Professional details and preferences are stored separately from encrypted personal and application information. Profile fields use Pydantic validation, partial updates, confirmation metadata, and explicit unknown results for missing or unapproved answers.
- Added AES-GCM encryption with a separate generated key file. On Windows, DPAPI protects that key for the current Windows user. Sensitive updates and profile deletion require a local bearer token; normal profile responses contain no sensitive values.
- Added a Profile section for editing professional details and career preferences, updating private details without displaying stored values, and explicitly confirming entered information. The token is held in component memory only and cleared after submission.
- Backend tests: 22 passed. `pip check`, frontend type checking, and the production build passed.
- Local integration testing verified health, branding, profile creation and updates, encrypted private-data storage, exclusion of private values from ordinary responses, and the frontend's connected, disconnected, and retry states. Browser tests used synthetic data; temporary integration data was removed and both test servers were stopped.
- Current storage: `.venv` 55.90 MiB; `frontend/node_modules` 386.59 MiB; `frontend/.next` 66.41 MiB; source and configuration 0.27 MiB; total project contents excluding `.git` 509.30 MiB.
- This remains a local single-user development system. Losing the vault key or access to the original Windows DPAPI context makes encrypted information unrecoverable; it is not production-grade security or multi-user isolation.

## M1.2 verified results

- Added protected document upload, listing, extracted-text preview, candidate review, approval/rejection, and deletion endpoints. Files are limited to 10 MiB and stored encrypted under ignored `data/`; filenames, extracted text, and candidate evidence are encrypted in SQLite. A separate AES-GCM key is protected by the existing Windows DPAPI approach.
- PDF, DOCX, TXT, Markdown, and LaTeX source files are supported. Extraction is deterministic and does not execute uploaded content. Candidate extraction covers email addresses, phone numbers, professional links, common resume headings, skills, summaries, and explicitly labelled education and experience details. Candidate information requires review and approval; confirmed profile values are not overwritten.
- Scanned or otherwise text-poor documents report that OCR is not available. Password-protected PDFs are stored but are not parsed. The upload size limit and text extraction limits are enforced.
- Added a Documents section to the dashboard. Document and candidate operations use the existing local authorization token, which is held in component memory and is not included in frontend build configuration.
- Backend tests, including synthetic document extraction, authorization, encrypted-at-rest checks, candidate review, persistence, duplicate detection, size limits, and deletion: 41 passed. Frontend type checking passed. `pip check` found no broken requirements; installed extraction dependencies matched their approved pins.
- The system remains local and single-user. If the separate document key or original Windows DPAPI context is lost, encrypted documents and extracted content cannot be recovered. No OCR, AI extraction, cloud processing, or multi-user isolation is included.

## M1.3 verified results

- Extended the existing profile database to store professional entry identifiers, timestamps, evidence references, confirmation state, skill categories and proficiency. Version-1 profile databases migrate to version 2 without replacing existing professional values.
- Added protected knowledge entry management and deterministic search/retrieval across education, skills, experience, projects, certifications, awards, languages, leadership, achievements, summaries and professional links. Evidence-backed and self-reported information remain distinct; confirmation does not imply independent verification.
- Approved document candidates now retain their source document reference. Deleting a document removes its evidence references while retaining the knowledge entry and its confirmation state.
- Added a Knowledge Base dashboard section. Profile preferences remain in Profile; professional facts are managed in the Knowledge Base to avoid replacing provenance or proficiency during profile edits.
- Knowledge endpoints require the local bearer token. Ordinary profile responses omit evidence references, and unauthenticated profile create/update requests cannot set professional provenance or confirmation metadata. A read-only security review found these two issues during implementation; both were fixed and covered by regression tests.
- Backend tests: 50 passed. `pip check` found no broken requirements; frontend type checking and production build passed. Local HTTP and browser checks verified the dashboard, profile and knowledge API, authenticated retrieval and confirmed deletion using temporary synthetic data.
- No dependencies were added. Retrieval is deterministic; embeddings, semantic search, AI calls, GitHub integrations and cloud processing are not included.
- This remains a local single-user development system, not production-grade security or multi-user isolation.

## M1.4 verified results

- Added guided onboarding with saved step progress, optional-field skips, and links to the existing Profile, Knowledge Base, and Documents editors. Added country of residence and employment types to the Profile editor.
- Final confirmation checks required profile information, confirmation of professional entries, and review of extracted document candidates. It identifies conflicts with confirmed profile values using the same rule as document approval. Profile edits invalidate final confirmation, and profile deletion clears onboarding progress.
- The local bearer token protects onboarding. Review responses are marked no-store and omit private profile values and raw document candidate values. Existing Windows DPAPI-backed vault encryption remains in use. The app is for a single local user, with loopback HTTP and operating-system access controls.
- The full backend suite passed with 60 tests. Frontend type checking, the production build, and `pip check` passed. The npm audit reported zero vulnerabilities, and OSV returned no advisories for 31 installed Python distributions.
- A local production browser and HTTP check verified private profile entry, progress after reload, the qualification gate, final confirmation, session locking, and CORS. Tests used synthetic data.
- No dependencies or paid services were added.

## M2.1 verified results

- Added a provider interface and a Gemini adapter with configurable model and timeout, validated structured output, and normalized errors for credentials, quota, transient limits, outages, and timeouts. Ambiguous provider limits have their own status.
- Added token-protected settings for saving, replacing, testing, and removing a key. Keys use a separate credential store and the existing AES-GCM vault with Windows DPAPI. Settings responses report whether a key is saved.
- The explicit connection test requests model metadata over HTTPS without sending prompt or profile data. It cannot establish generation access or billing eligibility. Generation remains disabled in the running app.
- All 78 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production browser and HTTP checks covered key management, mocked tests, authorization, CORS, and persistence. The build scan found no credential markers.
- The npm audit found zero vulnerabilities, and OSV returned no advisories for 31 installed Python distributions. No dependencies were added. Validation used synthetic keys and mocked provider responses.

## M2.2 verified results

- Added a LangGraph supervisor with a structured plan, execution, validation, and completion. The local workflow supports sum and maximum over bounded numeric inputs. An injected model gateway was tested with a mock provider.
- Added SQLite checkpoints for pause, resume, and restart recovery. One run can execute at a time. Execution attempts and deadlines are bounded, and stale workers cannot overwrite a newer checkpoint.
- Added token-protected APIs and a dashboard for starting, inspecting, pausing, cancelling, and resuming workflows. The stored state excludes vault data, API credentials, and raw exceptions. Hosted tracing and live generation are disabled for workflows.
- All 90 backend tests passed, along with frontend type checking, the production build, and `pip check`. Production browser and HTTP checks verified a real backend restart, checkpoint resumption, stage display, cancellation, authorization, and CORS.
- LangGraph 1.2.25 was the only new direct dependency. npm audit found zero vulnerabilities, OSV returned no advisories for 56 installed Python distributions, and the frontend build scan found no credential markers.

## M2.3 verified results

- Added six specialists under the LangGraph supervisor. A workflow can delegate to one specialist or run a career review with all six. The supervisor validates and aggregates typed reports. Resuming keeps completed specialist reports.
- Added a shared registry for read-only preference summaries, category-specific professional evidence counts, and résumé extraction inventory. Each tool checks the specialist's permission, validates inputs and outputs, and reports failures and timeouts without stopping unrelated tools.
- The dashboard shows delegation, tool results, and deferred capabilities. Specialist workflows use only fixed objectives and typed summaries. They do not read private vault values, submit external actions, or use live model generation.
- The blueprint now requires broad discovery and application coverage across employer groups, preserves geographic preferences, and rules out size and prestige bias in ranking.
- All 95 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production browser and HTTP checks verified a backend restart, single- and multi-specialist delegation, tool results, authorization, and CORS.
- The npm audit found zero vulnerabilities, and OSV returned no advisories for 56 installed Python distributions. No dependencies were added.

## M2.4 verified results

- Added Groq, OpenRouter, and loopback-only Ollama adapters alongside Gemini. The dashboard supports independent encrypted cloud keys, model configuration, manual connection checks, routing preferences, and current UTC-day usage.
- Added task-specific fallback, verified zero-cost eligibility, local-only privacy by default, request budgets, bounded retries, provider cooldowns, context limits, and a public-response memory cache. A routed workflow pauses when eligible routes are unavailable.
- Recorded generation attempts, metadata checks, available token totals and quota data, and estimated and reported costs. Unknown cloud pricing or billing eligibility prevents routing. Live generation remains disabled.
- All 109 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production browser and HTTP checks used mocked providers and verified independent settings, quota display, routing preferences, authorization, and CORS.
- The npm audit found zero vulnerabilities, OSV returned no advisories for 56 installed Python distributions, and the frontend bundle scan found no credential markers. No dependencies were added. Testing used mocked Ollama responses without installing software or downloading models.

## M2.5 verified results

- Added persisted manual, assisted, and autonomous modes, scoped read and model permissions, attempt and tool limits, and an emergency stop. Assisted is the default. Model dispatch requires an explicit current approval in every mode.
- Added revisioned previews, approval and rejection, modification, and expiration. Approved model samples bind the reviewed numbers to one provider configuration and one generation dispatch. Existing strict zero-cost routing checks remain in effect. External write actions remain disabled.
- Added a redacted execution journal and dashboard for approvals, history, policy, and emergency stop. Approval and dispatch transitions persist with workflow checkpoints. Stale leases recover local work and mark uncertain model dispatches as terminal. Start request IDs prevent duplicate runs.
- All 120 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production browser and HTTP checks verified policy, preview revision, approval, mocked model usage, emergency stop, authorization, and CORS.
- The npm audit found zero vulnerabilities, and OSV returned no advisories for 56 installed Python distributions. The bundle scan found no credential markers. No dependencies were added and testing used mocked providers without live generation.

## M3.1 verified results

- Added a standard job model, public read adapters for Greenhouse, Lever (global and EU), and Ashby, and local URL and description imports. Configured boards carry an employer group and require confirmation that the intended use is permitted.
- Added SQLite source and listing history, conditional snapshot refreshes, Lever pagination, host pacing, persisted cooldowns, and conservative duplicate matching. Listings retain field-level provenance. Incomplete refreshes leave unseen listings in their last known state.
- Added protected source and browsing controls and a local catalogue tool for the Job Discovery Agent. The agent reads catalogue counts and uses the existing approval policy for workspace reads. Board refreshes are user-triggered. Pasted URLs are stored without being requested by the backend.
- All 129 backend tests passed. Frontend type checking, production build, `pip check`, and production browser and HTTP checks passed. A single read per provider normalized live Greenhouse and Ashby listings. Lever's documented example returned an empty board, and populated Lever pagination was covered by mocks.
- No dependencies were added. npm audit found zero vulnerabilities, and OSV returned no advisories for 56 installed Python distributions.

## M3.2 verified results

- Added a configurable directory with 29 employers across the USA, India, and other markets. It includes early- and growth-stage startups, mid-sized companies, unicorns, MAANG, semiconductor and aerospace companies, research organizations, and non-tech enterprises. Local custom entries and enable/disable settings persist in SQLite.
- Added public SmartRecruiters boards, a compatible structured GitHub internship adapter, and the Duke University Libraries careers feed. Retained Greenhouse, Lever, and Ashby. The dashboard supports source search and filters, health and cooldown details, and assisted discovery with manual imports for LinkedIn, Indeed, Glassdoor, Wellfound, Handshake, Naukri, and other sites. SimplifyJobs starts in assisted mode and automated use requires explicit permission.
- Live refreshes read 247 Zoox jobs through Lever, 60 CERN and 111 Freshworks jobs through SmartRecruiters, 317 Canonical jobs through Greenhouse, 30 Linear and 185 Ramp jobs through Ashby, six Duke University Libraries entries, and 2,625 active, visible internship entries from the Vansh repository through the GitHub Contents API. Counts reflect the feeds at verification time.
- Backend tests cover authorization, persisted employer settings, safe URLs, conditional GitHub updates, cooldown, deduplication, assisted import provenance, and rejection of redirects and XML declarations that introduce entities. No dependencies were added.
- All 132 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production HTTP checks covered the dashboard, protected employer endpoints, custom employer creation and disabling, assisted import, and CORS. npm audit and OSV reported zero advisories. Security review confirmed read-only requests to fixed hosts, response limits, and local storage of pasted links without fetching them.

## M3.3 verified results

- Added deterministic evaluation of listing eligibility, confirmed professional qualifications, and career preferences. Ranked results expose fit points, matched and missing qualifications, skill gaps, and individual checks. Hard filters are configurable and remain distinct from employer eligibility. Geographic weights default to USA 50, India 35, and Other 15 as soft preferences. Scoring does not use employer size or prestige.
- Added authenticated matching controls and encrypted country-specific authorization updates. Incremental batch evaluation reuses results across unchanged reads. The Job Evaluation Agent uses the same engine for a bounded summary of recent listings without reading the private vault.
- Optional Ollama review uses the existing approval and routing gateway. Mocked tests verified exact input scope, approval, rejection of stale scope and out-of-range results, and isolation from raw job descriptions and vault data. Model suggestions never change deterministic results.
- All 138 backend tests passed. Frontend type checking, production build, and `pip check` passed. Production Chrome and HTTP checks covered authentication, ranking, explanations, listing navigation, filter settings, and CORS. Security review confirmed private authorization storage, scoped model dispatch, and inert job text. npm audit and OSV reported zero advisories. No dependencies were added. Six existing generated log paths were ignored without removing the files.

## M3.4 verified results

- Consolidated search, filters, sorting, pagination, eligibility and fit, listing details, and source provenance in Jobs. Added persistent searches, a default view, a shortlist preparation queue, dismissal, restoration, and bulk reevaluation. Dispositions survive deduplication.
- Added a deterministic discovery request interpreter and a supervisor run that coordinates source refreshes, deduplication, and ranking. Runs refresh up to four selected sources or use the local catalogue. Existing workspace approvals, source pacing, cooldowns, and emergency controls apply. Tests verified source failure isolation and cancellation that preserves completed refreshes.
- On 4,000 synthetic listings across five employer and role groups, a cold recency page took 117 ms and evaluated 20 jobs. Cold fit ranking took 2.37 s. The next ranked page took 168 ms and a filtered page took 157 ms, both with zero new evaluations. Reevaluating 20 selected jobs took 25 ms. These were local backend measurements.
- All 143 backend tests passed, as did frontend type checking, the production build, and `pip check`. Production Chrome and HTTP checks with mocked public feeds verified the scoped approval, a partial source failure, listing provenance, and bulk queue actions. Security review covered fixed outbound targets, source scope, local authorization, CORS, and plain-text rendering. npm audit and OSV reported zero advisories. No dependencies were added.

## M4.1 verified results

- Added a standalone template workspace for UTF-8 LaTeX imports, metadata, page limits, default selection, locks, duplication, immutable version history, and restoration. A dedicated vault key encrypts source, content values, and metadata independently of the profile and document databases.
- Added guided conversion from selected text and supported bullet and section patterns. Content is escaped and inserted into explicit slots. Section visibility and reordering follow saved constraints. A synthetic fixture verified byte-for-byte recomposition of the original LaTeX, including formatting and CRLF line endings.
- Added source-only inspection and preview. Unsupported constructs are reported with line numbers, and known file and execution constructs block import. The repository includes one synthetic template. Private imports are ignored by Git. Page limits are stored as settings for later use.
- All 154 backend tests passed. Frontend type checking, production build, and `pip check` passed. Production Chrome and HTTP checks verified import, conversion, preview, default selection, locking, duplication, authorization, and CORS. Security review verified encrypted snapshots, ciphertext binding, request limits, and blocked file and command constructs. npm audit and OSV reported zero advisories. No dependencies or LaTeX distribution were installed.

## M4.2 verified results

- Added editable career profiles with independent role preferences and template mappings. Shortlisted jobs feed deterministic tailoring that selects confirmed professional evidence, explains changes, and flags missing qualifications and unsupported edits. Drafts pin a locked LaTeX template version and show a source preview and version history.
- Added single and atomic batch content reviews bound to exact draft versions. Edits and regeneration create new pending versions. An optional Ollama workflow sends only reviewed, evidence-backed wording options to the loopback provider and validates the returned indices. Model results require explicit adoption. Content approval is preliminary until PDF validation and is separate from application authorization.
- Career profile configuration and draft content are encrypted using the existing vault mechanism. Local IDs, timestamps, and review decisions remain visible to someone with database access. Anyone who obtains both the local vault key and ciphertext can read the encrypted content. The blueprint records future continuous discovery, personalized briefings, per-application approval within batches, a manual intervention queue, editable scheduling, and exact resume authorization.
- All 158 backend tests passed. Frontend type checking, the production build, and `pip check` passed. Production loopback HTTP checks verified the dashboard output, authorization, CORS, no-store headers, source preview, and stale review rejection. Security review covered encrypted content, evidence checks, scoped model approval, and credential scans. npm audit and OSV found no advisories for the checked dependencies. No dependencies were added or live model calls made.

## M4.3 verification

- Added a local Linux container for pdfLaTeX using Debian's recommended LaTeX packages and Latin Modern. The compiler uses a read-only root, an in-memory working directory, no network or host mounts, disabled shell escapes, seccomp, and execution limits. Packages are installed only during explicit image provisioning.
- Added PDF preview, versioned PDF and LaTeX downloads, actual page counts, and rendered approval. The review can shorten evidence-backed wording or omit a generated slot and save a new version without changing locked layout settings. Rendered files are encrypted and bound to the draft, job, template, and output. New renders, draft edits, and template revisions invalidate prior rendered approval.
- Production loopback HTTP checks passed with a synthetic PDF fixture. They covered protected M4.2 content approval, generation, page count, downloads, rendered approval, and replacement invalidation. Source comparison verified that composition preserves formatting instructions. The real compile check failed closed because this machine has no local Linux Docker engine or prebuilt compiler image. Visual fidelity and live enforcement of container isolation are unverified here. The browser host was unavailable for the M4.2 interaction repeat.
- The full backend suite passed with 162 tests and one compiler-dependent skip. Frontend type checking, the production build, `pip check`, and a shell syntax check of the compiler entrypoint passed.
- Security review covered the compiler command, timeout cleanup, PDF validation, encrypted storage, and credential scans. npm audit and OSV found no advisories for the checked dependencies. The repository adds no Python or JavaScript dependencies. The compiler requires a trusted local Docker installation and image. Downloaded copies are plaintext.
- A follow-up on Windows 11 Home confirmed an active hypervisor and enabled firmware virtualization. The WSL launcher was present, but WSL was unprovisioned and no local Docker client or engine was available. The full backend suite passed again with 162 tests and one live compiler skip. The browser access host remained unavailable. The README records a Debian-on-WSL-2 setup path and the live test command. Real compiler, isolation, and browser results are pending.
- Approved provisioning installed WSL 3.0.5 and enabled Virtual Machine Platform. Windows reported a pending restart and no registered Debian distribution. Docker image setup and live validation remain pending until Debian can boot.
- After the restart, Debian 13.5 booted under WSL 2. Docker Engine 29.10.1 ran with BuildKit, seccomp, and cgroup v2. The backend ran as a non-root Debian user from the existing Windows checkout using one Debian Python environment. Windows reached the backend over loopback. The Debian vault directory is private and separate from the Windows DPAPI vault.
- The first real compile exposed a missing CM-Super font. Installing CM-Super at image build time fixed the error while keeping the compiler filesystem read-only at runtime.
- All 163 backend tests passed with the live compiler enabled and no skips. Frontend type checking, the production build, and `pip check` passed. Real PDFs had the expected one and two pages. Visual inspection of the rasterized synthetic PDF confirmed the margins, coloured headings, typography, bullet indentation, and percent sign.
- Live HTTP checks exercised PDF and LaTeX downloads, preliminary content approval, rejection above the page limit, exact rendered approval, and rejection of a replaced render ID. Chrome verified the overflow message and disabled approval, opening the PDF preview, approving the current PDF, invalidating approval on recompilation, and omitting content and compiling a new version. The real compiler rejected a LaTeX box overflow.
- A live container probe verified seccomp, no-new-privileges, a non-root UID and GID, zero effective capabilities, loopback-only networking, no project mount or Docker socket, a read-only root, a bounded writable tmpfs, and CPU, process, memory, and swap limits. pdfLaTeX could neither execute a shell command nor open the tested absolute file path. Validation used synthetic data.

## M4.4 verified results

- Resume preparation groups drafts by career profile, company, and target job. The review compares the pinned original or a historical version with the selected version, with side-by-side PDFs, marked wording changes, section order, explanations, and evidence references. Duplication and restoration create pending versions. Confirmed deletion removes a historical version and its render while protecting the current version.
- The dashboard shows before-and-after estimates using the existing matching rules and visible confirmed skills. PDF review checks extracted text, keyword visibility, page limits, and the locked source. Unsupported changes and stale evidence block approval. Retained original claims and static template text require human review.
- Final PDF review supports individual and atomic batch decisions. A receipt binds the approval to the exact content, template revision, PDF bytes, and target listing. A protected lookup returns a PDF only for a matching current approval. Legacy drafts without a listing snapshot need regeneration and a fresh review.
- All 164 backend tests passed with real compilation enabled in the existing Debian WSL 2 and Docker environment. Frontend type checking, production build, and `pip check` passed. The npm production dependency audit reported zero vulnerabilities. No dependencies were added.
- Production Chrome verified both PDF previews, grouped history, the estimated fit label, batch approval, section movement, historical comparison, restoration, and confirmed deletion. Live HTTP and integration tests verified authorization, no-store responses, CORS, rollback of an invalid batch, and rejection of stale or mismatched approved-document requests. The security review covered bounded PDF extraction, encrypted artifacts, and approval scope.
- The validation servers were stopped and the Debian test data and confirmed standalone test files were removed. Windows policy blocked recursive cleanup of synthetic fixture and temporary browser-profile directories.

## M4.5 verified results

- The supervisor accepts local preparation commands for selected or shortlisted jobs. It snapshots the job, career profile, and approved template revision. The Job Evaluation Agent checks each target before the Resume Tailoring Agent saves and compiles documents. Execution uses the existing approval, tool limits, emergency stop, audit, and workflow checkpoints. Queues support up to six jobs, isolated failures, cancellation, and resumption from saved progress.
- Preparation reuses documents for the same scope. A consolidated report shows target and template information, missing qualifications, preparation errors, and current resume and cover letter review status. Cover letters use confirmed evidence, an editable versioned draft, and a fixed one-page PDF format. Changes and recompilation require fresh review. Individual and atomic batch decisions bind exact versions and renders. The protected resume and cover letter interfaces expose only current exact approvals.
- All 167 backend tests passed with real compilation enabled in the existing Debian WSL 2 and Docker environment. A real batch isolated an overflowing resume and continued preparing the next job. Tests verified repeat-run reuse, pause and restart recovery, cancellation, approval rollback, stale and mismatched document rejection, and rejection of unsupported cover letter wording.
- Frontend type checking, production build, and `pip check` passed. The npm production dependency audit reported zero vulnerabilities. Production Chrome verified a natural-language batch, scoped execution approval, both PDF previews, resume approval, two-letter batch approval, report refresh, and regeneration invalidation. Live HTTP verified authorization, no-store responses, encrypted artifact storage, and exact PDF retrieval.
- Preparation and cover letter generation use no model requests. Optional resume wording review continues through the separately approved local Ollama workflow. No dependencies were added. Validation servers were stopped and the previously launched inspection servers stayed running.

## M5.1 verified results

- Added stable job-specific application records and duplicate prevention for repeated creation and known listing aliases. Preparation uses the selected career profile, revalidates exact resume and cover letter approvals, and attaches the current PDFs when each choice is unique. Readiness identifies missing documents, unresolved questions, and eligibility concerns.
- Added encrypted application questions and an encrypted answer bank with explicit confirmation, withdrawal, evidence references, contextual scopes, validity dates, and revision history. Confirmed standard fields are read from the existing vault and knowledge base. Conflicts, expired authorization, stale evidence, and legal or consent questions surface in the review queue. Evidence suggestions require human review.
- The dashboard supports application creation, document selection, questions, answer revisions, readiness, and the consolidated review queue. The supervisor delegates authorized preparation to the Application Agent using the existing permission, approval, and redacted audit controls. Preparation is deterministic. No dependencies were added.
- All 172 backend tests passed with real compilation enabled. Frontend type checking, production build, and `pip check` passed. The npm production dependency audit reported zero vulnerabilities. Chrome exercised confirmed fields, scoped supervisor approval, exact PDF attachment, evidence suggestions, answer confirmation and history, manual consent review, and locking. Live HTTP verified authorization, no-store responses, CORS, encrypted answer contents, and queue and audit redaction.
- The Debian inspection backend was restarted with its existing token and data directory. The Windows inspection frontend stayed running.

## M4.6 verified results

- Added encrypted global and career-specific policy revisions, feedback proposals with explicit confirmation, conflict checks, and restoration as a new revision. The starter policy sets a one-page text-only target and can be activated separately from the existing standard behavior.
- Added a private master LaTeX library with replacement history and linked working templates. Conversion verifies that the working copy reproduces the saved master before applying changes. The compiler image provides offline Source Sans Pro support.
- Added confirmed structured metrics to the professional knowledge base, targeted metric questions, and deterministic evidence selection and section ordering. Policy-aware checks enforce the page cap and protect unchanged template formatting. Selected evidence and relevant policy or master changes invalidate exact resume approval and flag the existing application attachment.
- All 175 backend tests passed with real compilation enabled. Evaluation cases covered factuality, job-specific skill ordering, unchanged optimal wording, concise entries, exact metric values, and formatting fidelity. Synthetic PDFs verified US Letter geometry, embedded Source Sans Pro, coloured small-cap headings, pipe-separated skills, and the unchanged authorization banner.
- Frontend type checking, production build, and `pip check` passed. The npm production dependency audit reported zero vulnerabilities. Production Chrome verified local master import, policy confirmation, real PDF comparison, approval, and the stale application flag. Live security checks verified local authorization, no-store responses, CORS, encrypted master storage, and the rebuilt compiler's sandbox. Validation used synthetic data.

This file records milestone status only; it does not define requirements for pending work.

## M5.2 verified results

- Verified starting checkpoint `e98d031`. Added visible Chromium inspection, platform-specific selectors and a generic fallback, local answer availability checks, redacted execution status, and dashboard cancellation and manual handoff.
- Debian WSL 2 ran 184 backend tests with the real LaTeX compiler enabled. Visible Chromium tests covered form controls, multi-step indicators, adapters, access challenges, restart recovery, exact-link validation, stale session handling, and supervisor stop.
- Next.js type checking and production build passed. Windows Chrome exercised the production dashboard against a public job-application demo. It recognized five fields and verified status updates, cancellation, and manual handoff. No real application was created. [Public demo source](https://github.com/CodingWithJiro/freecodecamp-css-job-application-form)
- Security review covered the pinned public TLS destination, robots restrictions, redirect handling, offline rendering, token protection, and redaction of answers, form values and URLs from persisted inspection status. `npm audit` found zero vulnerabilities. `pip check` found no broken requirements.
- Playwright uses Debian Chromium with WSLg. Forms requiring scripts, embedded frames, or later steps need manual review. The latest execution status survives restart. The report and isolated browser session end with the process.

## M5.3 verified results

- Verified starting checkpoint `f71b6e0`. Added field filling and exact-approved PDF attachment to the existing isolated Chromium preview. The dashboard consolidates unresolved answers and supports review, refresh, protected PDF download, cancellation, and assisted handoff.
- All 185 backend tests passed in Debian WSL 2 with real LaTeX compilation enabled. Synthetic Chromium coverage exercised text, select, radio, checkbox, date, preloaded numbered steps, expandable sections, ambiguous fields, and blocked submission. Tests verified both approved document retrieval paths, byte-exact attachment, stale approvals, and changed answers at handoff.
- Frontend type checking and the production build passed. The production dashboard in Windows Chrome passed synthetic fill and attachment review, unresolved-question display, authorized handoff, and preview cleanup on lock.
- Security checks covered exact destination, current answer and document checks, redacted status, and prevention of network requests from a filled preview. No personal test data or real applications were used. `npm audit` found no vulnerabilities and `pip check` found no broken requirements.
- No dependencies were added. Automated entry and file attachment happen in the local preview. Live employer forms require manual transfer, and JavaScript-driven steps, embedded forms, and custom controls require assisted handling.

## M5.4 verified results

- Verified starting checkpoint `1775c08`. Added opt-in live execution with exact-content review, explicit submission authorization, immediate revalidation, and a persistent attempt reservation. Receipts, definitive rejection, uncertain outcomes, and manual intervention are distinct. Restart recovery marks interrupted dispatches uncertain and blocks repeated sends.
- All 189 backend tests passed with real LaTeX compilation enabled. Controlled HTTPS tests used synthetic jobs and applicants, sent actual multipart uploads, and compared received bytes with the reviewed PDFs. The confirmed case used the existing exact-document approval and compilation workflow. Tests also exercised stale approval, emergency stop, cancellation, ambiguous receipt, restart recovery, and duplicate prevention.
- Frontend type checking and production build passed. Windows Chrome exercised final review, authorization, cancellation, and confirmed receipt display against a controlled HTTPS portal. The portal received one network submission during the dashboard check.
- Security review covered exact-origin opt-in, authenticated no-store review, public-address and verified TLS checks, consent and hidden-state rejection, redirects, and redacted audit and status. `npm audit` found zero vulnerabilities. `pip check` found no broken requirements. No dependencies were added.
- Live execution supports portals that implement the documented contract and explicitly permit automation. Synthetic portal tests made real network requests. No real employer applications were submitted. General Greenhouse, Lever, Ashby, and other unsupported workflows retain manual handoff.

## M5.5 verified results

- Verified starting checkpoint `98a77a2`. Added persistent encrypted per-job reviews, individual and collective authorization, bounded execution, a shared UTC attempt quota, cancellation, and resumable batches. The assisted queue exposes current approved documents, prepared answers, unresolved requirements, and user-confirmed manual completion.
- Controlled HTTPS tests exercised mixed confirmed, rejected, uncertain, pending, cancelled, and manual outcomes with synthetic multipart submissions. Tests covered a stale document approval, resumption after a fresh review, a daily-limit pause, recovery of interrupted pending work, emergency stop between dispatches, and duplicate prevention.
- All 190 backend tests passed with real LaTeX compilation enabled. Frontend type checking and production build passed. Windows Chrome verified individual review, collective authorization, mixed HTTPS outcomes, and the assisted queue against controlled portals.
- Security review covered authenticated no-store responses, encrypted saved approvals, atomic attempt and quota claims, refreshed approval checks before dispatch, and redacted audit events. `npm audit` found zero vulnerabilities and `pip check` found no broken requirements. No dependencies were added.
- Greenhouse, Lever, and Ashby remain assisted because their documented submission APIs require employer-side credentials. The live adapter remains the documented opt-in HTTPS portal contract. No real employer applications were submitted.

## M5.6 verified results

- Verified starting checkpoint `cdefaeb`. Added opt-in public inline-script capture in isolated Chromium, offline ARIA choice and tab-panel handling, and ordinary same-origin multipart form dispatch. Ordinary forms use the existing batch reservation, approvals, and outcome tracking with a separate transfer authorization and a configured existing HTML confirmation.
- Controlled HTTPS tests verified dynamic fields, preloaded steps, native select wire values, custom widget filling in the offline review, exact approved PDF bytes, blocked script-initiated network attempts, consent and destination guards, and confirmation classification. A synthetic batch dispatched the ordinary form without FRIDAY-specific markup or JSON response requirements.
- All 192 backend tests passed with real LaTeX compilation enabled. Windows Chrome verified the dynamic dashboard review, two-step PDF attachment, separate transfer checkbox, and native HTTPS confirmation on a controlled site. Frontend checks, `npm audit` and `pip check` passed. The npm audit found zero vulnerabilities. No dependencies were added.
- Read-only public inspection found one native form and a file input on both the Greenhouse sample and the Lever demo. The Ashby sample returned a JavaScript shell with no native form. Applicant-side inspection did not use employer API credentials. No public forms received applicant data or submissions. [Greenhouse sample](https://job-boards.greenhouse.io/ncinoinc/jobs/4402387009) · [Lever demo](https://jobs.lever.co/leverdemo31341/1e54d1b5-9cf5-47fa-b9d0-8ff9202f68a8/apply) · [Ashby sample](https://jobs.ashbyhq.com/notion/a31cd66b-1729-4ba9-9fb7-bf9099ed01e6)
- Hosted Greenhouse, Lever, and Ashby submission remains assisted. Employer API writes require credentials or grants, and public page visibility does not authorize browser automation. External scripts, server-driven steps, consent, and authenticated or protected submissions remain outside the automated browser path.

## Onboarding integration follow-up

- Automatic LaTeX conversion recognizes literal titles in supported custom entry-heading macros. Synthetic coverage verifies multiline project headings and pipe-separated certifications round-trip exactly, with dates, subtitles, and issuer text preserved.
- Internship search recognizes both explicit internship metadata and internship titles on postings with no employment type. Explicit conflicting metadata continues to govern. This supports default internship searches on boards that omit the type.
- Private resume rewriting remains local-only. Gemini's existing free-tier confirmation and public synthetic workflow do not authorize sending private resume evidence to a cloud provider.

## M6.1 Gmail integration

- Starting checkpoint `f76d156`. Added read-only Gmail OAuth with PKCE, expiring single-use state, encrypted credentials, bounded on-demand history sync, and recovery without duplicate records. Application recruitment status and the review queue are separate from submission authorization and delivery state.
- The Communication Agent reads local recruitment counts under existing supervisor permissions. Gmail content stays out of model requests. Live Google account authorization is deferred until final onboarding.
- All 208 backend tests passed in Debian WSL with real LaTeX compilation enabled. Mocked Gmail tests exercised scope and state validation, credential encryption, interrupted and expired-history sync, duplicate prevention, classification, matching, and review decisions. Frontend type checking, production build, `npm audit`, and `pip check` passed. No dependencies were added.
- Reloaded the Debian backend with the existing data directory and vault keys. Windows-to-Debian checks verified protected-route access, unauthenticated rejection, dashboard CORS, no-store Gmail responses, and the previously published internship search fix. The prior process token could not be reused. Its replacement was copied to the Windows clipboard. Any dashboard forms using the old token need to be unlocked again.
- Outstanding personal onboarding includes confirming identity and contact fields, target roles and work modes, education and experience, and the queued professional evidence. Private resume rewriting requires the local model under the existing privacy rules. The prior public synthetic Gemini attempt was paused with uncertain delivery. No additional Gemini requests were made in M6.1.

## M6.2 recruiter outreach and intelligent follow-ups

- Verified starting checkpoint `ed424b2`. Added application-linked encrypted drafts, revision history, exact approvals, follow-up reminders, and a manual LinkedIn workflow. Generation uses saved job context and confirmed professional evidence. No model provider receives communications data.
- Added a distinct Gmail sending OAuth client for the same verified mailbox. A send reserves one attempt before contacting Gmail. An API receipt or a unique exact match in Sent verifies Gmail acceptance. Uncertain attempts block further contact and are never automatically retried.
- Follow-ups pause for tracked replies, recruitment outcomes, possible rejection matches, and closed conversations. The dashboard and Communication Agent show outstanding drafts and due reminders. LinkedIn replies and other off-platform activity need manual review.
- All 212 backend tests passed with real LaTeX compilation enabled. Mocked Google and synthetic communications verified separate OAuth scopes, mailbox binding, approval invalidation, suppression, duplicate prevention, accepted and rejected sends, and read-only reconciliation. Frontend type checking, the production build, `npm audit`, and `pip check` passed. No dependencies were added.
- Reloaded the Debian backend with the existing local token and data. Verified protected outreach and Gmail send status endpoints. Restarted the Windows production frontend and verified its dashboard assets. No actual Google authorization or sending took place. Gmail authorization remains deferred to final onboarding.

## M6.3 Google Calendar and interview management

- Verified checkpoint `6ab64ed`. Added application-linked interviews, assessments, and deadlines, with recruitment email review, IANA timezone validation, local upcoming views, preparation briefs, and configurable popup reminders. The Communication Agent sees a calendar record count.
- Added separate, encrypted Calendar OAuth and exact authorization for primary-calendar writes. Checked conflicts before saving, guarded updates and cancellation with the provider's ETag, and reconciled uncertain writes by stable event ID without resending.
- All 214 backend tests passed with real LaTeX compilation enabled. Mocked Calendar tests covered OAuth, timezone conversion and DST, conflicts, stale approvals, external edits, duplicate prevention, recovery, rescheduling, and cancellation. Frontend checks, production build, `npm audit`, and `pip check` passed. No dependencies were added.
- Reloaded the Debian backend with its existing private data and token and verified protected no-store responses and dashboard CORS. Verified the Windows production dashboard assets. Live Google authorization remains deferred. No real Calendar changes were made.

## M6.4 intelligent scheduling and continuous discovery

- Verified starting checkpoint `5367953`. Added a persistent SQLite scheduler for discovery and ranking, read-only Gmail monitoring, local alerts, and unrendered application drafts from the shortlist. Controls include task priority, frequency, daily limits, quiet hours, timezone, and pause or resume.
- Scheduler tasks require explicit opt-in and autonomous workspace-read permissions. Bounded worker claims and UTC budgets survive restart. Source discovery respects provider cooldowns and adapts only when dated observations show repeated regional posting peaks. Sparse evidence keeps the configured interval.
- All 219 backend tests passed with real LaTeX compilation enabled. Synthetic tests covered clock and timezone changes, concurrent claims, resource pressure, daily quotas, Google cooldowns, interruption recovery, draft and alert deduplication, and mocked scheduled discovery and Gmail reads. Frontend type checking, production build, `npm audit`, and `pip check` passed. No dependencies were added.
- Reloaded the local backend and Windows production frontend, preserving the existing data and token. Verified protected scheduler responses and dashboard assets. The live scheduler was left paused with all tasks disabled. Live Gmail monitoring requires the existing read-only Google grant.

## M6.5 notifications and personalized briefings

- Verified starting checkpoint `7838ad8`. Added a persistent notification center with priorities, read states and dismissal. The opening greeting uses the local clock and a confirmed name when available. The opening briefing uses source first-seen timestamps and a durable visit cursor.
- Added record-based daily and weekly reports, strong-fit notices, deadline and recruiter alerts, and a consolidated application intervention notice. The existing alert task generates briefings under supervisor controls. Notification preferences control topics, timezones, delivery times and quiet hours. Recovery generates the latest eligible report per cadence without replaying every missed period.
- All 222 backend tests passed with real LaTeX compilation enabled. Synthetic cases verified notification persistence, briefing counts, deduplication, timezone and daylight-saving behavior, and catch-up. Frontend type checking, production build, `npm audit`, and `pip check` passed.
- Reloaded the Debian backend and Windows production frontend with the existing data and token. Verified the protected no-store briefing endpoint, dashboard CORS, and frontend assets. The live scheduler remains paused.

## M7.1 persistent agent memory

- Verified checkpoint `77e85d2`. Added encrypted working, episodic, semantic, and procedural records in the existing application vault. The memory panel supports scoped notes, explicit confirmation, retention settings, export, deletion, disable, and reset.
- Specialist reviews recall local context by career, agent, task, and conversation. Conflicting choices and outdated references are withheld. Workflow capture is opt-in and saves typed local completion metadata. The existing knowledge base and answer bank remain authoritative and retain their approval controls.
- All 225 backend regression tests passed with real LaTeX compilation enabled. The final focused run passed all eight memory and specialist tests, covering persistence, scope isolation, expiry, conflicts, withdrawn answers, deletion, reset, and protection against persistent instructions from untrusted listings. Frontend type checking, the production build, `npm audit`, and `pip check` passed. No dependencies were added.

## M7.2 adaptive learning from feedback and corrections

- Verified checkpoint `024f6b3`. Learning is off by default and uses encrypted storage for typed signals from shortlisting, dismissals, resume review and edits, answer corrections, outreach revisions, and explicit workflow feedback. It records action metadata and keeps resume, answer, and message wording in their existing stores.
- The dashboard shows supporting and conflicting evidence by global, career, or task scope. Applying a recommendation requires an approval bound to the current evidence and version. The dashboard provides version history and rollback. Pausing learning stops new capture and application while retaining previously approved preferences.
- Approved settings can change work-mode ranking, resume summary policy, screening-question review order, outreach wording, and pausing during local specialist workflows. Resume changes use the existing tailoring policy and require an active baseline. Existing qualification evidence, provider controls, and external-action authorizations remain authoritative. No dependencies were added.
- All 228 backend tests passed with real LaTeX compilation enabled. Tests covered repeated and conflicting feedback, profile isolation, unauthorized access, stale approvals, rollback, and protection against instructions from untrusted job text. Frontend type checking, the production build, `npm audit`, and `pip check` passed.

## M7.3 application outcome analytics

- Verified checkpoint `a6b4899`. Added an authenticated dashboard report with a dated funnel, weekly activity, submission-cohort rates and response times, and comparisons by profile, role, region, industry, employer, source, resume version, and strategy. Reports use actual listing, tracker, and matched recruitment records.
- Preserved first shortlist and preparation activity in the existing databases. Deduplicated canonical listings and repeated recruitment events. Recorded encrypted dispatch context for exact resume and policy associations. Reports surface unavailable associations and distinguish pending records from rejections.
- Added local Career Intelligence and weekly briefing summaries. Recommendations use evidence and minimum sample rules. The dashboard links to Adaptive learning for explicit user decisions. Analytics uses no model or external API and adds no dependencies.
- All 230 backend regression tests passed with real LaTeX compilation enabled. Tests covered cohort arithmetic and timing, repeated recruitment messages, unknown outcomes, profile scope, authenticated access, small samples, weekly reporting, and exact document attribution on a controlled submission portal. Frontend type checking, the production build, `npm audit`, and `pip check` passed.

## M7.4 skill-gap analysis and career recommendations

- Verified checkpoint `160ec01`. Added a protected, profile-scoped dashboard report using recent discovered listings, matching rules, confirmed professional evidence, and existing adaptive work-mode preferences. It shows observed demand, coverage, priority roadmaps and practice projects, repeated credential mentions, and adjacent roles with confirmed transferable capabilities.
- Added resume evidence review with exact-version submission outcomes, encrypted learning goals with milestone tracking, and separate confirmation for acquired skills. Shared Knowledge Base references stay authoritative. Added a scoped local Career Intelligence summary and weekly aggregate guidance. No dependencies or provider calls were added.
- All 232 backend regression tests passed with real LaTeX compilation enabled. Focused tests covered source relevance, exact evidence and resume outcome references, profile isolation, incomplete samples, goal confirmation, encryption, and evidence revocation. Frontend type checking, the production build, `npm audit`, and `pip check` passed.

## M7.5 personalized career intelligence workflows

- Verified checkpoint `35c1c62`. Added natural-language routing to an approved local career review, with cited recommendations for skill development, resumes, outcome review, and relevant opportunities. Assessment inputs reuse Memory, Adaptive learning, skill-gap guidance, and application outcome analytics.
- Added encrypted, comparable assessment snapshots and versioned action plan history. Weekly briefings create one review per configured profile per period. Interview practice reuses the existing application brief and gives local structure and relevance feedback without retaining practice answers.
- Scope selection remains explicit. Sparse evidence yields coverage guidance. Outcome comparisons reflect rolling observed records. No dependencies or model or external API calls were added.
- All 234 backend tests passed with real LaTeX compilation enabled. The 17-test integration run covered natural-language routing, scope approval, contextual memory and adaptive learning, outcomes and goal integration, consistent recommendations, sparse data, weekly deduplication, practice feedback, and interrupted-snapshot recovery. Frontend type checking, the production build, `npm audit`, and `pip check` passed.

## M8.1 centralized authentication and session management

- Verified checkpoint `94bd379`. Replaced all dashboard token fields with one sign-in and shared same-origin API requests. Added persistent cookie sessions, single-use local setup codes, origin and CSRF enforcement, idle and absolute expiry, per-session logout, and revocation of all sessions. Protected the base profile routes and preserved the existing approval checks.
- All 241 backend tests passed with real LaTeX compilation enabled. Session checks covered unauthorized reads and writes, cookie flags, restart recovery, token reuse, origin and CSRF enforcement, expiry, revocation, and workflow approval. Frontend type checking, production build, `npm audit`, and `pip check` passed. No application dependencies were added.
- Restarted the Windows production frontend and Debian backend with the existing private data directory. Chrome verified one sign-in across Jobs, Workflows, AI settings, and Resume preparation. It also verified refresh, navigation, session recovery across a real backend restart, CSRF rejection, and logout across tabs.

## M8.2 dashboard navigation and workspace organization

- Verified checkpoint `3bd7261`. The blueprint defined M8 at the dashboard level, so this milestone organized the existing workspaces and preserved their behavior. Added responsive navigation, active section indicators, an overview with common tasks, and direct links to nested review panels.
- Preserved in-page state when switching workspaces. Existing job handoffs carry the selection into document or application preparation for review. Kept the M8.1 session and approval checks in place. No application dependencies or external deployments were required.
- Verified the previously reported M8.1 temporary directory contained only browser-test packages and removed it.
- All 241 backend tests passed with real LaTeX compilation enabled. Frontend type checking, the production build, `npm audit`, and `pip check` passed. Local Chrome tests with synthetic records verified mobile and desktop navigation, deep links before and after sign-in, keyboard focus, browser history, both job handoffs, session recovery, CSRF rejection, and sign-out. Removed temporary test dependencies and synthetic data after validation.

## M8.3 conversational agent interface

- Verified checkpoint `a5c3e20`. Added Conversation as the primary dashboard workspace. Encrypted turns retain thread context and reference actual supervisor workflows. Deterministic commands cover discovery, evaluation, document and application preparation, career advice, and workflow management. Career reviews use existing scoped memory.
- Added live stages, redacted tool activity, exact inline approvals, retry with a stable scope, cancellation and resume, structured matches and document previews, and contextual links into existing review and intervention panels. Existing session and action approval controls remain in effect. No model calls or application dependencies were added.
- All 243 backend tests passed with real LaTeX enabled, including opening a generated resume PDF from a conversation-started workflow. Frontend type checking, the production build, `npm audit`, and `pip check` passed. Local Chrome verified sign-in, clarification, inline approval and discovery, job handoffs, cancellation, restored history, context reset, and mobile layout using synthetic data. Removed the test environment after verification.

## M8.4 integrated job, resume, and application workspace

- Verified checkpoint `e366067`. Connected job filters, evidence, and individual and bulk shortlisting to resume review and application preparation. Resume review keeps editing, regeneration, highlighted differences, estimated fit, and exact PDF approval in the existing editor.
- Added independent preparation results with approval pinned to each record version and input digest. The application board shows persisted status, listing deadlines, upcoming calendar records, and matched communication history. The review queue links to employer listings, unresolved questions, and currently approved PDFs. Submission batches retain their existing transfer and submission authorization and show per-job outcomes.
- All 244 backend tests passed with real LaTeX enabled. They covered stale preparation scope isolation, document approval invalidation, and mixed outcomes against a controlled submission portal. Frontend type checking, production build, `npm audit`, and `pip check` passed. Chrome verified the ranked job, batch preparation, application board, and Conversation handoffs. It also verified mobile board navigation, workflow recovery links, cancellation, real one-page compilation, both PDF previews, and exact PDF approval using synthetic data. No real applications were submitted and no application dependencies were added.

## M8.5 simplified onboarding, settings, and approvals

- Verified checkpoint `eefbbab`. Conversation opens the saved setup step. The guide uses deterministic prompts, local extraction, exact candidate review, and the existing progress and optional-field controls. Saved LaTeX masters use the existing automatic mapping. The first default can be set after a saved PDF preview and lock, with a guard against replacing a concurrently selected default.
- Settings brings existing editors together and reports integration, provider, and scheduler readiness. The approval center links to exact reviews for resumes and letters, applications, messages, calendar events, learned preferences, and supervisor runs. Batch document and submission approvals stay in their existing editors. Personal confirmation, Google authorization, and live activation remain deferred.
- All 244 backend tests passed with real LaTeX enabled. Frontend type checking, production build, `npm audit`, and `pip check` passed. Chrome verified local extraction and candidate review, progress after reload, master mapping, real PDF preview and default selection, paused activation, mobile approval filtering, and exact supervisor rejection. Some source layouts still require manual mapping and scanned PDFs require OCR outside FRIDAY. No application dependencies were added.

## M8.6 visual refinement, PWA, and UX validation

- Verified checkpoint `78ee46b`. Added shared graphite and off-white themes, persistent system or explicit theme selection, refreshed navigation and workspace controls, job and approval cards, and responsive PDF review. The sidebar becomes a labeled workspace selector on narrow screens. Keyboard skip and focus states, reduced motion, and text status indicators are included.
- Added configurable standalone metadata, PNG launcher icons, Apple touch metadata, and a network-only service worker. Only the root document can receive a static offline retry screen. Private API responses retain no-store headers. The worker does not persist responses or queue actions.
- All 244 backend tests passed with real LaTeX enabled. Two service worker tests, frontend type checking, production build, `npm audit`, and `pip check` passed. Chrome checks covered 320, 390, 768, and 1440 pixel layouts, theme persistence, keyboard focus, real PDF review and exact approval, job-to-conversation and application handoffs, and offline behavior with an empty Cache Storage. Automated WCAG A/AA checks found no violations on the tested sign-in, Conversation, and approval-center views.
- Installed the app in Windows Chrome, opened the sign-in screen in standalone mode, and removed the temporary installation. Android and iOS installation paths are documented and were not tested on physical devices. No application dependencies were added.

## Post-M8.6 personal development and architecture

- Added explicit `FRIDAY_AUTH_MODE=local` for direct dashboard entry through the loopback frontend. Required authentication remains the default. Local mode rejects public HTTPS origin configuration, non-loopback sockets, invalid forwarding, and cross-site requests. Local writes require the matching browser origin. Existing sessions, vault storage, provider credentials, and workflow approvals are preserved.
- Documented the future multi-user direction and migration considerations for SQLite, DPAPI, tenant isolation, worker concurrency, and hosted rendering in [Architecture](./ARCHITECTURE.md). Added the development principles to `AGENTS.md`.
- Chrome opened the dashboard through both supported loopback host names without a cookie, sign-in or code. The isolated demo application board and settings loaded after refresh. A local workflow reached its approval checkpoint and refused to run without authorization. The live proxy rejected public-host, forged forwarding and cross-site requests. Both review listeners remained bound to loopback.
- All 248 backend tests passed with real LaTeX enabled. The session tests, two service-worker tests, TypeScript checks, production build, `npm audit`, and `pip check` passed.

## M9.1 cloud architecture and free-tier infrastructure

- Verified M8.6 checkpoint `2687c65` and the subsequent local-mode checkpoint `1abb1e2`. Selected Tailscale Personal and Serve for private HTTPS access, keeping the Next.js and FastAPI processes, scheduler, vault, and sensitive workloads on the owner host.
- Added a deployment profile that requires an explicit tailnet HTTPS origin, existing data directory, and dashboard sessions. Added a readiness endpoint, Linux user-service manifests, and a deployment runbook covering official free-tier limits, the worker contract, interruptions, and a staged restore plan.
- Verified the deployment manifests and tested the profile through a local reverse proxy with a test certificate trusted only by the test client. Verified readiness, rejection without a session, Secure cookies, and CSRF checks over HTTPS. Live enrollment, real remote PWA installation, data migration, and worker transport remain deferred.
- All 256 backend tests passed with real LaTeX enabled. The focused deployment and session checks, frontend type checking, production build, two service-worker tests, `npm audit`, and `pip check` passed.

## M9.2 independent cloud backend and secure storage

- Verified `a62abb3`. Added an independent Cloudflare Workers and D1 deployment. It serves the authenticated cloud dashboard, refreshes a public Greenhouse catalogue, ranks title matches, and can count recent recruitment-related Gmail subjects under a separate read-only grant. Private tooling and data remain in the existing local deployment, with Tailscale optional.
- Added bounded scheduled jobs with independent persistent leases and retry delays. The durable review queue uses an expiring lease and separate worker credential. Local imports validate public fields, persist the catalogue cursor and retry safely after an interrupted acknowledgement.
- The 256-test backend regression run with real LaTeX, two focused import tests, two Worker tests, frontend type checking, production build, two service-worker tests, `npm audit`, and `pip check` passed. Wrangler 4.54.0 and local D1 verified migration, cron dispatch, cookie and origin enforcement, persistence, and replay-safe receipts with synthetic data.
- Owner approval is still needed for Cloudflare enrollment, live free-tier validation, and the separate Gmail grant. Live quota performance and OAuth lifecycle remain unverified. No external account, published Worker, or private-data migration was created.

## M9.3 cloud frontend and remote accessibility

- Verified `2ac7d6d`. Replaced standalone Worker dashboard HTML with the existing frontend shell, theme, session gate, and PWA assets. Cloud builds use static assets on the same origin as protected Worker APIs. The local build retains its existing workspaces.
- The cloud workspace displays public discovery, title ranking, background notifications, last worker contact and scoped local-import status. It imports no private data and cannot proxy local services.
- Chrome and local Wrangler with D1 verified mobile layout, sign-in and sign-out, ranking, queue and worker contact, standalone manifest and offline recovery with an empty Cache Storage. Worker and PWA tests verified session scope, CSRF, private response headers, and lease replay protection. Live deployment and installation remain deferred.
- All 258 backend tests passed with real LaTeX enabled. Cloud and local frontend builds, TypeScript checks, Worker and service-worker tests, `npm audit`, and `pip check` passed.

## M9.4 local worker and secure cloud communication

- Verified `d502c93`. Added single-worker registration, secret rotation, revocation, heartbeat polling, reconnect backoff, and fenced task receipts. The cloud dashboard shows contact and handoff state and can cancel queued work.
- Local imports are bounded and deduplicated. Document requests can stage the existing supervisor workflow under the original approval rules. Browser and inference requests require local selection and review. The cloud receives only public listing references and coarse handoff status.
- The 258-test backend regression suite passed with real LaTeX enabled. Three focused worker-import tests, three Worker tests, PWA checks, TypeScript, the cloud build, dependency checks, and local Wrangler D1 migrations passed. Live enrollment and hosted testing remain deferred.

## M9.5 background execution and synchronization

- Verified `faa4c40`. Added bounded Greenhouse, Lever and Ashby discovery with durable independent schedules, adaptive intervals and upstream retry handling. Configured cloud-owned boards are skipped by local background discovery.
- The worker resumes task polling and synchronizes public listing changes, task state and aggregate notifications from its saved cursor. Local observations take precedence. A complete source snapshot can retire its cloud observations. The cloud dashboard shows worker contact, sync status and source timestamps.
- The deployment runbook describes local fallback, source opt-in, feed limits and cursor recovery. Live hosting, external authorization and production quota measurements remain deferred.
- The backend regression run passed 260 tests with real LaTeX enabled. The final focused scheduler and sync run passed 10 tests, and six Worker and service-worker checks passed. Both frontend builds, TypeScript, local Wrangler D1 migrations and bundling, `npm audit`, and `pip check` passed.

## M9.6 hybrid deployment validation and recovery

- Verified `78820e0`. Required worker enrollment and fenced restored credentials against the active deployment enrollment secret. Tested backup integrity, restored queued work, stale credentials, and simulated quota failure.
- A synthetic cloud handoff reached local ranking, supervisor approval, real LaTeX rendering, and exact-document approval. The same approved PDF reopened byte-for-byte from a separate copy of the vault and template store. Existing regression tests covered cancellation, interrupted work and mixed outcomes.
- All 261 backend tests passed with real LaTeX enabled. The updated focused restore test also passed. Seven Worker and service-worker checks, TypeScript, both frontend builds, dependency checks and local Wrangler migrations passed. Chrome against local Wrangler verified sign-in, queueing, responsive layout, the standalone manifest and offline recovery without cached private data.
- The deployment checklist consolidates onboarding and recovery. Hosted rollout, hosted backup recovery, live OAuth, platform installation and real Free quota behavior remain deferred. M11.5 is recorded before final documentation and requires owner approval of visual mockups.

## M10.1 automatic local worker execution

- Verified `1c309a0`. Added opt-in loopback dispatch for individually selected, locally authorized browser batch items and scoped Ollama semantic reviews. The local worker defers unavailable or unapproved work and reports fixed intervention codes without sending private inputs or outputs.
- The ten-job controlled HTTPS test stopped job five at CAPTCHA, submitted the other nine fixtures exactly once, and kept an unrelated local preview open. The Ollama test verified one approved request through the existing router using a synthetic provider response.
- The backend regression suite passed 264 tests with real LaTeX enabled. Eight Worker and service-worker checks, both frontend builds, TypeScript, local Wrangler migrations and bundling, `npm audit`, and `pip check` passed.
- Reviewed local-only authorization, payload and document checks, lease fencing, cancellation and uncertain-action handling. Unsupported workflows still require assisted handling. Hosted execution and live Ollama generation remain unverified.

## M10.2 real AI integration and resume tailoring

- Verified `f06ed7f`. The configured Gemini model returned the expected structured sum of 48 from one non-sensitive request through the approved router. The route used the saved free-tier confirmation, no grounding tools, and reported no cost alert. [Gemini model pricing](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite)
- Installed Ollama 0.40.21 from a checksum-verified upstream release in Debian WSL and verified `qwen3:4b` on the RTX 4050 with a 4096-token context. FRIDAY now gives local generation a bounded timeout and sends one optional, schema-constrained choice per resume slot. Candidate wording remains evidence-backed and preserves matching keywords.
- Two real Ollama tailoring reviews, for synthetic Python analyst and Docker build-engineering roles, produced usable wording edits and distinct, text-extractable, approved one-page PDFs. Both retained the locked template and fixed name. A separate test used real Ollama as fallback after a simulated free-route quota failure. Gemini quota stops and cloud isolation were exercised in controlled regression tests.
- Conversation tests covered actual supervisor tool execution, clarification without dispatch, and recovery from a simulated busy supervisor. The first CUDA load exceeded the request deadline during initial validation. Warm the local model before trying again with a fresh approval. Personal resumes and profile data were outside the validation scope.
- The backend regression passed 265 tests with real LaTeX enabled. Its two opt-in tests passed separately with real Ollama. Eight Worker and PWA checks, TypeScript, the frontend production build, `npm audit`, and `pip check` passed.

## M10.3 application workflow and external tracking

- Verified `1f0389f`. External imports share the existing application ledger and store a confirmed submission date, outcome, and exact submitted-render reference when supplied. Applications and Conversation support idempotent intake. Private status links and reference IDs are encrypted and excluded from dashboard responses and cloud data.
- The existing alerts schedule checks opted-in public pages. Controlled HTTPS fixtures covered listing metadata, status-change deduplication, ambiguous updates, a CAPTCHA pause, and a verified Gmail interview match for a backdated import. Authenticated and unsupported providers remain assisted without automated browser sign-in. No live Gmail account or employer portal was used.
- Tests verified exact approved PDF association, the duplicate-submit guard, analytics, status notifications, deadlines and conversation replay. The full regression with real LaTeX passed 267 tests with two optional Ollama tests skipped. TypeScript, the production build, eight Worker and PWA checks, dependency checks, and a Chrome import and mobile layout check passed.

## M10.4 security and privacy hardening

- Verified `29d0a55`. Cloud logout now revokes sessions in D1. Terminal Worker receipts can only be replayed unchanged. Malformed Worker authorization is rejected before D1 access. Local session checks reject ambiguous security headers, and the dashboard adds frame, referrer and MIME protections.
- Uploads reject ambiguous DOCX archive entries and XML document types. Ambiguous Gmail authentication metadata remains review-only. Regression checks exercised the existing prompt, SSRF, approval, vault, PDF, LaTeX and recovery boundaries with synthetic data.
- The frontend dependency audit reported zero advisories. The PyPI scan covered 57 installed distributions. Upgrading Debian pip to `26.3.1` cleared its advisories. Four findings remain in transitive `orjson 3.13.0` without an unaffected compatible PyPI release. The targeted history scan found no matches for the checked credential patterns across 824 reachable Git blobs. See the [architecture security notes](./ARCHITECTURE.md#security-review-boundaries) for audit limits and recovery requirements.
- The full regression rerun with real LaTeX passed 270 tests and skipped two optional live Ollama tests. One intermittent Chromium preview failure from the first run passed both a focused rerun and the full rerun. Ten Worker and PWA tests, TypeScript, both frontend builds, `pip check`, and local Wrangler migration and HTTP checks passed.

## M10.5 reliability, performance and recovery

- Verified `9befc59`. Ollama now warms the configured local model without prompt data or spending a generation reservation. Concurrent warm-up calls coalesce. Provider failures before dispatch keep a valid approval eligible for recovery. Uncertain dispatches remain fenced.
- Chromium waits for the sanitized preview document and rechecks an empty visibility snapshot once within the offline page. The adversarial fixture forces an initial empty result and verifies that preview filling still makes zero requests.
- Workflow polling no longer starts a write transaction without recovery work. In 300 local polls of a synthetic empty store, median latency moved from 0.620 ms to 0.322 ms and p95 from 0.935 ms to 0.562 ms. With a write transaction held, the old poll failed after 502 ms and the updated poll succeeded in 0.36 ms.
- A real `qwen3:4b` cold load on the RTX 4050 took 7.15 seconds. Five subsequent structured calls had a 0.187-second median. Both live Ollama regression cases passed, including structured output and real one-page PDF tailoring. These are local measurements with synthetic inputs.
- A restored backend can start with the existing supervisor stop locked on. Restart recovery and cooldown checks preserve uncertain outcomes and reject expired scheduler writes. Older backups still require reconciliation against actions taken after the snapshot. The unresolved `orjson` advisories remain a public-deployment blocker.
- The full backend regression passed 273 tests with two opt-in live Ollama cases skipped and passed separately. Four focused Chromium reruns passed. Ten Worker and PWA checks, TypeScript, the production build, the frontend dependency audit and `pip check` passed.

## M10.6 live deployment and consolidated onboarding

- Verified `374873a`. The checked-in Wrangler config leaves the public hostname off, and the hosted Worker rejects the loopback-only setting. Readiness now checks the current D1 schema, including worker registration, synchronization and session revocation.
- The [deployment checklist](./DEPLOYMENT.md) consolidates Cloudflare, existing local data, worker startup, Google grants, rollback and mobile verification. The rehearsal command builds the shared export and applies migrations to isolated local D1 state. An optional systemd user unit restarts the existing bridge after failures.
- All five migrations applied in local Wrangler and the deployment dry run passed. Chrome verified the mobile layout, session refresh and revocation, standalone manifest, offline fallback and reconnect. Eleven Worker and PWA tests, both frontend builds, TypeScript, two opt-in live Ollama tests, the frontend dependency audit and `pip check` passed.
- The full backend rerun with real LaTeX passed 273 tests with two opt-in Ollama cases validated separately. The initial run had one intermittent Chromium preview failure. The focused browser compatibility tests and the full rerun passed.
- The OSV scan of 57 installed Python distributions found four outstanding advisories in `orjson 3.13.0`. The JavaScript deployment excludes the affected dependency. Public Python exposure remains blocked. Hosted activation, hosted cron and quota behavior, Google grants, real-device installation and any private migration await owner review.

## M10.7 final functional acceptance

- Verified `5cd1ca5` and recorded local, simulated, blocked and unverified capabilities in the [acceptance matrix](./ACCEPTANCE.md).
- A transient Chromium error during offline preview setup now gets one retry on the already fetched snapshot. The regression injects the error and checks browser cleanup and a single fetch. Both focused browser reruns passed. The original intermittent Chromium failure’s root cause remains unconfirmed.
- The final backend run passed all 275 tests with real Ollama and real LaTeX enabled. Eleven Worker and PWA checks, TypeScript, local and cloud production builds, all five local D1 migrations, the Wrangler dry run, the frontend audit and `pip check` passed.
- Chrome exercised all nine local workspaces and a saved conversation. In local Wrangler, Chrome queued a job and the existing bridge processed and synchronized it once without duplicates. The PWA offline view recovered when connectivity returned. OSV still reports four `orjson` advisories. Hosted and owner-account validation remain deferred.

## M11.1 expanded job discovery

- Verified `df64c52`. Added reviewed employer options in aerospace, logistics, education, retail, lab services, hospitality and manufacturing. **Find supported boards** extracts identifiers from known public URLs and existing employer listings. It makes no network requests and leaves enrollment behind the existing permission confirmation.
- Career selection applies the profile’s target roles, geography and other preferences and stores a separate default search. The existing supervised discovery approval includes the career scope. Background source selection uses the owner profile’s market and industry preferences, source health and existing posting-time evidence. Older due sources retain priority.
- Cloud scheduling accepts multiple boards per provider, rotates up to three due boards per invocation, paginates Lever and respects provider cooldowns. Partial, capped and inconsistent feeds retain earlier listings. Local Greenhouse uses a metadata fallback when detailed JSON is too large or unreadable and preserves previously fetched detail. Existing local deduplication and provenance apply.
- The live local adapter imported 14 Wikimedia listings in 0.50 s, 253 Zoox listings in 7.35 s, 76 CERN listings in 0.42 s and 85 Inter IKEA Group listings in 0.97 s. SpaceX’s metadata fallback imported 3,468 listings in 4.78 s and reported a partial refresh. Ashby returned HTTP 403 from the test environment. These counts are point-in-time observations.
- The controlled cloud test imported 455 listings across five independent paged boards using 25 in-process fixture requests in 54.4 ms. This excludes network and hosted CPU usage. A separate local fixture covered a 600-row metadata fallback, preservation of detailed records and protection against false expiry. See the [cloud deployment limits](./DEPLOYMENT.md#m95-background-synchronization).
- Regression with real LaTeX passed 276 backend tests and skipped two opt-in Ollama tests. Twelve Worker and PWA tests, TypeScript, local and cloud builds, Wrangler’s local migrations and deployment dry run, the frontend dependency audit and `pip check` passed. Chrome verified profile selection, strategy persistence and permission-gated board suggestions. The OSV scan still reports four transitive `orjson` advisories. Hosted scheduling and public Python exposure remain subject to the existing deployment gates.

## M11.2 adaptive agent planning and tool orchestration

- Verified `3680f04` and continued the existing LangGraph supervisor changes. Compound Conversation goals select up to six typed tasks and run at most two independent reads at once. For example, “Find Analyst jobs and review my evidence” checks the saved catalogue and evidence independently, then ranks the listings.
- The supervisor persists per-task progress under its existing lease and exact approvals. Ranking can continue from saved listings after a failed catalogue check. An interrupted local read can resume without rerunning completed reads. Uncertain model dispatches remain fenced by the existing approval machinery.
- “Evaluate this job and check my resumes; use local AI” requests an evidence review for a selected job. The approval binds the inputs and loopback model configuration. A missing job prompts for clarification. Changed inputs skip the model review and require a new scope. Conversation and Workflows show task dependencies, progress and decisions.
- Compound goals cover the registered local reviews. Live discovery, document generation, applications and sending retain their existing scoped workflows. No new dependency or MCP integration was needed.
- Chrome exercised the compound plan, approval, resume, progress and results through the local dashboard. TypeScript, the production build, all 12 Worker and PWA tests, npm audit and `pip check` passed. OSV still reports the same four transitive `orjson` advisories. The existing public Python deployment gate remains in effect.
- The final real-LaTeX regression passed 278 backend tests with three opt-in local inference cases skipped. All three live Ollama cases passed in the separate live-enabled run, including the approved compound goal with `qwen3:4b`. The conversation regression caught a label change for unsupported commands. The fix restored the clarification label and passed the final rerun.

## M11.3 intelligent model routing and context optimization

- Verified `3510ee7`. AI Settings offers adaptive ordering for unpinned requests. It uses recent same-task latency when enough samples exist and context headroom for larger inputs. Existing free-tier, quota, capability, privacy and provider-approval checks still apply. The dashboard reports latency, context size and redacted route outcomes.
- Approved and private calls stay outside the shared response cache. Concurrent identical public requests can reuse a validated response only on a currently eligible provider configuration. Semantic job review prioritizes confirmed labels relevant to the explicit requirements when the input exceeds its label limit. Memory retrieval retains task, agent, career and thread scope. Resume wording review references the existing option by index where possible and retains exact wording alternatives. Older wording review digests need a fresh review when their prompt changes.
- Three paired real `qwen3:4b` runs used 589 versus 502 input tokens per request and 57 output tokens in both variants. Median latency was 2,009 ms before compression and 2,034 ms after it. All six expected evidence-backed options were selected in every run. An initial short-prompt quality regression led to retaining the original format for short reviews. The final live workflow regenerated and approved both one-page PDF fixtures successfully.
- The updated approved Gemini route correctly returned 42 for a synthetic arithmetic request in 2,674 ms end to end, with 18 input tokens and 11 output tokens. The baseline request ended after 5,128 ms with uncertain delivery and no usable result. It was left unretried. This pair does not establish a cloud speedup. Gemini did not report a monetary cost field. The saved free-tier confirmation and daily limits governed both requests.
- Browser regressions run headless, including the carried-forward preference in `AGENTS.md`. No deployment was activated. The existing public Python deployment gate remains in effect.
- The final headless backend suite passed 280 tests with real LaTeX, with three opt-in Ollama tests passed separately. The additional lossless prompt-compaction test passed separately. All 12 Worker and PWA checks, TypeScript, the production build, npm audit and `pip check` passed. OSV still flags the four known transitive `orjson` advisories.

## M11.4 outcome-driven intelligence and agent evaluation

- Verified `deaa173`. Career reviews now pair same-career source and tailoring comparisons with recorded sample sizes, submitted resume references and explicit uncertainty. Each comparable group requires at least ten submissions that have had 30 days to mature and a recorded response or outcome for at least half of the group. Signals also require separated Wilson intervals. Sparse or poorly tracked data produces guidance to gather evidence. Skill roadmaps distinguish unconfirmed proficiency from missing evidence.
- Approved learning choices can use a supported source signal only as a tie-breaker among due, otherwise comparable local discovery sources. Deadline-first preparation can prioritize shortlisted drafts due in the next three days while retaining eligibility, minimum fit, draft limits and existing approval controls. Neither strategy writes qualification claims or interprets rejection reasons. Approval is explicit and uses the current evidence token and existing rollback history.
- The [evaluation fixtures](./EVALUATION.md) document expected eligibility, factuality, planning, outcome and recovery measurements. The compact synthetic wording fixture fell from 3,190 to 2,583 UTF-8 bytes and preserved all six exact wording scopes.
- The headless regression passed all 292 backend tests with real `qwen3:4b` and LaTeX, including five of five expected eligibility labels, two structurally valid and approved one-page PDFs for the synthetic roles, and the approved compound goal. Controlled recovery reused the completed evidence read, resumed the unfinished one, and did not replay uncertain submission. The 12 Worker and PWA checks, TypeScript, production build, npm audit and `pip check` passed. OSV reported the same four transitive `orjson` advisories, and the public Python deployment gate remains in effect.

## M11.5.1 visual identity, mascot and design system

- Verified `6a2c599`. The shared dashboard now defaults to Obsidian and Graphite with Ivory, muted grey and Terracotta. Warm Light and System remain available. The light theme uses darker terracotta for text and controls to retain contrast.
- The robot mascot and matching launcher assets use a rounded ivory head, dark face, terracotta eyes, ear pads and an angled antenna. Idle and starting states blink, a successful connection winks, and the disconnected state has a static expression. Motion, mascot visibility and startup can each be disabled independently of branding and workflow behavior.
- Startup follows session readiness and uses a three-second dismissal limit. The dashboard’s existing session and connection states handle continued loading or errors. The roadmap now prioritizes dedicated workspaces and progressive disclosure.
- Headless Chrome verified dark default, light and system switching, theme persistence, desktop and mobile rendering, all mascot states, reduced motion, immediate startup dismissal on readiness and the timeout under a delayed session. Sampled text and accent color pairs ranged from 5.52:1 to 14.71:1. Both frontend builds, TypeScript, 12 Worker and PWA checks, npm audit and `pip check` passed. The headless backend suite passed 289 tests with real LaTeX. All three opt-in Ollama tests passed separately.

## M11.5.2 homepage and conversational experience

- Verified `a1ddfc0`. Conversation now opens with a local-time greeting, an animated mascot, a composer, up to three contextual prompts and a compact briefing from stored records. The briefing is read-only and leaves the opening visit cursor intact. It uses confirmed profile names when available.
- Conversation history, advanced scope selection, execution updates and exact-scope approvals expand on demand. Workspace links retain access to detailed results. The attachment control uses the existing local document upload and evidence review flow. It requires a separate upload action and keeps attachments out of conversation messages and model prompts.
- Headless Chrome verified both themes at desktop and mobile widths, the startup wink, dismissal on readiness and the three-second cap, local evidence upload, advanced controls, encrypted conversation history reopening, and explicit approval followed by resumption of a real local multi-step workflow. The new briefing test covers authorization, no-store responses, local-day counts, Chromium's legacy timezone alias and an unchanged visit cursor. Local cross-origin access was rejected. Existing tests were retained.
- The full backend regression passed 293 tests with real LaTeX and Ollama enabled. The focused briefing suite passed all four tests after the timezone alias fix. All 12 Worker and PWA checks, frontend TypeScript, the production build, npm audit and `pip check` passed.

## M11.5.3 dedicated workspaces and navigation

- Verified `a13f048`. Main separates Home from Conversations. Career contains Opportunities, Resume Studio, Applications, Communications and Career Intelligence. System contains Agent Activity, Knowledge and Settings. The Approval center has a direct link from every workspace.
- Existing panels retain their state while users navigate. Legacy links and new destinations share the same workspace routing and browser history. Opening a destination can load a read-only view through its existing entry point. Exact approval and execution still use the existing controls.
- Appearance and PWA installation moved to Settings, connection checks to Diagnostics, and signed-in session controls to Security. The narrow layout uses a modal drawer with keyboard dismissal, focus restoration and reduced motion. The hosted cloud workspace retains its existing navigation and shared theme behavior.
- All 293 backend tests passed with real LaTeX and Ollama, along with 12 Worker and PWA checks, both production builds, frontend type checking, npm audit and `pip check`. Tests were retained. An authenticated headless browser run verified a protected deep link before and after sign-in, the session cookie, CSRF rejection, refresh persistence and sign-out revocation.
- Headless Chrome verified the desktop sidebar and mobile drawer in both themes, legacy fragment focus, Back and Forward, reopening a conversation with its pending approval, and separation of application, communication and agent views. An explicit cross-origin briefing request returned HTTP 403. Screenshots use an isolated local preview with synthetic records.

## M11.5.4 live agent visualization

- Verified `3770ed8`. Live Activity shows the supervisor and six specialists for the selected workflow. Status and animation use recorded tool starts and outcomes, workflow checkpoints, and pending approvals. Prior attempts stop producing running signals after pause or recovery. An unavailable feed preserves the last snapshot and turns off animation.
- The timeline shows execution stages, saved task dependencies and recent redacted history. The existing history API accepts a protected workflow filter and returns up to 100 matching events from the retained journal. Task dependencies appear for workflows that persisted a goal plan. Activity outside the supervisor journal is outside the visualization.
- Workflows, History and Diagnostics have separate tabs. Existing approval, resume, cancellation and emergency controls use their existing paths. The network respects reduced motion, and `NEXT_PUBLIC_FRIDAY_AGENT_ANIMATION=0` independently disables its animation.
- All 293 backend tests passed with real LaTeX and Ollama. Three activity model tests, 12 Worker and PWA checks, the frontend production build and type checking, npm audit and `pip check` passed. The scoped history regression checks authentication, no-store responses and isolation from other workflow records.
- Headless Chrome verified the idle and approval views, real pause and resume, a delayed local tool call, an independent specialist failure, saved task dependencies, unavailable-feed recovery, both themes and reduced motion. A cross-origin request to scoped history returned HTTP 403. Screenshots use isolated synthetic workflows.

## M11.5.5 mobile and PWA experience

- Verified `a9528ff`. The mobile drawer respects safe areas and keeps its close control reachable while scrolling. The composer lets the layout resize for the keyboard and adjusts for visual viewport changes where needed. Application lanes wrap, and narrow PDF comparisons show one document at a time with the existing exact-document controls and a separate viewer link.
- The chosen theme applies before startup, and Appearance includes platform installation steps. An open workspace shows offline and reconnecting states. The cloud workspace reports local worker contact separately. The service worker still serves only a generic offline launch page, with no private caching or queued actions.
- Headless Chrome verified layouts at 320, 390, 768, 844 and 1440 pixels wide, a keyboard-sized viewport, mobile drawer focus, both themes, startup timing, and an exact approved one-page LaTeX PDF in desktop and mobile previews. Chromium reported no installability errors. The standalone manifest, launcher and Apple touch icons, offline recovery and empty Cache Storage were checked. Physical device installation remains unverified.
- Local Wrangler verified signed-in mobile cloud status, unavailable and connected worker states using an actual local heartbeat, reconnect, CSRF rejection and sign-out. All five local D1 migrations and Wrangler dry run passed. The 293 backend tests with real LaTeX and Ollama, 15 Worker and frontend tests, both production builds, TypeScript, npm audit and `pip check` passed.

## M11.5.6 final polish and cloud interface consistency

- Verified `cbbc816`. Both builds share the workspace shell, grouped sidebar, mobile drawer, mascot, appearance and status treatments. Cloud navigation exposes public listings, scheduled notifications, worker handoffs and diagnostics. Private records and exact approvals stay in the local workspace.
- Local secondary panels load on first visit and retain their state during navigation. Cloud searches use one fetch per submission, and background reads pause while the page is hidden or on Appearance or Security.
- In five cold headless mobile runs per build, median initial DOM nodes fell from 531 to 368, JavaScript transfer from 235,871 to 225,010 bytes, and API requests from six to five. Median composer readiness was 459 ms before and 481 ms after in this sample.
- Headless Chrome completed 74 local and 13 cloud axe scans with zero violations in the configured WCAG A and AA rules. The checks covered desktop and mobile layouts, both themes, keyboard drawer focus and reduced motion. Local Wrangler verified sign-in, ranking, queue and worker status, reconnect, CSRF rejection and sign-out.
- Both loopback builds returned the generic offline page and recovered through its retry link. Cache Storage stayed empty in both checks.

## M12.1 final security and deployment readiness

- Confirmed `ea66759` was published on `main` and reviewed the redesign validation. The production Worker and local frontend built successfully. The local Worker rehearsal applied all five migrations, built the deployment bundle in dry-run mode, restored a separate D1 emulator snapshot, and verified the migration ledger, integrity and synthetic listing.
- Headless Chrome exercised the restored Worker using synthetic owner sign-in, public listing ranking, queue and worker heartbeat, reconnect, CSRF enforcement and sign-out. All 13 cloud accessibility scans reported zero violations. Local and cloud share navigation, theme and session controls. The private API remains outside the cloud workspace.
- The local restore regression reopened encrypted profile data and the locked resume template, kept the supervisor stopped, and recovered the in-flight submission as uncertain. Worker tests verified lease fencing and credential rotation after restore. Hosted Time Travel and version rollback still require an owner-approved rehearsal.
- The full backend run passed 293 tests with real LaTeX and Ollama. The expanded restore regression passed separately. All 15 Worker and frontend checks and TypeScript passed. The headless local smoke test verified the mobile composer, keyboard drawer focus and light theme.
- OSV checked 57 installed Python packages and reported four advisories on `orjson 3.13.0`. PyPI lists no newer release. npm audit and `pip check` passed. A targeted scan of tracked files found no matches for common private-key, GitHub token and Google credential formats. The Python public deployment gate stays in effect. The updated deployment checklist covers the owner’s Free-plan activation, secret provisioning, existing local onboarding, worker enrollment and separately approved Google grants.

## M12.2 cloud deployment and local worker connectivity

- Verified `ebf7055`. The owner configuration generator binds the chosen account and D1 database to the exact workers.dev origin. It disables preview URLs and refuses to replace an existing owner config. Six focused tests passed.
- The local cloud export, Worker dry run, five D1 migrations and synthetic database restore passed. All 15 Worker and frontend checks passed, including owner and worker credential separation, lease recovery, cancellation, redacted synchronization and offline fallback. npm audit and `pip check` passed.
- Deployed the shared dashboard to Workers Free after the owner authorized Cloudflare OAuth. All five remote D1 migrations applied. Hosted headless Chrome checked sign-in, Secure HttpOnly SameSite=Strict cookies, CSRF rejection, sign-out revocation, the standalone manifest and isolation from the local profile API. Preview URLs are disabled. Hosted mobile Chromium also recovered from the generic offline page with empty Cache Storage.
- The first cloud cron run exposed a Workers compatibility issue with Fetch's strict redirect mode. The deployment now explicitly enables that mode, preserving refusal to follow redirects from public feeds.
- Debian's user service uses the existing local data directory and a separate worker credential. The one-time enrollment token was removed from the service configuration. It can run while Debian is online. Public catalogue sync and assisted handoffs are enabled. Automatic protected dispatch still needs a separately configured local supervisor on the bridge's loopback port and its local credential. Private records, exact approvals and the Python backend stay local.
- All 293 backend tests passed with real LaTeX and Ollama. Cloud production export, TypeScript, npm audit and pip check passed. A hosted D1 Time Travel bookmark and Worker version history were verified. Restore and recovery were rehearsed locally with synthetic data. The production database was left intact.
- With Debian stopped, hosted cron stored 60 listings from the Duolingo Greenhouse board and the dashboard displayed the scheduled result. The Linear Ashby payload exceeded the bounded feed limit and was left out of the active configuration. Gmail monitoring reports that authorization is missing. The normal twice-hourly cron was restored.
- A public listing handoff created in hosted Chrome remained queued across refresh while the worker was offline. Restarting the worker recorded contact, completed the handoff and cleared the incremental sync backlog. The hosted dashboard reported synchronization as healthy.

## M12.3 personal production onboarding

- Renamed the existing Worker to `friday` and retained its D1 database and twice-hourly trigger. Cloudflare's account-subdomain API declined in-place changes to the existing label. The shorter Worker URL is live and uses the same secure state.
- Updated the Debian worker endpoint and retained its original local catalogue identity, so existing source identifiers and the sync cursor survive the hostname change. Hosted headless Chrome verified authorized access, existing listings and completed task history, worker synchronization, the standalone manifest and empty Cache Storage.
- Implemented optional Google authorization-code sign-in with PKCE, an exact owner restriction and revocable 30-day sessions. Synthetic tests cover a rejected callback, the allowed owner and how changing owner invalidates sessions.
- Deployed the owner-approved public development mode. Fresh desktop and mobile-sized headless Chrome sessions opened the dashboard with no credentials or cookies. The public feed returned listing fields only. Hosted checks rejected protected reads and writes and unauthenticated worker requests. The standalone PWA manifest, existing task history, active Debian worker and healthy sync were verified.
- The cloud build and TypeScript, 17 Worker and frontend checks, 11 Python checks and the frontend production dependency audit passed. The existing scheduler and D1 binding remained in place. Google account setup is deferred while public mode is active.

### Hosted recovery and owner password

- Switched the hosted deployment to owner password mode and added local, masked credential setup. Hosted Chrome with a temporary account verified password sign-in, session persistence across refresh, scheduled discovery, an actual offline queue handoff and Debian worker import, and sign-out. The first workspace read now runs even in a hidden tab and times out with a retry control.
- The private Supervisor is listening on Debian loopback. Its existing data directory, workflow policies and approvals are preserved. The hosted bridge does not provide full remote access to the private dashboard, conversations, knowledge, career intelligence or approval editors. Owner credential provisioning is the remaining authentication step.
- The owner completed password setup. The live password form and anonymous API rejection were verified in headless Chrome. The enrolled worker retrieved live synchronization changes over authenticated HTTPS. Document handoffs now distinguish Supervisor acceptance for local review from a listing import that still needs document preparation. No private content is returned in the receipt.
- Added a scoped encrypted relay for personalized ranking. It reuses the existing local matching service, stores only short-lived encrypted queue payloads and returns a limited ranking summary. This work does not establish hosted access to conversation, document previews, approvals, knowledge, settings, or career intelligence.
- Headless Chrome on an isolated Cloudflare Worker verified password sign-in, a queued ranking request with no worker connected, and the rendered result after the Debian bridge connected to a synthetic ranking backend. Local tests exercised real Ollama and LaTeX separately. Applied migration 0006 to the existing deployment, activated the ranking bridge and confirmed the enrolled worker reached its authenticated endpoint. An owner-account ranking request on the production URL remains unverified.
- The hosted password session now opens the complete dashboard. Its existing components use an allowlisted, encrypted relay to the local backend. Independent discovery and the existing queue remain available from the cloud view. The relay supports offline queueing, cancellation before claim and one delivery attempt for claimed mutations. Exact approvals stay with the local services.
- Isolated Cloudflare headless acceptance used real Debian services and synthetic data. It exercised password sign-in, full navigation, offline recovery, personalized ranking and briefing, profile, knowledge, memory, agent history, communications, career and settings reads, an approved conversational Ollama run, real LaTeX PDF rendering and exact resume approval, and application creation, preparation and tracking. The local suite passed 300 tests, including controlled application submission workflows. The hosted acceptance run did not submit applications or send communications.
- Applied migration 0007 on the existing D1 database and enabled the relay on the production hostname. Production verified health, password mode, anonymous rejection, enrolled worker access and the loopback-only Python listener. Production owner actions were not replayed. Credential enrollment, contact and identity edits, and larger payloads remain local.
- Restored production connectivity after Debian had stopped. A running Windows logon task now holds Debian open and restarts it after an unexpected exit. Production recorded independent worker and private-relay heartbeats, healthy synchronization, and successful local profile, home briefing, tailoring and conversation reads. The dashboard shows offline, starting or paused, and recovered states. Headless Chrome checked those transitions with synthetic status responses and checked the live signed-out boundary. A full Windows restart and a production browser session using the owner's credentials were not exercised.
- Diagnosed a recurring real stop. Windows reported task exit `0xC000013A` with no next run, Debian was stopped, and both live heartbeats went stale. The Task Scheduler Operational log was disabled, so diagnosis used the task's run result, WSL state, systemd journal, and production D1 timestamps. Added an independent repeating trigger. Killing the worker caused systemd to replace its process, and terminating Debian caused the Windows task to relaunch it without another WSL startup command.
- The briefing now replaces the loading state with a recovery message after a bounded request and retries automatically. Headless Chrome checked offline-to-recovered briefing behavior. Production's aggregate delivery timestamp records successful authenticated relay responses without exposing their contents.
- After fault recovery, 60 production samples over 911 seconds showed Debian running without manual startup. The largest general-worker and private-relay heartbeat ages were 64.4 and 38.8 seconds. Multiple authenticated private responses were delivered to the production dashboard during the observation. The build, 20 Worker and frontend checks, seven Python bridge checks, and the frontend production dependency audit passed.
- Enabled routine autonomy on the owner backend. Headless Chrome on an isolated Workers deployment exercised ordinary Ollama conversation, discovery and document preparation without per-run approvals. Existing cloud provider reviews, application workflows and final document approvals remain separate. The production password boundary passed.
- Verified the existing profile, master resume, locked default template, career preferences and Gemini Free-tier configuration. Gemini metadata returned HTTP 204. The owner profile has no confirmed greeting name, and required onboarding details and evidence confirmations remain in Guided onboarding.
- Applied D1 migration 0008 to keep relay telemetry out of the discovery notification stream. The enrolled production worker synchronized successfully with no backlog.
- Replaced the Windows task's PowerShell and console launch path with `pythonw.exe` and a WSL child started using `CREATE_NO_WINDOW`. The registered watchdog relaunched the keeper after a deliberate stop, and 669 window samples across 135 seconds saw no new visible terminal windows. The Debian services and authenticated production worker connection were verified. VS Code processes remained active during this observation.
- Added a consolidated onboarding entry point that surfaces missing fields and outstanding reviews from any step. Production used the saved career profile to find 42 internship catalogue matches. The existing master resume, locked default template, routine autonomy and saved Gemini Free-tier configuration were verified. Gemini metadata returned HTTP 204. Google integrations were left deferred.
- Isolated hosted Chrome with real Debian services verified a confirmed-name greeting, personalized internship filtering, ordinary Ollama answers and routine discovery and draft preparation without per-run approvals. Production worker synchronization returned HTTP 200. A second silent-launcher observation found no new terminal windows across 670 samples over 135.2 seconds. The production build and 46 focused checks passed. The owner still needs to confirm identity and contact details, target roles, preferred work modes and outstanding evidence in Guided onboarding.
- Consolidated Guided onboarding into an editable review page. Saved profile values, unambiguous resume values and preferences from a single saved career profile supply defaults. Extracted skills appear by name with bulk selection and explicit removal. Professional evidence shows its actual content with individual confirmation and corrections. The final confirmation uses the existing local profile, document and knowledge stores through the authenticated, encrypted hosted relay.
- Headless mobile Chrome on an isolated Cloudflare deployment exercised prefill, bulk skill selection, an evidence correction and the final save through a real Debian backend. Production verified the password boundary, worker heartbeat and a read-only prefill check. The production build, 20 Worker and frontend checks, the backend regression suite and the focused formatted-header test passed.

## v1.0 completion checklist

- [x] M12.3. Reused the saved profile, resume, evidence, locked template and Gemini configuration. Preserved the requested geography weights, configured the owner timezone, and enabled local discovery and alerts. Production recorded completed discovery and alert runs. Added public Ashby and Lever feeds to the existing Greenhouse source set. A separately approved synthetic Gemini workflow completed through the existing router. The owner still needs to confirm the single onboarding review.
- [x] M12.3 follow-up fixes. Replacing geographic weights clears obsolete entries and their field confirmations. Saving onboarding clears the old form and refreshes the activation checklist.
- [x] M12.4 automated acceptance. Production password and privacy boundary, live worker heartbeat, catalogue filtering and mobile offline recovery passed. Isolated Cloudflare acceptance connected to real Debian services for personalized workspace reads, Ollama, a single-page LaTeX PDF and exact approval, and application preparation and tracking. Controlled browser tests covered application submissions. See [acceptance](./ACCEPTANCE.md) for coverage boundaries.
- [x] M12.4 production recovery. Observed healthy heartbeat samples for 618 seconds before fault injection. Debian was deliberately stopped, production Cloudflare discovery wrote 14 Wikimedia listings, and Windows restored Debian and the relay automatically. The listings synchronized to the local catalogue. A separate worker kill recovered through systemd. No visible terminal appeared during the 135-second window observation. The local Wrangler restore verified all eight migrations without operating on production D1.
- [ ] M12.4 owner acceptance. Review the actual signed-in production dashboard and complete the PWA installation review on the target devices. OAuth, real external writes, and destructive production data recovery remain deferred.
- [x] M12.5 documentation. Updated the implementation map, deployment guide, acceptance matrix and repository overview. Kept the private engineering and interview guide outside Git.
- [x] M12.6 repository preparation. The README points to operational guidance and synthetic desktop and mobile screenshots.
- [ ] M12.6 release. Keep the v1.0 tag and release pending owner acceptance. Existing controls continue to block publicly exposing Python while the dependency advisory is unresolved.

### Conversation acceptance repair

- Replaced command-first routing with a closed Ollama interpretation schema when routine local inference is enabled. The supervisor resolves results against encrypted conversation history and runs its existing specialist workflows. Deterministic fallback, exact approvals and the cloud privacy boundary remain in place.
- Fixed the find-and-rank parser failure, unwanted inferred filters, ambiguous employer/location duplication, and omitted tasks in explicit compound reviews. Production used Ollama to rank 52 internship matches and returned ten for the original request.
- Verified twenty distinct requests in the real hosted interface with an isolated Debian backend and Ollama. Kept the existing production owner login and the v1.0 release gate.
