# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status and setup

FRIDAY runs as a single-owner web application. The hosted dashboard and the local app share the same workspaces. The hosted dashboard uses a revocable password session and an outbound Debian worker for private workflows. Public discovery and its cloud queue run independently. Private records, document generation, browser activity and local inference remain on the owner host. See [deployment and recovery](./docs/DEPLOYMENT.md).

Open **Settings → General → Guided onboarding** to review extracted skills and professional evidence alongside the required profile fields. The Approval center opens the exact preview and authorization controls for consequential actions.

For a demonstration, use a separate data directory, a synthetic resume and a controlled application portal. Start with Opportunities, prepare a tailored resume, compare the rendered PDF, and review the application in the tracker. The [acceptance matrix](./docs/ACCEPTANCE.md) lists tested capabilities and environment limits. The [architecture guide](./docs/ARCHITECTURE.md) maps the implementation and trust boundaries.

[Desktop onboarding preview](./docs/images/guided-onboarding-desktop.png) · [Mobile onboarding preview](./docs/images/guided-onboarding-mobile.png). Both use synthetic data.

In Opportunities, open a listing to review its requirements and match evidence. Shortlist jobs or select up to six to plan document or application preparation. The Application tracker groups records by status and links to communication history, preparation progress, and unresolved work. Resume preparation shows FRIDAY's estimated match change, the original and tailored PDFs, and the exact PDF approval controls.

The local app supports encrypted profile details, document review, a professional knowledge base, and guided onboarding. The dashboard includes public job-board discovery, manual listings, specialist workflows, provider settings, approvals, and execution history. Model generation is off by default.

## Install on a device

- Open **Settings → Appearance → Install app** on the local workspace. In Chrome or Edge on Windows, use the browser's install icon or menu. FRIDAY can also open the browser prompt when available. [Chrome installation](https://support.google.com/chrome/answer/9658361?hl=en-EN) · [Microsoft Edge installation](https://learn.microsoft.com/en-us/microsoft-edge/progressive-web-apps/ux)
- On Android Chrome, open the browser menu and choose the installation or home-screen option. On iPhone or iPad, open FRIDAY in Safari, use Share → Add to Home Screen, and enable Open as Web App when the option is shown. [Android Chrome installation](https://support.google.com/chrome/answer/9658361?co=GENIE.Platform%3DAndroid&hl=en-2) · [Safari installation](https://support.apple.com/en-az/guide/iphone/iphea86e5236/26/ios/26)
- Use the production frontend build. Loopback works for desktop tests on the host. A phone needs the workspace's trusted HTTPS address. Configure the existing dashboard origin to match for private hosting, or use the authenticated cloud workspace for its supported public-data workflows.
- An offline launch shows a generic retry screen in the device's system colors. An open workspace shows offline and reconnecting status and can retain data already displayed in memory. Authentication and private actions require connectivity. The service worker stores no dashboard, API, credential or document data and keeps no offline action queue. The cloud workspace separately reports whether the local worker has contacted it recently.

The installation identity has build-time overrides `NEXT_PUBLIC_FRIDAY_APP_NAME`, `NEXT_PUBLIC_FRIDAY_APP_SHORT_NAME`, and `NEXT_PUBLIC_FRIDAY_APP_DESCRIPTION`. Replace the PNGs under `frontend/public/icons` to customize the launcher assets. Keep them aligned with the dashboard branding in `config/branding.yaml`. Theme choice is local to the browser.

The dashboard defaults to Obsidian dark and also offers warm Light and System themes. Theme tokens live in `frontend/app/globals.css`. Set `NEXT_PUBLIC_FRIDAY_MASCOT=0`, `NEXT_PUBLIC_FRIDAY_ANIMATION=0`, or `NEXT_PUBLIC_FRIDAY_STARTUP=0` at build time to disable each presentation feature independently. Reduced-motion preferences turn off the visual motion while retaining state cues. Startup follows dashboard session readiness and dismisses within three seconds.

On small screens, the application board wraps its existing status lanes. PDF comparison shows one document at a time with a separate viewer link. The inline preview depends on the browser's PDF viewer. Desktop comparison keeps both documents side by side. Viewing a PDF and approving its exact render remain separate actions.

## Local development (Windows PowerShell)

From the repository root, create the Python environment and install backend dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Install the frontend dependencies from the lockfile:

```powershell
npm.cmd --prefix frontend ci
```

Start the backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Start the frontend in another:

```powershell
npm.cmd --prefix frontend run dev
```

Open `http://127.0.0.1:3000`. The Windows frontend forwards `/api` to the backend at `http://127.0.0.1:8000` by default. To change the upstream origin, set the server-side environment variable before building or starting the frontend in development:

```powershell
$env:FRIDAY_BACKEND_URL = "http://127.0.0.1:8000"
```

### Personal development without sign-in

Set `FRIDAY_AUTH_MODE=local` in the backend environment. Keep the existing data directory and vault keys. Use the default loopback frontend on port 3000 and bind the backend to loopback with proxy-header rewriting disabled.

```bash
export FRIDAY_AUTH_MODE=local
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

In Windows PowerShell, set the environment variable with `$env:FRIDAY_AUTH_MODE = "local"` and use the corresponding Windows Python interpreter. The Windows frontend command is unchanged. Open `http://127.0.0.1:3000` or `http://localhost:3000`. This mode trusts users who can run code on the local machine. Keep both listeners private and avoid tunnels, LAN forwarding, or public reverse proxies. The backend refuses local mode when `FRIDAY_DASHBOARD_ORIGIN` is set.

### Dashboard sign-in when authentication is required

`FRIDAY_AUTH_MODE=required` is the default. Switch back and restart the same backend to restore sign-in. This setting leaves saved sessions, token configuration, encrypted data, and workflow approvals in place.

Generate a one-time code locally, using the same backend environment and data directory as the server. Paste it into **Sign in to FRIDAY** within ten minutes. The code is single-use and generating a new one replaces any unused code.

```powershell
.\.venv\Scripts\python.exe -m backend.sessions setup
```

On Debian, run this from the repository root with `FRIDAY_DATA_DIR` set to your existing backend data directory:

```bash
python -m backend.sessions setup
```

If the backend already has a configured `FRIDAY_PROFILE_TOKEN`, it also works in the single sign-in form. Keep that value local. Explicit bearer authentication remains available to local API clients when that environment variable is configured. The frontend sends a one-time code or token only in the sign-in request body.

The dashboard session is shared by all sections and survives refreshes and backend restarts. Continue using the same host name and backend data directory. A session expires after seven days at most, with a twelve-hour window that an authenticated write renews. **Sign out** revokes the current session. **Revoke all sessions** also cancels any outstanding setup code. Use a new local code to recover access.

The browser receives a Secure, HttpOnly, host-only cookie with SameSite Strict. Writes require the exact dashboard origin and a session-bound CSRF header. The backend stores only session and setup code hashes. For a future HTTPS deployment, set `FRIDAY_DASHBOARD_ORIGIN` to the exact public HTTPS origin and route `/api` through that origin. This configuration still represents one owner. Existing workflow approvals remain separate.

### Dashboard workspaces

Start in **Home** for your local-time greeting, today's recorded activity and links to pending actions. Open **Conversations** to resume a thread or start another. Use **Career** for opportunities, resumes, applications, communications and career intelligence. Use **System** for agent activity, knowledge and settings. The **Approval center** remains directly accessible. Open **Menu** on a narrow screen. Direct links and browser Back and Forward select the corresponding view, and open views retain their state when you switch workspaces.

Open **Settings → Appearance** for theme and app installation, **Settings → Security** for session and permission controls, and **Agent Activity → Diagnostics** to check the backend connection. Open **Briefings** from Home for the full notification inbox.

Open **Agent Activity → Live Activity** to inspect a recent workflow, select a specialist and follow the execution timeline. Connections animate while a specialist has a recorded tool call in progress. The timeline shows recent redacted events and the dependencies of workflows that saved a task plan. Use **Workflows** for approvals and controls, and **History** for the shared execution log. Set `NEXT_PUBLIC_FRIDAY_AGENT_ANIMATION=0` before building to disable motion in the agent network independently of the rest of the interface.

### Conversation

You can ask in ordinary language. For example, “Find and rank the 10 best internships for my profile,” then “Only remote ones,” or “Draft a resume for the second result.” Conversation interprets those requests with local Ollama and resolves references against the preceding results. Enable routine local inference and include Ollama in the planning model order. Private messages stay local. Drafting, review and final approval remain separate steps.

Ask FRIDAY to find jobs, evaluate a selected listing or the previous results, prepare resumes for shortlisted jobs, prepare an existing application, or review your career strategy. Open **Advanced** to choose a career profile, an existing application, or configured sources to refresh. Discovery uses the saved catalogue by default. **Discuss job** carries a listing from Opportunities into Conversation.

Use **Attach evidence** and **Save attachment** to upload a supported file to the local evidence library. Open **Documents** to review extracted evidence. Conversation can refer to saved evidence through the existing review tools.

Open **Conversations** to start a new thread or reopen encrypted local history. Follow-up commands can reuse the thread’s selected job, career profile, application, and previous search. Career reviews use the same scoped memory as the Career Intelligence Agent. Core deterministic commands remain available when the model is offline or its daily budget is exhausted. When a command is unclear, the interface asks for the missing selection or offers examples.

The conversation shows live workflow stages, activity, results, and the exact approval preview. Approval and execution are separate actions. To manage a run, ask for its status, pause, resume, or cancellation, then use the controls for the attached workflow. If a launch fails, retrying the same message retains its original scope and workflow identity. Job results, PDF previews, application questions, and further manual work link to the existing authenticated workspaces. Document and submission approvals stay in those workspaces.

Run backend tests, frontend type checking, and the production build:

```powershell
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

## Job discovery

Open **Jobs**. Search the employer directory by name or industry and filter by market, category, or enabled status. The starter directory includes 29 employers across the USA, India and other markets. Markets and company categories are directory tags. Check each listing for its location, eligibility, and work authorization requirements.

### Opportunities dashboard

The **Opportunities** list combines discovered jobs, eligibility, and fit. Search listing titles, companies, locations and descriptions, filter by source or listing details, and sort by eligibility and fit, recency, or title. Each page displays up to 20 listings. Open a listing to see its requirements, score breakdown, source observations, field provenance, and original posting or application links.

Try **Find remote Python internships in India** in the request box, then review the interpreted keywords, employment type, work mode, company after “at,” and location after “in.” Interpretation is local and deterministic. Unsupported phrases remain literal search terms. Save named searches or save a default view. Shortlist, dismiss, restore, or reevaluate selected listings. The **Preparation queue** is the saved shortlist for resume tailoring.

Use **Discovery run** to select up to four configured sources. With the existing manual or assisted execution policy, review the exact filters and source scope, then approve and run. Autonomous mode follows the workspace read policy. The Job Discovery Agent refreshes the selected sources using existing cooldowns and deduplication. The Job Evaluation Agent then ranks the matching catalogue using confirmed professional evidence. Choose no sources for a local catalogue run. The dashboard itself can also check private authorization details. The run requires no model provider.

Run status shows source outcomes, failures, and completed work. A failed source leaves its previous results available. Cancelling a run preserves completed refreshes. An interrupted source is shown separately so a resumed run can continue without repeating it. Use the **Employers, sources, and manual import** section to manage sources, inspect cooldowns, and import listings.

### Employer and source setup

Use **Add an employer** for local entries, or maintain the shared defaults in [config/employers.json](config/employers.json). Each entry has a stable ID, company name, careers link, industries, markets, categories, and optional board references. The directory always offers assisted visits to careers pages for enabled employers. For automated discovery, select a supported board on an employer card or add a source directly with its public identifier and, for Lever, its region. Confirm that the publisher permits automated reads for your use before adding a source. Disabling an employer blocks refreshes for matching boards or company names. Existing listings and source settings are retained.

| Source | Discovery method |
|---|---|
| [Greenhouse](https://docs.greenhouse.io/job-board.html), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) | Public board snapshots with conditional requests where supported |
| [Lever](https://github.com/lever/postings-api), [SmartRecruiters](https://developers.smartrecruiters.com/docs/posting-api) | Public postings with bounded pagination. SmartRecruiters imports list fields and links to the original posting |
| [Vansh’s internship repository](https://github.com/vanshb03/Summer2027-Internships) | Public, MIT-licensed structured list. Configure a compatible repository as `owner/repository/ref`, using a simple branch, tag, or commit identifier. FRIDAY reads `.github/scripts/listings.json` through the [GitHub Contents API](https://docs.github.com/en/rest/repos/contents#get-repository-content) and imports active, visible entries |
| [SimplifyJobs internship repository](https://github.com/SimplifyJobs/Summer2027-Internships) | Assisted browsing by default. With explicit permission to automate the repository feed, configure `SimplifyJobs/Summer2027-Internships/dev` through the GitHub adapter. The adapter reads through GitHub. [Simplify terms](https://simplify.jobs/terms) |
| [Duke University Libraries](https://library.duke.edu/about/jobs) | Employer-published RSS feed. RSS entries have unknown posting status and missing items do not mark jobs expired |
| LinkedIn, Indeed, Glassdoor, Wellfound, Handshake, Naukri, other sites | Open a platform in your browser and sign in there if required. Choose the origin and paste a job link or details you are permitted to save. FRIDAY stores the entry locally and never fetches the pasted URL |

Search configured sources by name, provider, or board ID and filter by provider or status. Select **Refresh source** to check a feed. The dashboard shows the last check, last successful refresh, next eligible refresh, and recovery guidance for failures. FRIDAY paces requests by host and honors provider cooldowns. GitHub refresh attempts are limited to one per repository source per day. Partial and failed refreshes preserve previously seen listings. Complete snapshots can mark missing postings expired and explicit deadlines can expire jobs independently.

Matching links or the same employer, title, location, and substantive description can merge listings while preserving source observations. Descriptions are rendered as text. The Job Discovery Agent reads local catalogue counts. Refreshes require a direct action in Jobs, and application submission and scheduled discovery remain outside this milestone.

### Job matching

In **Jobs**, open **Saved searches and matching preferences**. Confirm skills, project technologies, dated experience, education, and current enrollment in the Knowledge Base. Save country-specific work authorization and sponsorship answers in matching preferences. These answers use the encrypted profile vault. Use **Record explicit eligibility details** in manual import where the posting supplies them.

FRIDAY checks reported employment type and location, enrollment and graduation windows, experience, education and required skills, work authorization and sponsorship, compensation, and application deadlines. An expired deadline or an explicit conflict with confirmed information can mark an opportunity ineligible. Missing evidence, unrecognized requirements, and ambiguous eligibility remain uncertain. Eligibility describes the checks FRIDAY can support. Confirm the posting’s full requirements with the employer before relying on a result.

The default scoring weights are 55 for qualifications, 20 for role fit, 15 for geography, and 10 for work preferences. FRIDAY normalizes active weights to 100 points. Preferred skills count half as much as required skills, dated experience avoids counting overlaps twice, and job titles are compared against preferred or confirmed roles. Geographic preferences start at USA 50, India 35, and other countries 15. The strongest configured country preference gets the full geographic component, and the others scale relative to it. A small set of city hints helps rank jobs that omit the country. Hard country filters and work authorization require an identifiable country in the listing. Employer size and prestige play no part in the score. [Matching defaults](config/job-matching.yaml)

Configure excluded companies, allowed countries, cities, employment types and work modes, minimum compensation, a minimum fit score, role preferences, and scoring weights in **Matching settings**. Eligibility and your personal filters are shown separately. Configured hard filters require a supported match by default. Include jobs outside matching preferences to inspect exceptions, or choose an explicit listing status. Compensation comparisons require currency and pay period to agree. The fit sort uses eligibility and then fit score. Fit points are FRIDAY’s local estimate of alignment with your evidence and preferences. Employer ATS scores and hiring probabilities are outside that scale.

Batch evaluations reuse in-memory results until relevant listing data, confirmed evidence, preferences, eligibility dates, or settings change. Reevaluate selected listings to refresh only those evaluations. Recency and title sorts page in SQLite when eligibility and match filters permit. A cold fit sort evaluates all candidates within the current search. The standalone Job Evaluation Agent summarizes up to 100 recent listings. The combined discovery run ranks the requested scope. Private authorization checks run in the authenticated dashboard.

Optional **skill review with local Ollama** uses the existing zero-cost gateway when Ollama is configured for evaluation and model execution is enabled. Preview the exact skill labels, request a review, then approve and resume the workflow. A changed input requires a fresh review. The model receives bounded lists of unmatched requirement labels and confirmed skill labels. Suggestions are advisory and require review. They cannot change scores, eligibility, or profile evidence. Ranking works without a model.

## Resume templates

Open **Resume templates**, then import a UTF-8 `.tex` file or add the synthetic example. Give each template a name, description, and page limit. Imports that need conversion remain editable drafts. A template that passes static inspection and declares a content slot can be selected as the default or locked. [Synthetic LaTeX example](config/templates/synthetic-resume.tex)

Use **LaTeX source and conversion** to inspect the source. Highlight literal text inside the document body and map it to a lowercase slot name. The guide can also propose plain `\item` text and group standalone `\section` headings. Review the converted source and slot values before saving. For layouts that need manual conversion, keep the existing typography, margins, headings, and spacing in the source. Replace only editable text with a named slot, such as `<<FRIDAY:candidate-name>>` inside `\textbf{...}`. FRIDAY substitutes escaped single-line text and leaves the enclosing formatting in the layout.

To control section visibility and order, place an approved group at document level with `% FRIDAY:sections`, then put `% FRIDAY:section section-id` immediately before each section, and close the group with `% FRIDAY:end-sections`. Keep each marker on its own line. Initial order follows the source. Enable reordering and mark optional sections explicitly. Other sections remain required. **Preview composed LaTeX** shows the resulting source, including temporary slot or section changes made while the saved template is locked.

Each save creates an immutable version. Restoring an earlier snapshot appends a new version. Duplicating copies the latest saved version into an unlocked template with independent history. Locks protect saved layout, content defaults, and section rules. The template store is separate from profiles, AI providers, and workflows. Imported source, metadata, content, and version snapshots use the existing encrypted vault mechanism with a dedicated key. Private template files are excluded by Git ignore rules. Preserve the original template key when backing up the local workspace.

Validation reports unsupported classes, packages, commands, environment issues, and misplaced slots. Known file and command-execution constructs are blocked. Complex macros and external assets may need manual rework. The source preview shows LaTeX. The rendered review checks the saved page limit against the PDF.

### Prepare a resume for a shortlisted job

In **Jobs → Preparation queue**, select **Prepare resume**. Open **Resume preparation**, create a career profile, and choose a locked resume template or use the locked default. Career profiles have independent target roles, work preferences, and template slot mappings. They draw from the same confirmed professional knowledge base and support any profession.

**Generate resume draft** reads the selected job, recognizes explicit requirements and relevant job terms, and prioritizes confirmed evidence. It can select skills, experience, projects, education, coursework, certifications, and achievements. The before-and-after comparison links suggested wording to the exact Knowledge Base field and shows estimated keyword coverage. Missing or ambiguous requirements are listed for review. Keyword coverage describes the draft’s overlap with recognized terms. Eligibility and employer hiring likelihood are separate.

Use the confirmed wording choices or edit and save a new version. Unsupported manual wording is flagged. Confirm new facts in the Knowledge Base and regenerate to add grounded wording. A draft pins the original locked template version and retains earlier resume versions. **Preview saved LaTeX** shows the composed source using that template.

Review and approve or reject one exact content version, or mark individually reviewed versions for batch review. A stale or unsupported version blocks the entire approval batch. Edits, regeneration, and applying a rewrite each create a pending version. Content review precedes PDF approval. The Blueprint records separate future application authorization and the option to review both scopes together after document review.

Optional **Ollama wording review** uses the existing local provider gateway and exact workflow approval. Review the proposed input, approve and resume the workflow, then apply its result to the same resume version. The model chooses from quoted or mechanically formatted evidence-backed options, and the server validates the selected indices. Job description prose, template source, and private vault fields stay outside that model input. Templates, profiles, drafts and content reviews remain local. Deterministic tailoring works without a provider.

### Compile and approve a PDF

FRIDAY needs a Linux Docker engine with BuildKit and access to the local Docker socket. On Windows, Debian on WSL 2 can run the backend and compiler together. Install Debian with `wsl --install -d Debian`, confirm version 2 with `wsl -l -v`, and install Docker Engine and its Buildx plugin inside Debian. Run the backend as a non-root Debian user with approved access to `/var/run/docker.sock`. Docker socket access carries root-level privileges within Debian. [Install WSL](https://learn.microsoft.com/en-us/windows/wsl/install) · [Install Docker Engine on Debian](https://docs.docker.com/engine/install/debian/) · [Docker daemon access](https://docs.docker.com/engine/install/linux-postinstall/)

Open Debian from the repository directory so WSL uses the existing checkout under `/mnt/c`. From that checkout, create one Linux virtual environment in your Debian home and keep the Debian vault on the Linux filesystem. The Windows vault uses DPAPI and should stay in its original Windows environment.

```bash
python3 -m venv ~/.venv
source ~/.venv/bin/activate
python -m pip install -r backend/requirements.txt
install -d -m 700 "$HOME/.local/share/friday"
export FRIDAY_DATA_DIR="$HOME/.local/share/friday"
docker --host unix:///var/run/docker.sock info --format '{{.OSType}} {{json .SecurityOptions}}'
docker --host unix:///var/run/docker.sock build -t friday-resume-compiler:1 - < config/resume-compiler.Dockerfile
FRIDAY_TEST_COMPILER=1 python -m pytest -q tests/test_resume_compiler.py
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Start the existing frontend on Windows and open `http://127.0.0.1:3000`. Generate the one-time sign-in code in Debian using the same `FRIDAY_DATA_DIR`.

Load a saved master and choose **Open or convert working template** to map recognizable coursework, skill lists, experience and project bullets, certifications, and achievements. Conversion also recognizes literal entry titles in supported custom heading macros, including multiline calls and pipe-separated certification names. Dates, subtitles, and formatting arguments stay fixed. The default tailoring mapping keeps entry titles with their original descriptions. FRIDAY opens a ready version if one exists or converts an untouched linked draft in place. The converted copy defaults to one page. Use **Preview saved PDF** to check the saved result before locking it or making it the default. The original stays in its private library. Automatic conversion preserves the original source when the original slot values are reapplied. Manual selection remains available for layouts the converter cannot safely recognize.

The offline compiler supports multiline `geometry` options and the safe formatting commands used for pipe-separated lists and framed banners. Rebuild the compiler image after updating. A small horizontal warning is accepted only for a byte-identical, full-width framed paragraph from the pinned master. Editable overflow, vertical overflow, and larger warnings remain errors. PDF validation allows only an internal page view as an opening action.

### Inspecting application forms

In Debian on WSL 2 with WSLg, install the distribution's free Chromium and Playwright's runtime library once with `sudo apt-get install --no-install-recommends chromium libatomic1`. The existing backend requirements install the Playwright Python package. FRIDAY uses the distribution browser with its sandbox enabled, so a separate Playwright browser download is unnecessary. Run the backend as the regular Debian user with access to the WSLg display. Docker is used for resume compilation and is optional for form inspection.

In **Applications**, open a record and check its displayed link. Confirm the employer and platform allow automated read-only inspection, then select **Start browser inspection**. The visible preview shows the isolated copy. The dashboard lists fields, required markers, possible mappings, and local answer availability. It shows the current status and lets you cancel. **Take over in my browser** ends the inspection and opens the original link separately.

The service checks robots rules and retrieves only the selected public document. The preview has scripts and network access disabled. JavaScript-only, embedded, gated, redirected, or unsupported forms require manual browsing. Multi-step detection covers markers on the current document. The preview closes after five minutes. Reopen the record to see the latest persisted status after a restart. Interruptions require a fresh inspection and report details are held in memory. No answers or documents are transferred to the site.

Select **Prepare filled local preview** to populate supported controls with confirmed values and attach the exact approved PDFs. Review the visible Chromium window and the dashboard's unresolved list. Numbered sections already present in the same form can be revealed locally. Use **Refresh filled local preview** after changing any answer or approval. Locking Applications or changing records closes the active preview.

For an assisted handoff, review the destination and authorize use of the prepared answers and attachments. FRIDAY rechecks them and opens the employer page in a separate tab. Complete any entries or uploads yourself using the approved PDF downloads as needed. The automated preview has no connection to the employer form and cannot submit it.

### Submitting to a compatible portal

Live submission is disabled by default. Enable an exact origin only if the portal operator permits automation and implements the contract below. Set `FRIDAY_LIVE_APPLICATION_ORIGINS` in the backend environment to a comma-separated list of exact public HTTPS origins, with no paths or trailing slashes.

1. Open the filled local preview for the selected application.
2. In **Live application submission**, confirm the portal permits automation and select **Review live submission**.
3. Review the destination, answers, exact PDF hashes, and omitted fields. Required fields must be resolved. Explicitly authorize and select **Submit authorized application**.
4. Check the saved outcome and receipt. For uncertain results, check directly with the portal. FRIDAY will block another automated attempt. Cancellation and the emergency stop can prevent dispatch before the request begins. Once it begins, the portal may already have received it.

The compatible portal provides a public HTML page and accepts submission at that exact URL. It exposes one form with `data-friday-application="1"`, `method="post"`, `enctype="multipart/form-data"`, and `action=""`. Use named native controls with visible labels. Select options use their displayed text as values. Radio groups use `yes` and `no`, and a checked standalone checkbox uses `on`. Supported steps are already present as consecutive numbered `data-step` sections. Optional unanswered controls are omitted. Authentication, hidden state tokens, consent, embedded frames, and JavaScript-driven transitions require manual handling.

The portal reads the `Idempotency-Key` request header, processes each key once, and returns one of these JSON responses. The two IDs are UUIDs. The request ID must echo the header.

| Result | HTTP status | Body |
|---|---:|---|
| Confirmed | 201 | `{"request_id":"<uuid>","receipt_id":"<uuid>"}` |
| Definitively rejected | 422 | `{"request_id":"<uuid>","status":"rejected"}` |

The backend uses verified TLS and does not follow redirects. Other outcomes become uncertain after transmission starts. General Greenhouse, Lever, and Ashby forms continue to use inspection and manual handoff.

### Running application batches

In **Applications**, create or load a batch. For each job, open its filled preview and review the live submission, then choose **Save current submission review**. For an assisted job, choose **Add current application for manual review**. The batch details show the saved destination, answers, approved versions, and unresolved requirements.

Open each saved review and select the exact rows you want to authorize. Authorize those rows, then choose **Start or resume authorized applications**. Authorization applies only to the selected revisions. A changed document, answer, record, or destination requires a new review. An uncertain delivery remains blocked. Paused runs and interrupted processes require an explicit resume. Cancellation stops new sends and cannot recall a request already transmitted.

Set `FRIDAY_APPLICATION_DAILY_LIMIT` to 1–100 attempts per UTC day (default 10) and `FRIDAY_APPLICATION_CONCURRENCY` to 1–4 active dispatches (default 2). Both limits apply across batch and individual submissions in the local backend. A quota pause preserves pending work for a later resume. The assisted queue can open the employer page and download the current approved PDFs. Record a manual submission only after completing it yourself.

| Platform | Application coverage |
|---|---|
| Portals implementing the submission contract above | Automated with exact-origin opt-in and per-job approval |
| Greenhouse | Assisted where the hosted form permits inspection. The submission API requires a Job Board API key. [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html#submit-an-application) |
| Lever | Assisted on supported hosted forms. Custom submission requires a site API key. [Lever Postings API](https://github.com/lever/postings-api#apply-to-a-job-posting) |
| Ashby | Assisted on supported hosted forms. API submission requires credentials with `candidatesWrite`. [Ashby submission API](https://developers.ashbyhq.com/reference/applicationformsubmit) |
| Restricted, gated, or unsupported employer workflows | Manual handoff |

### Ordinary employer forms

Applicant-side browser access and employer-side API write permissions are separate. An ordinary applicant does not need an employer API key to complete a public form. Public visibility also does not establish permission for automated submission.

For explicitly permitted sites, `FRIDAY_BROWSER_DISCOVERY_ORIGINS` accepts exact HTTPS origins. Choose **Inspect script-rendered fields on a configured site** when a public form uses inline JavaScript. Chromium runs those scripts without applicant data, cookies, external resources, or network access. The offline preview can review finite ARIA choices and already-loaded tab panels. External scripts, API-backed widgets, and steps that require a live network transition remain assisted.

After confirming permission and the actual submission behavior, configure an ordinary multipart HTML form by its exact application URL in `FRIDAY_NATIVE_APPLICATIONS`. This setting describes the site's existing action and success marker. It does not require site changes. Omit `action` when the form submits to its own page.

```json
{
  "https://careers.example.com/jobs/sample/apply": {
    "action": "https://careers.example.com/jobs/sample/submit",
    "confirmation_id": "application-confirmation",
    "confirmation_text": "Your application was received."
  }
}
```

The action must be on the same origin. FRIDAY checks the exact page, approved PDFs, confirmed answers, robots rules, and form-action policy. The dashboard requires explicit transfer authorization and separate submission authorization, including for batch items. The backend sends a single pinned HTTPS multipart request. It treats only the configured HTML confirmation as success. Redirects, missing markers, and ambiguous outcomes remain uncertain and cannot be retried. Forms requiring credentials, hidden state or CSRF handling, consent, or custom submission behavior use manual handoff.

Read-only inspection found native fields and a file input on the sampled Greenhouse application, plus custom choice and upload controls in the public form. The Lever demo exposed native resume and contact fields alongside scripted location and resume parsing. The sampled Ashby application delivered a JavaScript shell without native form fields, and its posting included a privacy acknowledgement. These observations describe individual pages and confer no submission permission. [Greenhouse sample](https://job-boards.greenhouse.io/ncinoinc/jobs/4402387009) · [Lever demo](https://jobs.lever.co/leverdemo31341/1e54d1b5-9cf5-47fa-b9d0-8ff9202f68a8/apply) · [Ashby sample](https://jobs.ashbyhq.com/notion/a31cd66b-1729-4ba9-9fb7-bf9099ed01e6)

For a Windows backend with an existing Windows Docker client backed by a Linux engine, use the same local pipe that FRIDAY uses:

```powershell
Get-Content -Raw config/resume-compiler.Dockerfile | docker --host npipe:////./pipe/docker_engine build -t friday-resume-compiler:1 -
$env:FRIDAY_TEST_COMPILER = "1"
.\.venv\Scripts\python.exe -m pytest -q tests/test_resume_compiler.py
```

The image installs LaTeX packages, Latin Modern, CM-Super, and Debian's Source Sans Pro files at build time. Rebuild the image after updating FRIDAY to use Source Sans Pro offline. FRIDAY uses the local Docker socket and requires the prebuilt image, Linux seccomp, and container resource limits. Each render uses the original locked template and escaped values, with a read-only container, no network or host mounts, and a temporary in-memory work directory. Shell escapes and on-demand package downloads are disabled. [Debian TeX Live font package](https://packages.debian.org/bookworm/texlive-fonts-extra)

Use **Compile PDF**, **Preview PDF**, and **Approve this rendered PDF** after content review. Download the exact PDF or LaTeX used for that render. The review displays the actual page count. If text exceeds the page limit or a LaTeX box, choose shorter confirmed wording or omit a slot, save a new version, and compile again. FRIDAY preserves the locked formatting and leaves all content changes for explicit review. A new render, draft edit, or template revision invalidates prior rendered approval. Rendered documents remain in the encrypted local vault. Downloaded copies are ordinary files in the selected folder.

### Compare and manage resume versions

Open **Resume templates → Master resumes and LaTeX import** to import a private UTF-8 `.tex` file into the encrypted master library. Create a working template from it and select literal wording for editable slots. FRIDAY checks that the converted source reproduces the imported master before tailoring. Lock the working template and select it as the default or on the relevant career profile. To replace a master, select it in the same panel and upload a new revision. Create or update its working template and select the new locked revision before generating a new draft. Older masters and linked drafts remain available for comparison. Standalone working-template import is still available for sources that already have FRIDAY slots. The offline compiler supports pdfLaTeX's `sourcesanspro` package, Letter geometry, custom text wrappers, compact spacing, and coloured small-cap headings. External assets and file-backed commands remain blocked.

In **Resume preparation → Tailoring policies**, load the global policy or a career profile's full override. Use the one-page starter settings and explicitly confirm and save them to activate adaptive tailoring. Existing workspaces retain standard tailoring until a policy is saved. A career profile can inherit the global policy. Feedback produces a proposal and requires confirmation before saving. Custom `prefer:` and `avoid:` lines affect selection of evidence-backed wording. `note:` lines are review notes. Restore a saved policy as a new revision.

In **Knowledge base**, add measured accomplishments to experience, project, or achievement entries. Confirm the exact value, unit, measurement, outcome, and action. FRIDAY can use that measurement in XYZ-style wording without recalculating its value. Unmeasured content can prompt questions in Resume preparation. Tailoring uses the stricter saved page limit, changes wording only in editable slots, and reorders only sections the template and policy both allow. Long or unavailable evidence and incompatible template rules may still need manual review. Original static text remains available for review and is preserved.

Relevant policy, master, template, and evidence changes can make a resume stale. Regenerate or create a draft from the current locked template and review the new PDF. Applications flag stale attached resumes and keep the existing association until you choose a newly approved PDF.

Find drafts by career profile, company, and target job in **Resume preparation**. Choose a revision from **Version history**, then choose **Compare against** and open **Compare PDFs side by side**. The original preview is compiled from the pinned template's original saved values. It remains available when you edit, restore, or duplicate the tailored resume. Comparison marks added, removed, and changed wording and shows the order of visible sections. A template can permit section movement while keeping its formatting locked. Each move saves a new pending version.

The review shows evidence references, unsupported wording, changed evidence, keyword coverage, and extracted PDF text checks. The before-and-after estimated fit uses FRIDAY's existing matching weights and the confirmed skill terms visible in each version. Geography, role and work preferences are held fixed across the pair. Qualifications that require information beyond the visible confirmed skills receive no document credit. Employers' ATS scores are unavailable. Retained original claims and static text outside managed slots require human review. Local text extraction is a check on the generated PDF.

Duplicate any saved version into a new draft or restore a historical version as a new pending revision. Neither copies approval. To delete a historical version and its render, check the explicit confirmation in the history panel. The current revision is protected. Preview each PDF before marking it for batch review. FRIDAY checks the entire batch before storing its approvals and rejects the batch if any selected render has changed. Page-limit failures, missing extractable text, unsupported claims, stale evidence, or a changed target listing block final approval. Regenerate legacy drafts without a listing snapshot and review their rendered documents again.

Future application workflows can resolve an exact authorized document through the protected `GET /api/tailoring/approved-documents/{job_id}/{draft_id}/{version}/{render_id}` endpoint or the same backend method internally. A successful lookup returns the approved PDF bytes. A mismatch or stale approval returns an error. The approval covers the draft content, locked template revision, PDF bytes and target job. Application submissions require separate authorization.

### Prepare a job or batch

Choose **Prepare documents** on a listing, select up to six listings in Jobs, or open **Workflows** and enter “Prepare resumes for shortlisted jobs.” Supported commands use a selected-job or shortlist scope. Select a career profile for the batch, or let FRIDAY choose the only configured profile or the unique closest match by target-role phrase. An ambiguous profile or unavailable locked template is reported for that job.

Plan the batch, review the target jobs, career profiles, and template revisions, then approve the preparation preview and resume the workflow. The Job Evaluation Agent checks each target and the Resume Tailoring Agent generates review drafts and PDFs locally. The queue records each job's progress and failures independently. Pause, resume, or cancel from Workflows. Use **Refresh document status** to see approvals and newer versions after editing. Retrying the same job, career and template scope reuses the prepared draft and any current renders. Regenerate explicitly to incorporate newly confirmed evidence.

Open the prepared documents from the report. Resume and cover letter approvals are separate from permission to run preparation. The cover letter uses confirmed statements and a fixed one-page LaTeX layout. Edit it by retaining, reordering, or omitting confirmed statements, then save a version and compile its PDF. Unsupported paragraphs require revision before approval. Preview each PDF before individual approval or before adding it to a batch. Editing, regenerating, or recompiling a document requires review of the new version or output.

The protected `GET /api/tailoring/approved-cover-letters/{job_id}/{draft_id}/{version}/{render_id}` endpoint returns the exact approved cover letter PDF. The preparation report supplies the current version and render ID for each document. The preparation workflow and cover letter generation run deterministically without a provider. Optional resume wording review continues through its separate approved loopback Ollama workflow.

### Applications submitted elsewhere

In **Applications**, open **Record a manually submitted application**. Use an existing job, a public job URL, or a status link with a role title. Confirm the submission date and status, and choose the exact submitted resume when available. To enter a historical render through the API, provide its draft, version and render IDs for the selected job. A Conversation command such as **I applied to this job on YYYY-MM-DD** also records a submission after you select the job. Keep private status links and application references in the protected Applications form.

Explicitly enable monitoring for a permitted public status page if it presents a clearly labelled application status. The existing alerts schedule checks up to three due records per run, with a 24-hour interval per record. Checks use pinned public HTTPS and respect robots rules. Tokenized links and authenticated, CAPTCHA-protected, or unsupported portals use manual status recording. Authorization and CAPTCHA challenges pause public checks. You can pause monitoring from the application record.

Gmail reconciliation uses the existing verified-reference rules. Without strong matching evidence, review the proposed match locally. External status observations share the tracker, analytics, next actions and briefings with other applications. The tracker uses the time it observed a portal status for activity history. Response-time metrics use dated recruitment messages. The tracker stores the private link and optional reference encrypted on the owner host and omits them from analytics, conversation history, notifications and cloud sync.

## Application preparation

Choose **Prepare application** from a listing or open **Applications** and select a shortlisted job. FRIDAY reopens an existing record for the same listing, including known listing merges. Choose a career profile if the available profiles do not give a clear match. Set the target country when the posting is ambiguous, and select the standard fields required for this job.

Use **Plan application preparation**, approve the Application Agent preview in Workflows, and resume the run. The agent can attach a unique current approved resume and cover letter for the job and career profile. When several approved PDFs are available, choose the exact versions in Applications. Refresh readiness after updating a document or answering a question. Readiness reflects the tracked questions, current document approvals, and the existing eligibility checks. It is a local preparation result.

Standard fields are read from confirmed profile and professional records. Work authorization and sponsorship require a matching country and current confirmation. Missing, conflicting, and expired details appear in the **Application review queue**. Add screening questions as needed. Suggested professional evidence is available for review before you write and confirm an answer. Handle legal declarations, agreements, and consent requests manually.

In the **Answer bank**, save a reusable answer draft, optionally limit it by country, employer, role, or career profile, then confirm the saved revision. For the same question, a matching narrower scope takes priority. Competing answers with incomparable scopes require review. Edits create a new revision that needs confirmation. Adding evidence IDs ties confirmation to the current confirmed evidence. A validity date or a change to cited evidence can make an answer outdated. Withdraw an answer to remove it from retrieval while keeping its revision history.

Application questions, answer text, and revisions stay encrypted in the local vault. Standard profile values are read in place. The Application Agent uses deterministic local preparation through the existing supervisor approval and audit controls.

## Gmail recruitment review

In **Applications**, open **Recruitment email**. At final onboarding, enable the Gmail API in your Google project and configure a Web application OAuth client with the exact redirect URI `http://127.0.0.1:8000/api/communications/gmail/callback`. Save its client ID and secret in FRIDAY, prepare the authorization link, and finish consent in a normal browser. FRIDAY requests only `gmail.readonly`. Google Workspace policy or restricted-scope verification can affect access. For an external app in Google's Testing mode, Gmail refresh tokens can expire after seven days. [Google server-side authorization](https://developers.google.com/workspace/gmail/api/auth/web-server) · [Google OAuth token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)

**Synchronize Gmail** starts with a recruitment-keyword search covering the previous 90 days, then processes new messages from Gmail history. Large pages take multiple runs. An expired history cursor restarts the same 90-day search. Saved reviews survive interruptions and local disconnects. To remove Google's grant, also revoke the app from your Google account. [Gmail synchronization](https://developers.google.com/workspace/gmail/api/guides/sync)

FRIDAY classifies mail and extracts explicit dates locally. Verify dates, timezones, and requested actions in Gmail. Automatic status updates require a single submitted application, its exact receipt and role title, and an authenticated sender on the employer's known domain. Other matches, including messages from shared ATS domains, can be confirmed or dismissed in the review queue. Recruitment status is separate from proof of submission. Credentials, subjects, and extracted details use the local application vault. The sync reads message text in memory and discards it after extraction. The Communication Agent receives queue counts. FRIDAY does not open email links, retrieve attachments, send mail, or pass mail to model providers.

## Recruiter outreach and follow-ups

Open **Recruiter outreach and follow-ups** in **Applications**. Choose an application, supply the confirmed recipient and any known recruiter name, and generate an email or LinkedIn draft. FRIDAY uses the saved role and employer and can include relevant confirmed professional evidence. Review the recipient, subject, and body before approving. Edits create a new revision and clear the earlier approval. For LinkedIn, copy the approved text, send it in LinkedIn yourself, and record the send in FRIDAY.

Follow-up reminders are calculated from the recorded submission or last recorded send. Set the interval, snooze the reminder, or close the conversation. Replies that reference a FRIDAY Gmail message, recruitment outcomes linked to the application, possible matches under review, and unresolved sends pause follow-ups. Gmail follow-ups require a completed incremental inbox sync within the previous 15 minutes. FRIDAY cannot detect conversations that took place outside its Gmail tracking. Mark those conversations closed when appropriate.

At final onboarding, use a distinct Google Web application OAuth client for sending, with callback `http://127.0.0.1:8000/api/communications/gmail/send/callback`. Connect it to the same mailbox as read-only Gmail. The send grant requests `gmail.send` and Google account email verification. Draft approval and the **Send approved Gmail message** action are separate. Gmail acceptance provides a provider receipt. It does not verify delivery to the recipient. For an uncertain send, use **Check Gmail Sent without resending**. A missing or ambiguous match stays uncertain. [Google OAuth](https://developers.google.com/identity/openid-connect/openid-connect) · [Gmail sending](https://developers.google.com/workspace/gmail/api/guides/sending)

## Interviews and Google Calendar

Open **Interviews and deadlines** in **Applications**. Review dates from recruitment email after matching the message to an application, or create an event manually. Confirm both start and end times and enter an IANA timezone such as `Asia/Kolkata`. Use an explicit UTC offset for repeated times during daylight saving. FRIDAY stores UTC timestamps and shows upcoming items in the browser's local timezone. Preparation briefs use saved job information and confirmed evidence.

At final onboarding, enable Google Calendar API in a Google project and configure a separate Web application OAuth client with redirect URI `http://127.0.0.1:8000/api/communications/calendar/callback`. FRIDAY requests `calendar.events.owned` plus verified account identity. It reads availability on the connected primary calendar and creates private events with optional popup reminders. Each external change requires an exact preview and explicit authorization. FRIDAY sends no attendee invitations. Availability can change after the conflict check. [Google Calendar event permissions](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert)

For an uncertain outcome, use **Check outcome without repeating the change**. FRIDAY reads the existing event using its stable ID. If the result cannot be verified, the record stays uncertain. Events modified externally require manual review. Rescheduling or cancellation here affects the personal calendar entry. Confirm changes with the recruiter separately.

## Background scheduler

Open **Workflows → Background scheduler** to select tasks, set intervals and priorities, and choose a timezone and quiet hours. Scheduler tasks start disabled. To run them, enable the tasks, resume the scheduler, and set the supervisor to **Autonomous** with workspace reads allowed. You can pause scheduling separately or use the supervisor emergency stop. A pause prevents further work at the next guarded step.

Discovery refreshes enabled sources through their existing permissions and provider limits. With adaptive discovery enabled, each source uses recent dated postings grouped by inferred region to favor recurring hours. Sparse, undated or date-only feeds use the configured interval. Gmail monitoring uses the existing read-only connection. Notices for interviews, assessments, and deadlines appear within three days, with a one-day catch-up window for missed dates. Due follow-ups appear in the same local alert list.

The preparation task selects shortlisted jobs above the configured estimated fit and creates pending resume and cover-letter text drafts when a career profile and a locked template apply. Open **Resume tailoring** to review them. Existing rendering and approval steps still apply. The scheduler runs while the backend is active. After downtime it resumes overdue work without replaying every skipped interval. It limits concurrent work, defers preparation when the host reports high load, and counts attempts against per-task daily UTC budgets.

## Briefings and notifications

Open **Briefings and notifications**. The opening briefing shows relevant listings first discovered since your previous visit. The first briefing covers 24 hours. The greeting uses the browser timezone unless you select a notification timezone. It uses your confirmed preferred name or full name when available.

The inbox shows strong estimated job matches, deadlines, tracked recruiter replies, interviews, and a consolidated manual-intervention notice. Each entry can be marked read, marked unread, or dismissed. **Check for new notifications** runs a local check against saved records. For recurring updates, enable **Generate alerts and briefings** in the background scheduler. Quiet hours delay new notifications. Daily and weekly reports appear at the first permitted check after their configured local time. After downtime, FRIDAY creates the latest eligible report for each cadence.

Reports count recorded discovery, application records, submissions, and matched recruitment messages for the displayed period. Pending work and upcoming actions are snapshots taken at report time. Links open the existing review areas. Notifications stay in the local dashboard and do not send email or push messages.

## Agent memory

Open **Workflows → Agent memory** to manage encrypted local memory. Conversation notes use a temporary thread ID. Decisions and corrections are private notes. Preferences and review procedures use structured choices. Confirm those choices and references to professional evidence or approved answers explicitly. The knowledge base, answer bank, profile and workflow approvals remain the authoritative records.

Choose a career and conversation scope for local specialist reviews. Recall checks the agent and task, ranks more specific entries first, and withholds conflicting or outdated entries. The specialist report shows how many entries were in scope. Agent recall returns structured choices and source references without note text or answer values. The authenticated owner can inspect note text in the memory panel. Scoped answers that require country, employer, or role context stay in the answer bank.

Completed local workflow capture is off until enabled. Capture saves the workflow type, specialist roles, and applicable career scope. Temporary entries default to seven days and persistent entries to 180 days. Expired records are hidden from recall and removed on memory maintenance. Disabling memory stops capture, edits, and agent recall while owner export, deletion, and reset remain available. Keep exported JSON private.

## Adaptive learning

Open **Workflows → Adaptive learning** and enable feedback capture to start collecting signals. Review a preference at global, career, or task scope. Supported settings are job work mode, resume summary, application review order, outreach message style, and specialist review pause. You can record an explicit choice or review patterns from your actions. One observed action is tentative. A repeated pattern or an explicit choice can be reviewed for approval. Conflicting signals require acknowledgment.

Learning shows the reviewed evidence and version history. Apply changes explicitly, or restore the previous revision. Pausing learning stops capture and new approvals. Previously approved preferences stay active until rolled back. Resume summary learning needs an existing tailoring policy and uses its version history and validation. Use the career link in **Adaptive learning** to scope job ranking and shortlist feedback to that profile.

The evidence records typed signals. Job feedback uses the listing's recorded work mode. Resume feedback uses summary visibility and review decisions. Application and communication feedback records that a correction or style change occurred. Drafts, answer values, and message content remain in their original stores. Learning cannot add professional qualifications or authorize sending, submission, or cloud generation.

## Application outcome analytics

Open **Workflows → Application outcome analytics**. Select an inclusive UTC date range, choose a comparison, and run the report. After the first run, select a filter value to narrow the view. Compare career profiles, recorded role titles and locations, employer directory industries, employers, discovery sources, submitted resume versions, or tailoring strategy.

Funnel and weekly bars show the first recorded occurrence of each stage per listing. They include matched recruitment activity even when FRIDAY lacks a confirmed submission time. Rates use submissions made in the selected period and matched outcomes observed through report generation. Automatic acknowledgments count separately from substantive replies. Interview conversion measures recorded invitations or scheduling messages. Median response time uses submissions with a timed reply. Pending submissions have neither a recorded rejection nor an offer.

Source uses the earliest automated observation when available, otherwise the manual listing. Region uses the application country where available and recorded listing locations otherwise. Industry comes from an unambiguous employer directory entry. Profile scope includes only listings associated with that profile. Manual submissions and submissions made before analytics may lack a verified resume and tailoring strategy. FRIDAY records the exact resume version and pinned policy when it dispatches a PDF. It does not infer a prior upload from the documents currently attached to an application.

The Career Intelligence Agent shows a local 90-day submission summary, and the weekly career report includes its own dated cohort. Comparisons with small samples remain descriptive. Interview recommendations require at least ten submissions with 30 days of observation in each eligible group and a clear statistical separation from peers. Missing replies, role differences, and other factors can explain observed associations. Review outcome evidence in Adaptive learning before recording a preference you want to approve.

## Skill gaps and career recommendations

Open **Workflows → Skill gaps and career recommendations**, then choose a career profile and analyze its saved target roles. An explicit role filter replaces the saved roles for the report. Optional location and industry filters use recorded locations and employer directory entries.

Reports use up to 1,000 recent, non-expired listings with active automated discovery observations within the last 90 days. They count explicit required and preferred skills once per listing. The counts describe this sample. The report distinguishes a missing record, a record requiring evidence review, a confirmed entry, and a capability demonstrated through a confirmed project or independent experience. The underlying professional evidence is shared across career profiles. Goals and target-role analysis are scoped by profile.

Learning and project roadmaps need a repeated skill and at least three relevant listings with readable skill requirements. Adjacent roles need recurring overlap in multiple listings. Credential suggestions come from explicit listing mentions and prompt you to verify the issuer, requirements, fees, and availability. Resume review flags evidenced capabilities absent from visible editable slots in relevant drafts and shows exact-version outcomes where recorded. Those outcomes provide context for review.

Track a suggested roadmap or create a goal, then update completed milestones. Completing milestones queues the qualification for a separate review. Use a matching confirmed Knowledge Base entry, or explicitly attest that you acquired a new skill to add it without a proficiency level. Existing unconfirmed entries and credentials require Knowledge Base review. Revoked or removed evidence makes a linked goal eligible for review again.

The local Career Intelligence Agent summarizes the selected career scope. Weekly briefings show aggregate skill-gap coverage for up to ten configured profiles with target roles. Guidance stays local and uses no model calls.

## Personalized career reviews

Open **Workflows → Personalized career reviews**, choose a career profile, and ask a question such as “Which skills should I learn next?” or “How should I improve my resume?” The supervisor recognizes career strategy, skills, outcomes, opportunities, resumes, and interview practice. The recognized topic prioritizes the review. The selected profile and any matching memory thread define its scope. Review the execution preview and resume the workflow if your execution policy requires approval.

A saved assessment brings together confirmed evidence coverage, profile preferences, approved work-mode learning, discovery demand, recent application outcomes, and learning goals. It compares rolling counts with the previous assessment and flags changed preferences. The weekly briefing scheduler saves one assessment per configured profile per reporting period, up to ten profiles with target roles. An interrupted run can resume with the same assessment identity.

Track a recommendation in the action plan to keep a dated history of planned, in-progress, and completed work. Actions are for local tracking. Use the linked Knowledge Base, tailoring, or application workspace to make changes under its own approvals. Existing confirmed progress and updated job requirements influence the next review.

Interview practice uses the selected application's explicit requirements and confirmed material from its interview brief. Feedback flags wording cues for context, personal contribution, outcomes, and the stated requirement. Practice answers stay in the request and are discarded after evaluation. Saved assessments and action plans are encrypted in the local application vault. The workflow makes no model or external API calls.

## Workflows

Open **Workflows**. Select **Career review** to run all six specialists, or select a single specialist. Review the action preview when prompted, then approve and resume. Expand each specialist's report to see tool results and deferred actions. **Sum** and **Maximum** are available as local sample workflows.

| Mode | Review required |
|---|---|
| Manual | Every workflow |
| Assisted (default) | Workspace summaries and all model requests |
| Autonomous | All model requests. Permitted local reads may run without review. |

Set the mode, permissions, maximum attempts and tool calls, and approval lifetime under **Autonomy and permissions**. Each approval applies to a single workflow and preview revision. You can reject a request or revise the numbers or model destination on a numeric preview. Revisions require a new approval. Expiration cancels an unexecuted request, and approval alone leaves the workflow paused until you resume it.

| Specialist | Available now | Deferred |
|---|---|---|
| Job Discovery | Review preference coverage and counts from the local job catalogue | Scheduled discovery |
| Job Evaluation | Summarize recent local listings by eligibility and fit using confirmed professional evidence | Private authorization checks are available in Jobs |
| Resume Tailoring | Review résumé inventory and evidence categories | Tailoring and generation |
| Application | Review profile preferences and résumé availability | Application preparation and submission |
| Communication | Review experience and project evidence and summarize the local recruitment queue | Message drafting and sending |
| Career Intelligence | Review evidence coverage across core professional categories | Recommendations |

LangGraph runs planning, execution, validation, and completion. One workflow can run at a time, with a 10-second active-session budget. The latest checkpoint, approvals, and execution history survive a restart. After an abrupt stop, FRIDAY reconciles a stale lease when the app reopens or the workflow is next inspected. The dashboard supplies a request ID so resending a start request returns the existing run. Model workflow API requests require this ID.

**Emergency stop** persists across restarts and revokes active workflow leases. Releasing it leaves paused runs at their checkpoints for manual resumption. Local read-only stages can resume within their limits, preserving completed specialist reports. If FRIDAY loses a lease, gets interrupted, or loses a usable response after reserving a model dispatch, it marks delivery as uncertain and prevents that workflow from resending. A request already in flight cannot be retracted.

The execution history records decisions, approvals, tool calls, provider usage, errors, and outcomes using fixed fields. It excludes prompts, raw provider responses, credentials, and vault values. The journal and checkpoints use the local single-user SQLite database and rely on operating-system permissions. Hosted tracing, application submission, email sending, and other external writes remain disabled.

## AI provider settings

Open **AI provider settings**. Select Gemini, Groq, OpenRouter, or Ollama and enter a model ID and timeout. Each cloud provider has its own encrypted key. Leave a key field blank to keep the saved key, or use **Remove saved key** to remove the local copy. Revoke the original key through the provider when needed.

Saving settings makes no network request. **Test connection** checks provider or model metadata and shows quota information where available. It sends no prompt or profile data. Ollama uses the fixed loopback address `127.0.0.1:11434` without a key and checks for an installed model. FRIDAY does not install Ollama or pull models. Run a trusted local Ollama daemon with cloud features disabled before using it for private workloads. [Ollama local-only configuration](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

For the Debian WSL backend on an RTX 4050 with 6 GB VRAM and 16 GB system RAM, `qwen3:4b` was verified on CUDA with a 4096-token context, one loaded model and one parallel request. Run Ollama in the same Debian environment with `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`, `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_MAX_LOADED_MODELS=1` and `OLLAMA_NUM_PARALLEL=1`. Pull `qwen3:4b`, save it under **AI provider settings** with a 30-second timeout, and include Ollama in the evaluation route. With local generation enabled, FRIDAY can warm the installed model in the background on startup. It also warms on demand before dispatch when the model may be cold, with a separate load deadline and two-minute idle residency. Warm-up uses loopback and sends no prompt. The Debian user unit for this workstation is `friday-ollama.service`. [Ollama model page](https://ollama.com/library/qwen3:4b)

To rerun the real local smoke tests with an installed model and the existing compiler, use `FRIDAY_TEST_OLLAMA=qwen3:4b FRIDAY_TEST_COMPILER=1 python -m pytest -q tests/test_routing.py tests/test_resume_tailoring.py -k real_ollama`. The fallback test injects a free-route quota failure and uses real Ollama for the fallback. Resume wording reviews from before M10.2 may require a fresh review because the input format and approval digest changed. Already approved PDFs keep their existing document approvals.

Configure fallback order separately for planning, extraction, and evaluation. Routes must support structured output and a sufficient context window. For Gemini, verify the saved key's project and model in Google AI Studio, then choose **Confirm Gemini free-tier project**. FRIDAY saves that confirmation for the current configuration. Changing the model, timeout, or key clears it. Remove the confirmation if the project's billing tier changes. Gemini quota exhaustion pauses generation. Groq remains ineligible when its billing tier cannot be verified. An OpenRouter route requires an exact `:free` model, explicit zero prices, and free-tier account metadata. Requests set a zero-price ceiling and disable OpenRouter provider fallbacks. Provider-reported charges pause that configuration. [Gemini billing guide](https://ai.google.dev/gemini-api/docs/billing) [Gemini model pricing](https://ai.google.dev/gemini-api/docs/pricing) [Groq rate limits](https://console.groq.com/docs/rate-limits) [OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)

Usage shows metadata checks and generation attempts separately for the current UTC day. Token totals and reported costs are shown when the provider supplies them. Daily request budgets, retry limits, context limits, and the public response cache are configurable. Transient failures trigger cooldowns and eligible fallback; when no route is available, a routed workflow pauses and can be resumed. Prompts and cached responses stay out of SQLite. The in-memory cache accepts only validated responses to context marked public.

To run a model sample, enable **Allow approved model samples** in Workflows, select a numeric objective and destination, then approve the exact preview and resume. Gemini and OpenRouter samples also require **Allow approved public samples on Gemini or OpenRouter** and the selected provider in the planning route. An approval permits one dispatch to the shown model and provider configuration. It covers only the reviewed numbers and grants no fallback to another destination. FRIDAY checks eligibility, permission and usage limits again at dispatch. Private review stays on local Ollama, and deterministic workflows remain available.

Configuration, quotas, and costs are stored locally. Keys use AES-GCM with a DPAPI-protected key file on Windows. The local OS account, backend process, and any loopback Ollama daemon must be trusted.

## Guided onboarding

Open Guided onboarding in **Settings → General**. Complete the missing fields, review the named skills with the selection controls, and edit or remove evidence on the same page. Expand the supporting evidence section to upload a document or map a saved LaTeX master.

Final confirmation requires a name, email address, country of residence, target roles, employment types, work modes, and at least one professional entry. Use **Review and confirm** to save your decisions together. Uploads and other fields are optional. Profile edits after confirmation require a new final review.

## Profile and document data

The profile database is stored at `data\profile.sqlite3`. Documents and their metadata are stored under `data\documents\` and `data\documents.sqlite3`. PDF, DOCX, TXT, Markdown and LaTeX source files up to 10 MiB are supported. Text extraction is deterministic; extracted values are candidates and require review before they change the profile. Scanned PDFs have little or no selectable text, and OCR is not included.

Professional entries use the existing profile database and cover education, skills, experience, projects, certifications, awards, languages, leadership, achievements and professional links. Entries can be searched and retrieved deterministically through protected knowledge endpoints. Evidence references distinguish self-reported information from document- or link-backed information; user confirmation does not mean independent verification. Deleting a source document removes its evidence references without deleting the professional entry.

Document files, extracted text, filenames and candidate evidence are encrypted with AES-GCM. The profile and document encryption keys are stored separately at `data\private\vault.key` and `data\private\documents.key`. On Windows, each key file is protected with DPAPI for the current Windows user. Back up the complete `data\` directory and retain access to the original Windows account and DPAPI context; losing a key or that context makes the corresponding encrypted data unrecoverable.

Run the Python backend on loopback. The dashboard session protects the profile, onboarding, documents, knowledge, and other workspace routes. Professional information and preferences use the local profile database. Private profile fields retain their vault encryption. The authorized onboarding editor returns only the values needed for review and sends them with `Cache-Control: no-store`. Operating-system access controls protect local files.

## Principles

Keep the system modular, maintainable, and private by default. Keep credentials, personal information, browser state, private documents, and generated application materials out of source control. Require approval before consequential actions. Configuration values describe intended behavior; they do not enforce runtime security.

See [AGENTS.md](./AGENTS.md) for engineering rules and [docs/PROGRESS.md](./docs/PROGRESS.md) for milestone status.
