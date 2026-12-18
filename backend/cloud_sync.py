"""Synchronize permitted cloud metadata and recover local handoffs."""

import argparse
import json
import os
import re
import random
import threading
import time
from pathlib import Path

import httpx

from backend.config import PROJECT_ROOT
from backend.cloud_workspace import relay_workspace
from backend.job_models import JobData, JobError, ManualJob
from backend.jobs import JobStore
from backend.workflow_store import WorkflowStore

_ORIGIN = re.compile(r"https://[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.workers\.dev")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43,96}")
_BOARD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_ID = re.compile(r"[1-9][0-9]{0,15}")
_LEASE = re.compile(r"[a-f0-9-]{36}")
_POSTING = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
_SYNC_ERRORS = (httpx.HTTPError, JobError, ValueError, KeyError, TypeError)
_PENDING = {"running", "needs_review", "busy", "paused", "configure_local_model", "needs_job_evidence"}
_INTERVENTION = {"captcha", "manual_intervention", "failed", "uncertain", "cancelled", "unavailable"}


def _source(board, identifier):
    provider, _, slug = board.partition(":")
    if _BOARD.fullmatch(board) and _ID.fullmatch(identifier):
        return "greenhouse", f"https://job-boards.greenhouse.io/{board}/jobs/{identifier}"
    hosts = {"lever": "jobs.lever.co", "lever-eu": "jobs.eu.lever.co", "ashby": "jobs.ashbyhq.com"}
    if provider in hosts and _BOARD.fullmatch(slug) and _POSTING.fullmatch(identifier):
        return provider.removesuffix("-eu"), f"https://{hosts[provider]}/{slug}/{identifier}"
    raise ValueError("Invalid public source identity.")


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
            or not 0 < len(data["title"].strip()) <= 160 or len(data["location"]) > 120):
        raise ValueError("Invalid public listing.")
    _, url = _source(data["board"], data["source_id"])
    if data["url"] != url:
        raise ValueError("Cloud listing URL does not match its public source.")
    return ManualJob(title=data["title"], locations=[data["location"].strip()] if data["location"].strip() else [],
                     posting_url=url, platform="career_page")


def sync_catalogue(client, store, origin):
    # Retain the legacy Greenhouse bootstrap command for older coordinators.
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
        _listing(item)
        if item["seq"] <= next_cursor:
            raise ValueError("Invalid catalogue sequence.")
        next_cursor = item["seq"]
        imports.append({key: value for key, value in item.items() if key != "url"})
    if page.get("cursor") != next_cursor:
        raise ValueError("Invalid catalogue cursor.")
    if imports:
        with store._connection(write=True) as db:
            for item in imports:
                _apply_listing(store, db, origin, item, True)
            db.execute("""INSERT INTO cloud_cursor VALUES (?, ?) ON CONFLICT(origin)
                DO UPDATE SET position=MAX(position,excluded.position)""", (origin, next_cursor))
    return len(imports)


def _apply_listing(store, db, origin, payload, active):
    board, identifier = payload["board"], payload["source_id"]
    provider, url = _source(board, identifier)
    listing = _listing({**payload, "url": url})
    source = f"cloud:{origin}:{board}"
    details = JobData.model_validate(listing.model_dump(exclude={"platform"}))
    now = time.time()
    if active:
        job_id, _, _ = store._upsert(db, source, provider, identifier, details, now, "cloud")
    else:
        row = db.execute("""UPDATE job_observations SET active=0,last_changed=?
            WHERE source_id=? AND external_id=? AND active=1 RETURNING job_id""",
                         (now, source, identifier)).fetchone()
        if row is None:
            return
        job_id = row["job_id"]
    store._rebuild(db, job_id, now)
    return job_id


def _metadata(kind, payload):
    if kind == "task":
        identifier = payload["id"]
        if not isinstance(identifier, str) or not _POSTING.fullmatch(identifier):
            raise ValueError("Invalid task identity.")
        if payload == {"id": identifier, "deleted": 1}:
            return identifier, True
        if (set(payload) - {"reason"} == {"id", "job_seq", "capability", "state", "expires"}
                and (payload.get("reason") is None or payload.get("reason") in _PENDING | _INTERVENTION)
                and type(payload["job_seq"]) is int and payload["job_seq"] > 0
                and type(payload["expires"]) is int and payload["expires"] > 0
                and payload["capability"] in ("import", "documents", "browser", "inference")
                and payload["state"] in ("queued", "leased", "released", "completed", "expired", "cancelled")):
            return identifier, False
    if kind == "notification":
        name = payload["name"]
        if (set(payload) == {"name", "status", "checked", "count", "due"}
                and (name in ("recruitment", "discovery", "discovery:lever", "discovery:ashby")
                     or isinstance(name, str) and re.fullmatch(
                         r"discovery:(?:greenhouse|lever(?:-eu)?|ashby):[a-z0-9][a-z0-9_-]{0,63}", name))
                and payload["status"] in ("pending", "ok", "partial", "authorization_required", "not_configured",
                                          "upstream_unavailable", "upstream_limited", "response_too_large",
                                          "invalid_feed", "unavailable")
                and all(value is None or type(value) is int and value >= 0
                        for value in (payload["checked"], payload["due"], payload["count"]))):
            return name, False
    raise ValueError("Invalid cloud metadata.")


def sync_changes(client, store, origin, guard=lambda: True):
    with store._connection(write=True) as db:
        db.execute("CREATE TABLE IF NOT EXISTS cloud_sync_cursor (origin TEXT PRIMARY KEY, position INTEGER NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS cloud_sync_metadata (
            origin TEXT, kind TEXT, reference TEXT, payload TEXT, PRIMARY KEY(origin,kind,reference))""")
        saved = db.execute("SELECT position FROM cloud_sync_cursor WHERE origin=?", (origin,)).fetchone()
    cursor = saved["position"] if saved else 0
    try:
        page = _read(client, "GET", "/worker/v2/changes", params={"after": cursor})
        changes = page["changes"]
        if not isinstance(changes, list) or len(changes) > 40:
            raise ValueError("Invalid synchronization page.")
        position = cursor
        if not guard():
            return False
        with store._connection(write=True) as db:
            current = db.execute("SELECT position FROM cloud_sync_cursor WHERE origin=?", (origin,)).fetchone()
            if (current["position"] if current else 0) != cursor:
                return True
            for change in changes:
                if (not isinstance(change, dict) or set(change) != {"cursor", "kind", "payload"}
                        or type(change["cursor"]) is not int or not position < change["cursor"] <= 2**53 - 1
                        or not isinstance(change["payload"], dict)):
                    raise ValueError("Invalid synchronization record.")
                position, kind = change["cursor"], change["kind"]
                payload = dict(change["payload"])
                if kind == "job":
                    active = payload.pop("active")
                    if type(active) is not int or active not in (0, 1):
                        raise ValueError("Invalid listing state.")
                    _apply_listing(store, db, origin, payload, active)
                else:
                    identifier, deleted = _metadata(kind, payload)
                    if deleted:
                        db.execute("DELETE FROM cloud_sync_metadata WHERE origin=? AND kind=? AND reference=?",
                                   (origin, kind, identifier))
                    else:
                        db.execute("INSERT OR REPLACE INTO cloud_sync_metadata VALUES (?,?,?,?)",
                                   (origin, kind, identifier, json.dumps(payload)))
            if page["cursor"] != position:
                raise ValueError("Invalid synchronization cursor.")
            db.execute("INSERT OR REPLACE INTO cloud_sync_cursor VALUES (?,?)", (origin, position))
    except _SYNC_ERRORS:
        try:
            _read(client, "POST", "/worker/v2/sync-status", json={"cursor": cursor, "status": "retrying"})
        except _SYNC_ERRORS:
            pass
        raise
    backlog = len(changes) == 40
    _read(client, "POST", "/worker/v2/sync-status", json={"cursor": position, "status": "backlog" if backlog else "ok"})
    return backlog


def import_task(client, store, prepare=None, dispatch=None, *, source_origin=None):
    task = _read(client, "POST", "/worker/v1/claim")["task"]
    if task is None:
        return False
    if (not isinstance(task, dict) or task.get("kind") != "review_listing"
            or not all(isinstance(task.get(name), str) and _LEASE.fullmatch(task[name]) for name in ("id", "lease"))):
        raise ValueError("Unsupported cloud task.")
    _listing(task.get("listing"))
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
    with store._connection(write=True) as db:
        job_id = _apply_listing(store, db, source_origin or str(client.base_url).rstrip("/"),
                                {key: value for key, value in task["listing"].items() if key != "url"}, True)
    receipt = {
        "id": task["id"], "lease": task["lease"], "state": "completed" if capability == "import" else "released",
    }
    if capability == "documents":
        receipt["reason"] = "needs_review" if prepare and prepare(task["id"], job_id) else "unavailable"
    if capability in ("browser", "inference") and dispatch:
        outcome = dispatch(capability, task["id"], job_id)
        if outcome == "succeeded":
            receipt["state"] = "completed"
        elif outcome in _PENDING:
            receipt.update(state="deferred", reason=outcome)
        elif outcome in _INTERVENTION:
            receipt["reason"] = outcome
        else:
            raise ValueError("Unknown local execution status.")
    if _read(client, "POST", "/worker/v1/finish", json=receipt) != {"accepted": True}:
        raise ValueError("Cloud task receipt could not be confirmed.")
    return True


def process_private_read(client, local, token, guard):
    """Answer one scoped read using the existing local ranking service."""
    task = _read(client, "POST", "/worker/v1/private-reads/claim")["task"]
    if task is None:
        return
    if (not isinstance(task, dict) or task.get("operation") != "personal_ranking"
            or not all(isinstance(task.get(name), str) and _LEASE.fullmatch(task[name]) for name in ("id", "lease"))
            or type(task.get("expires")) is not int or task["expires"] <= time.time() * 1000):
        raise ValueError("Invalid private read task.")
    status, result = 503, {"error": "Local ranking is unavailable."}
    if guard():
        try:
            ranked = _read(local, "GET", "/api/jobs/matching/ranked", params={"limit": 10},
                           headers={"Authorization": f"Bearer {token}"})
            result = {"items": [
                {key: row[key] for key in ("title", "company", "eligibility", "score")}
                for row in ranked["items"][:10]
            ]}
            status = 200
        except _SYNC_ERRORS:
            pass
    if not guard():
        status, result = 503, {"error": "Local workspace access is paused."}
    _read(client, "POST", "/worker/v1/private-reads/finish",
          json={"id": task["id"], "lease": task["lease"], "status": status, "result": result})


def run_worker(client, store, interval, prepare=None, *, origin=None, dispatch=None, private_read=None):
    policy_store = WorkflowStore(store.path.parent)
    delay = sync_delay = interval
    next_sync = 0

    def may_read():
        policy, stopped = policy_store.policy()
        return not stopped and policy.allow_workspace_reads

    while True:
        try:
            if not may_read():
                _read(client, "POST", "/worker/v1/heartbeat")
                next_sync = 0
            else:
                import_task(client, store, prepare, dispatch, source_origin=origin)
                if private_read:
                    private_read(may_read)
                if delay > interval:
                    next_sync = 0
            delay = interval
        except _SYNC_ERRORS:
            delay = min(900, delay * 2)
        if origin and time.monotonic() >= next_sync and may_read():
            try:
                backlog = sync_changes(client, store, origin, may_read)
                sync_delay = interval if backlog else 300
            except _SYNC_ERRORS:
                sync_delay = min(900, sync_delay * 2)
            next_sync = time.monotonic() + sync_delay
        time.sleep(delay + random.uniform(0, 5))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["catalogue", "task", "run", "register"])
    parser.add_argument("--interval", type=int, default=60, choices=range(30, 241), metavar="30..240")
    args = parser.parse_args()
    origin = os.environ.get("FRIDAY_CLOUD_ORIGIN", "")
    source_origin = os.environ.get("FRIDAY_CLOUD_SOURCE_ORIGIN") or origin
    token = os.environ.get("FRIDAY_CLOUD_WORKER_TOKEN", "")
    enrollment = os.environ.get("FRIDAY_CLOUD_ENROLLMENT_TOKEN", "")
    if not _ORIGIN.fullmatch(origin) or not _ORIGIN.fullmatch(source_origin) or not _SECRET.fullmatch(token):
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
                print(f"Imported {sync_catalogue(client, store, source_origin)} public listings.")
            elif args.command == "task":
                print("Local review listing imported." if import_task(client, store, source_origin=source_origin) else "No queued local review.")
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
                            return False
                        return True
                    def dispatch(capability, request_id, job_id):
                        response = local.post(f"/api/workflows/local-worker/{capability}/{job_id}/{request_id}",
                                              headers={"Authorization": f"Bearer {local_token}"})
                        if response.status_code == 403:
                            return "unavailable"
                        response.raise_for_status()
                        outcome = response.json()["status"]
                        if not isinstance(outcome, str):
                            raise ValueError("Invalid local execution status.")
                        return outcome

                    private_read = None
                    if local_token and os.environ.get("FRIDAY_CLOUD_PRIVATE_READS") == "1":
                        def private_read(guard):
                            process_private_read(client, local, local_token, guard)

                    stop = threading.Event()
                    workspace_thread = None
                    if local_token and os.environ.get("FRIDAY_CLOUD_WORKSPACE_RELAY") == "1":
                        def workspace():
                            policies = WorkflowStore(store.path.parent)

                            def may_read():
                                policy, stopped = policies.policy()
                                return policy.allow_workspace_reads and not stopped

                            with (
                                httpx.Client(base_url=origin, timeout=15, trust_env=False, follow_redirects=False,
                                             headers={"Authorization": f"Bearer {token}"}) as relay,
                                httpx.Client(base_url="http://127.0.0.1:8000", timeout=90,
                                             trust_env=False, follow_redirects=False) as backend,
                            ):
                                relay_workspace(relay, backend, local_token, may_read, stop)

                        workspace_thread = threading.Thread(target=workspace, name="hosted-workspace", daemon=True)
                        workspace_thread.start()
                    try:
                        run_worker(client, store, args.interval, prepare if local_token else None, origin=source_origin,
                                   dispatch=dispatch if local_token else None, private_read=private_read)
                    finally:
                        stop.set()
                        if workspace_thread:
                            workspace_thread.join(timeout=2)
    except KeyboardInterrupt:
        return
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        parser.exit(1, "Cloud sync unavailable. Check configuration or retry after the current lease expires.\n")


if __name__ == "__main__":
    main()
