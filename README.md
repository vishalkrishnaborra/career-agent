# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status

**M2.4 — Model routing and quota management.**

The local app supports encrypted profile details, document review, a professional knowledge base, and guided onboarding. The dashboard supports local specialist workflows and AI provider settings. Live model generation remains disabled.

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

Before starting the backend, create a local authorization token in its PowerShell window. Copy it to the clipboard for Workflows, AI settings, Onboarding, private updates in Profile, Documents, and Knowledge Base:

```powershell
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$env:FRIDAY_PROFILE_TOKEN = [Convert]::ToBase64String($bytes)
$rng.Dispose()
Set-Clipboard -Value $env:FRIDAY_PROFILE_TOKEN
```

The token remains in that PowerShell process and is not stored by the frontend. Close the window to clear the process environment.
After pasting the token where needed, clear the clipboard with `Set-Clipboard -Value ''`.

Start the backend in that window:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Start the frontend in another:

```powershell
npm.cmd --prefix frontend run dev
```

Open `http://127.0.0.1:3000`. The frontend uses `http://127.0.0.1:8000` by default. To override it for the frontend process, set the public URL before starting Next.js:

```powershell
$env:NEXT_PUBLIC_BACKEND_URL = "http://127.0.0.1:8000"
```

Run backend tests, frontend type checking, and the production build:

```powershell
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

## Workflows

Open **Workflows** with your local profile token. Select **Career review** to run all six specialists, or select a single specialist. Leave **Pause after planning** selected to inspect the supervisor's delegation, then resume. Expand a specialist's report to see tool results and deferred actions. **Sum** and **Maximum** remain available as local sample workflows.

| Specialist | Available now | Deferred |
|---|---|---|
| Job Discovery | Review coverage of target roles, geographic preferences, and work modes | Finding live listings |
| Job Evaluation | Review preference coverage and relevant skill, experience, and education evidence | Scoring a specific listing |
| Resume Tailoring | Review résumé inventory and evidence categories | Tailoring and generation |
| Application | Review profile preferences and résumé availability | Application preparation and submission |
| Communication | Review coverage of experience and project evidence | Message drafting and sending |
| Career Intelligence | Review evidence coverage across core professional categories | Recommendations |

LangGraph runs planning, execution, validation, and completion. FRIDAY saves the latest checkpoint for each run as JSON in the ignored local SQLite database. One workflow can run at a time. Each active session has a 10-second budget and execution has at most three attempts, including attempts reserved before an interruption. A cooperative shutdown pauses active runs. After an abrupt stop, the last checkpoint becomes resumable when the execution lease expires, typically within 12 seconds of the start or last resume. A resume may repeat an unfinished stage.

The supervisor chooses specialists and tools from fixed lists. Each read-only tool validates its arguments and results and enforces a specialist allowlist. A failed or timed-out tool is recorded in the report and other tools can continue. Resuming a workflow preserves completed specialist reports. The dashboard runs deterministically, and live generation, external workflow actions, and hosted tracing remain disabled.

Specialist results store counts, category labels, and work-mode selections. Raw profile and document text, private vault values, and saved provider credentials stay outside workflow state. The local checkpoint database relies on filesystem access controls. A timed-out local read may finish in the background without publishing a result.

## AI provider settings

Open **AI provider settings** with your local profile token. Select Gemini, Groq, OpenRouter, or Ollama and enter a model ID and timeout. Each cloud provider has its own encrypted key. Leave a key field blank to keep the saved key, or use **Remove saved key** to remove the local copy. Revoke the original key through the provider when needed.

Saving settings makes no network request. **Test connection** checks provider or model metadata and shows quota information where available. It sends no prompt or profile data. Ollama uses the fixed loopback address `127.0.0.1:11434` without a key and checks for an installed model. FRIDAY does not install Ollama or pull models. Run a trusted local Ollama daemon with cloud features disabled before using it for private workloads. [Ollama local-only configuration](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

Configure fallback order separately for planning, extraction, and evaluation. Routes must support structured output and a sufficient context window. FRIDAY requires verified zero-cost pricing and eligible billing for cloud routes. Gemini and Groq connection checks cannot verify a saved key's billing tier, so strict routing skips them. An OpenRouter route requires an exact `:free` model, explicit zero prices, and free-tier account metadata. Requests set a zero-price ceiling and disable OpenRouter provider fallbacks. Provider-reported charges pause that configuration. [Gemini billing guide](https://ai.google.dev/gemini-api/docs/billing) [Groq rate limits](https://console.groq.com/docs/rate-limits) [OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)

Usage shows metadata checks and generation attempts separately for the current UTC day. Token totals and reported costs are shown when the provider supplies them. Daily request budgets, retry limits, context limits, and the public response cache are configurable. Transient failures trigger cooldowns and eligible fallback; when no route is available, a routed workflow pauses and can be resumed. Prompts and cached responses stay out of SQLite. The in-memory cache accepts only validated responses to context marked public.

Context defaults to local-only. An internal caller must classify context as public and explicitly allow each cloud provider before it can receive a prompt. The running app exposes no generation or authorization switch. Configuration, quotas, and costs are stored locally; keys use AES-GCM with a DPAPI-protected key file on Windows. The local OS account, backend process, and any loopback Ollama daemon must be trusted.

## Guided onboarding

Open Guided onboarding with your local profile token. Use the links in each step to add private details, enter career preferences, manage professional entries, or review documents. Return to the wizard and select **Refresh review** after changes. Your saved step and skipped fields are restored when you reopen onboarding.

Final confirmation requires a name, email address, country of residence, target roles, employment types, work modes, and at least one professional entry. Confirm professional entries in Knowledge Base and approve or reject any pending document candidates. Uploads and other fields are optional. Profile edits after confirmation require a new final review. Use **Lock onboarding** to clear the wizard's token and review from the current page.

## Profile and document data

The profile database is stored at `data\profile.sqlite3`. Documents and their metadata are stored under `data\documents\` and `data\documents.sqlite3`. PDF, DOCX, TXT, Markdown and LaTeX source files up to 10 MiB are supported. Text extraction is deterministic; extracted values are candidates and require review before they change the profile. Scanned PDFs have little or no selectable text, and OCR is not included.

Professional entries use the existing profile database and cover education, skills, experience, projects, certifications, awards, languages, leadership, achievements and professional links. Entries can be searched and retrieved deterministically through protected knowledge endpoints. Evidence references distinguish self-reported information from document- or link-backed information; user confirmation does not mean independent verification. Deleting a source document removes its evidence references without deleting the professional entry.

Document files, extracted text, filenames and candidate evidence are encrypted with AES-GCM. The profile and document encryption keys are stored separately at `data\private\vault.key` and `data\private\documents.key`. On Windows, each key file is protected with DPAPI for the current Windows user. Back up the complete `data\` directory and retain access to the original Windows account and DPAPI context; losing a key or that context makes the corresponding encrypted data unrecoverable.

Run FRIDAY on loopback for a single local user. The profile token protects onboarding, sensitive profile updates, documents, and knowledge operations. The existing public profile endpoints expose professional information and preferences on loopback, and those profile fields are stored in SQLite without vault encryption. Onboarding responses report missing fields and document conflicts without returning private profile values or raw candidate values. Operating-system access controls protect the local files.

## Principles

Keep the system modular, maintainable, and private by default. Keep credentials, personal information, browser state, private documents, and generated application materials out of source control. Require approval before consequential actions. Configuration values describe intended behavior; they do not enforce runtime security.

See [AGENTS.md](./AGENTS.md) for engineering rules and [docs/PROGRESS.md](./docs/PROGRESS.md) for milestone status.
