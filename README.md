# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status

**M1.1 — Personal profile and secure local storage: implemented.**

The local app stores professional details and career preferences in SQLite, and encrypts private profile details in a separate vault. Job discovery, application preparation, and AI assistance are future work.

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

Before starting the backend, create a local authorization token in its PowerShell window. Copy it to the clipboard to enter it in the Profile section when updating private details:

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

## Profile data

The database is stored at `data\profile.sqlite3`. Private fields are encrypted with AES-GCM; the encryption key is stored separately at `data\private\vault.key`. On Windows, the key file is protected with DPAPI for the current Windows user. Keep both files in backups. If the key is lost or the original Windows DPAPI context is unavailable, encrypted data cannot be recovered.

This is a local, single-user development system, not production-grade security or multi-user isolation. The profile token protects local sensitive API operations; it does not replace operating-system access controls.

## Principles

Keep the system modular, maintainable, and private by default. Keep credentials, personal information, browser state, private documents, and generated application materials out of source control. Require approval before consequential actions. Configuration values describe intended behavior; they do not enforce runtime security.

See [AGENTS.md](./AGENTS.md) for engineering rules and [docs/PROGRESS.md](./docs/PROGRESS.md) for milestone status.
