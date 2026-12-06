# FRIDAY

**Agentic Career Intelligence System**

FRIDAY (`career-agent`) is a personal-first project for career research and application assistance. Its long-term direction is described in the [project blueprint](./docs/BLUEPRINT.md).

## Status

**M0.5 — Backend and frontend foundations: completed.**

The local FastAPI backend and Next.js dashboard currently provide health and public branding only. Job discovery, applications, AI assistance, and other career features are future work.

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

Start the backend in one PowerShell window:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Start the frontend in another:

```powershell
npm.cmd --prefix frontend run dev
```

The frontend uses `http://127.0.0.1:8000` by default. To override it for the frontend process, set the public URL before starting Next.js:

```powershell
$env:NEXT_PUBLIC_BACKEND_URL = "http://127.0.0.1:8000"
```

Run backend tests, frontend type checking, and the production build:

```powershell
.\.venv\Scripts\python.exe -m pytest
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

## Principles

Keep the system modular, maintainable, and private by default. Keep credentials, personal information, browser state, private documents, and generated application materials out of source control. Require approval before consequential actions. Configuration values describe intended behavior; they do not enforce runtime security.

See [AGENTS.md](./AGENTS.md) for engineering rules and [docs/PROGRESS.md](./docs/PROGRESS.md) for milestone status.
