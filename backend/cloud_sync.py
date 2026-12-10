"""Explicit import of public cloud listings into the existing local catalogue."""

import argparse
import json
import os
import re
import random
import time
from pathlib import Path

import httpx

from backend.config import PROJECT_ROOT
from backend.job_models import JobError, ManualJob
from backend.jobs import JobStore
from backend.workflow_store import WorkflowStore

_ORIGIN = re.compile(r"https://[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.workers\.dev")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43,96}")
_BOARD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_ID = re.compile(r"[1-9][0-9]{0,15}")
_LEASE = re.compile(r"[a-f0-9-]{36}")


def _read(client, method, path, **kwargs):
    data = bytearray()
    with client.stream(method, path, **kwargs) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > 100_000:
                raise ValueError("Cloud response exceeded the import limit.")
            data.extend(chunk)
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError("Invalid cloud response.")
    return result


def _listing(data):
    if (not isinstance(data, dict) or set(data) != {"seq", "board", "source_id", "title", "location", "url"}
            or type(data["seq"]) is not int or not 0 < data["seq"] <= 2**53 - 1
            or not all(isinstance(data[name], str) for name in ("board", "source_id", "title", "location", "url"))
            or not _BOARD.fullmatch(data["board"]) or not _ID.fullmatch(data["source_id"])
            or not 0 < len(data["title"].strip()) <= 160 or len(data["location"]) > 120):
        raise ValueError("Invalid public listing.")
    url = f"https://job-boards.greenhouse.io/{data['board']}/jobs/{data['source_id']}"
    if data["url"] != url:
        raise ValueError("Cloud listing URL does not match its public source.")
    return ManualJob(title=data["title"], locations=[data["location"].strip()] if data["location"].strip() else [],
                     posting_url=url, platform="career_page")


def sync_catalogue(client, store, origin):
    # URL-keyed local imports are idempotent if interrupted before the cursor is saved.
    with store._connection(write=True) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cloud_cursor (origin TEXT PRIMARY KEY, position INTEGER NOT NULL)")
        row = db.execute("SELECT position FROM cloud_cursor WHERE origin=?", (origin,)).fetchone()
    cursor = row["position"] if row else 0
    page = _read(client, "GET", "/worker/v1/jobs", params={"after": cursor})
    jobs = page.get("jobs")
    if not isinstance(jobs, list) or len(jobs) > 50:
        raise ValueError("Invalid catalogue page.")
    imports = []
    next_cursor = cursor
    for item in jobs:
        listing = _listing(item)
        if item["seq"] <= next_cursor:
            raise ValueError("Invalid catalogue sequence.")
        next_cursor = item["seq"]
        imports.append(listing)
    if page.get("cursor") != next_cursor:
        raise ValueError("Invalid catalogue cursor.")
    for item in imports:
        store.manual(item)
    if imports:
        with store._connection(write=True) as db:
            db.execute("""INSERT INTO cloud_cursor VALUES (?, ?) ON CONFLICT(origin)
                DO UPDATE SET position=MAX(position,excluded.position)""", (origin, next_cursor))
    return len(imports)


def import_task(client, store, prepare=None):
    task = _read(client, "POST", "/worker/v1/claim")["task"]
    if task is None:
        return False
    if (not isinstance(task, dict) or task.get("kind") != "review_listing"
            or not all(isinstance(task.get(name), str) and _LEASE.fullmatch(task[name]) for name in ("id", "lease"))):
        raise ValueError("Unsupported cloud task.")
    listing = _listing(task.get("listing"))
    if task["listing"]["seq"] != task.get("job_seq"):
        raise ValueError("Cloud task listing does not match its scope.")
    capability = task.get("capability", "import")
    if capability not in {"import", "documents", "browser", "inference"}:
        raise ValueError("Unsupported cloud capability.")
    lease_until = task.get("lease_until")
    if (capability != "import" or "lease_until" in task) and (
        type(lease_until) is not int or lease_until <= time.time() * 1000
    ):
        raise ValueError("Cloud lease expired.")
    job = store.manual(listing)
    if capability == "documents" and prepare:
        prepare(task["id"], str(job.id))
    if _read(client, "POST", "/worker/v1/finish", json={
        "id": task["id"], "lease": task["lease"], "state": "completed" if capability == "import" else "released",
    }) != {"accepted": True}:
        raise ValueError("Cloud task receipt could not be confirmed.")
    return True


def run_worker(client, store, interval, prepare=None):
    policy_store = WorkflowStore(store.path.parent)
    delay = interval
    while True:
        try:
            policy, stopped = policy_store.policy()
            if stopped or not policy.allow_workspace_reads:
                _read(client, "POST", "/worker/v1/heartbeat")
            else:
                import_task(client, store, prepare)
            delay = interval
        except (httpx.HTTPError, JobError, ValueError, KeyError, TypeError):
            delay = min(900, delay * 2)
        time.sleep(delay + random.uniform(0, 5))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["catalogue", "task", "run", "register"])
    parser.add_argument("--interval", type=int, default=60, choices=range(30, 241), metavar="30..240")
    args = parser.parse_args()
    origin = os.environ.get("FRIDAY_CLOUD_ORIGIN", "")
    token = os.environ.get("FRIDAY_CLOUD_WORKER_TOKEN", "")
    enrollment = os.environ.get("FRIDAY_CLOUD_ENROLLMENT_TOKEN", "")
    if not _ORIGIN.fullmatch(origin) or not _SECRET.fullmatch(token):
        parser.error("Set the reviewed workers.dev origin and worker credential in the local environment.")
    if args.command == "register":
        if not _SECRET.fullmatch(enrollment):
            parser.error("Set the one-time enrollment secret in the local environment.")
        try:
            with httpx.Client(base_url=origin, timeout=10, trust_env=False, follow_redirects=False,
                              headers={"Authorization": f"Bearer {enrollment}"}) as client:
                _read(client, "POST", "/worker/v1/register", json={"credential": token})
        except (httpx.HTTPError, ValueError):
            parser.exit(1, "Worker registration failed. Review the enrollment secret and registration state.\n")
        print("Worker registered.")
        return
    store = JobStore(Path(os.environ.get("FRIDAY_DATA_DIR") or PROJECT_ROOT / "data"))
    policy, stopped = WorkflowStore(store.path.parent).policy()
    if args.command != "run" and (stopped or not policy.allow_workspace_reads):
        parser.exit(1, "The local supervisor has paused workspace access.\n")
    try:
        with httpx.Client(base_url=origin, headers={"Authorization": f"Bearer {token}"},
                          timeout=10, follow_redirects=False, trust_env=False) as client:
            if args.command == "catalogue":
                print(f"Imported {sync_catalogue(client, store, origin)} public listings.")
            elif args.command == "task":
                print("Local review listing imported." if import_task(client, store) else "No queued local review.")
            else:
                local_token = os.environ.get("FRIDAY_PROFILE_TOKEN", "")
                with httpx.Client(base_url="http://127.0.0.1:8000", timeout=10, trust_env=False,
                                  follow_redirects=False) as local:
                    def prepare(request_id, job_id):
                        try:
                            response = local.post("/api/workflows/prepare", headers={"Authorization": f"Bearer {local_token}"},
                                                  json={"command": "Prepare documents for selected jobs",
                                                        "request_id": request_id, "job_ids": [job_id]})
                            response.raise_for_status()
                        except httpx.HTTPError:
                            # Import succeeded. Keep the owner handoff if the supervisor could not start.
                            return
                    run_worker(client, store, args.interval, prepare if local_token else None)
    except KeyboardInterrupt:
        return
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        parser.exit(1, "Cloud sync unavailable. Check configuration or retry after the current lease expires.\n")


if __name__ == "__main__":
    main()
