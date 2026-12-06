# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status

**M2.3 — Specialist agents and local tool execution.**

The local app supports encrypted profile details, document review, a professional knowledge base, and guided onboarding. The dashboard can store a Gemini API key, check access to a selected model, and run sample workflows locally. Job discovery and application preparation are planned milestones.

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

Open **AI provider settings** with your local profile token. Enter a Gemini model ID, a timeout from 1 to 30 seconds, and your API key. Save to add or replace the key. Leave the key field blank to keep the current key, or use **Remove saved key** to remove it from FRIDAY. Removing a key locally leaves the key active in Google until you revoke it there.

**Test connection** sends the saved key in an HTTPS header to Gemini's model metadata endpoint. The test checks whether the selected model is visible and advertises content generation. It sends no prompt or personal data and does not verify generation quota, billing eligibility, or structured output support. Saving settings never contacts Google. [Gemini model metadata reference](https://ai.google.dev/api/models)

Model generation is disabled in the running app. Use a key from an eligible free-tier project without paid billing. Google controls eligibility, free model availability, quotas, and billing at the project or billing account level. Check your project in Google AI Studio and leave paid billing disabled for zero-cost use. [Google billing guide](https://ai.google.dev/gemini-api/docs/billing) [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing)

Provider settings live in the ignored data directory. FRIDAY encrypts the key with the existing AES-GCM vault code and a separate key file protected by Windows DPAPI. The dashboard can see whether a credential is saved. A running backend must decrypt it for a provider request, so the local OS account, browser, and backend process still need to be trusted. After a backup restore, an older key may still exist in the backup. On platforms without DPAPI, the local vault key relies on filesystem permissions.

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
