# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status

**M1.3 — Professional knowledge base: implemented.**

The local app stores profile and career information in SQLite, protects private profile details with encryption, and supports protected document uploads with deterministic text extraction. Its knowledge base organizes professional details with confirmation state and evidence references. Document-derived facts remain candidates until reviewed. Job discovery, application preparation, and AI assistance are future work.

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

Before starting the backend, create a local authorization token in its PowerShell window. Copy it to the clipboard to enter it in Profile when updating private details, or in Documents and Knowledge Base when using those protected sections:

```powershell
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$env:FRIDAY_PROFILE_TOKEN = [Convert]::ToBase64String($bytes)
$rng.Dispose()
Set-Clipboard -Value $env:FRIDAY_PROFILE_TOKEN
```

The token remains in that PowerShell process and is not stored by the frontend. Close the window to clear the process environment.
After pasting the token into the Profile section, clear the clipboard with `Set-Clipboard -Value ''`.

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

## Profile and document data

The profile database is stored at `data\profile.sqlite3`. Documents and their metadata are stored under `data\documents\` and `data\documents.sqlite3`. PDF, DOCX, TXT, Markdown and LaTeX source files up to 10 MiB are supported. Text extraction is deterministic; extracted values are candidates and require review before they change the profile. Scanned PDFs have little or no selectable text, and OCR is not included.

Professional entries use the existing profile database and cover education, skills, experience, projects, certifications, awards, languages, leadership, achievements and professional links. Entries can be searched and retrieved deterministically through protected knowledge endpoints. Evidence references distinguish self-reported information from document- or link-backed information; user confirmation does not mean independent verification. Deleting a source document removes its evidence references without deleting the professional entry.

Document files, extracted text, filenames and candidate evidence are encrypted with AES-GCM. The profile and document encryption keys are stored separately at `data\private\vault.key` and `data\private\documents.key`. On Windows, each key file is protected with DPAPI for the current Windows user. Back up the complete `data\` directory and retain access to the original Windows account and DPAPI context; losing a key or that context makes the corresponding encrypted data unrecoverable.

This is a local, single-user development system, not production-grade security or multi-user isolation. The profile token protects sensitive profile updates and document and knowledge operations; it does not replace operating-system access controls.

## Principles

Keep the system modular, maintainable, and private by default. Keep credentials, personal information, browser state, private documents, and generated application materials out of source control. Require approval before consequential actions. Configuration values describe intended behavior; they do not enforce runtime security.

See [AGENTS.md](./AGENTS.md) for engineering rules and [docs/PROGRESS.md](./docs/PROGRESS.md) for milestone status.
