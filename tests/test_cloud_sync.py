import time

import httpx
import pytest

from backend.cloud_sync import import_task, process_private_read, sync_catalogue, sync_changes
from backend.cloud_workspace import allowed_route
from backend.job_models import ManualJob
from backend.jobs import JobStore

ORIGIN = "https://friday.owner-test.workers.dev"
LISTING = {"seq": 7, "board": "synthetic", "source_id": "42", "title": "Synthetic Analyst",
           "location": "Remote", "url": "https://job-boards.greenhouse.io/synthetic/jobs/42"}


def test_workspace_routes_accept_reviewed_methods_and_refuse_credential_ingress():
    assert allowed_route("POST", "/api/conversations/abc/messages")
    assert allowed_route("GET", "/api/tailoring/drafts/abc/comparison-pdf?version=1")
    assert allowed_route("POST", "/api/applications/abc/execution/review")
    assert not allowed_route("GET", "//another-host/api/profile")
    assert not allowed_route("GET", "/api/conversations/%2e%2e/session")
    assert not allowed_route("POST", "/api/workflows/local-worker/browser/job/request")
    assert not allowed_route("PUT", "/api/communications/calendar")
    assert not allowed_route("DELETE", "/api/ai/key")


def test_private_ranking_maps_only_the_local_ranked_summary():
    task = {"id": "a" * 36, "lease": "b" * 36, "operation": "personal_ranking",
            "expires": int(time.time() * 1000) + 60_000}
    results = []

    def cloud(request):
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json={"task": task})
        results.append(request.content)
        return httpx.Response(200, json={"accepted": True})

    def local(request):
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:8000/api/jobs/matching/ranked?limit=10"
        assert request.headers["Authorization"] == "Bearer synthetic"
        return httpx.Response(200, json={"items": [{
            "title": "Analyst", "company": "Example", "score": 72,
            "eligibility": "unknown", "matched_qualifications": ["private evidence"],
        }]})

    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(cloud)) as client:
        with httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(local)) as backend:
            process_private_read(client, backend, "synthetic", lambda: True)
            process_private_read(client, backend, "synthetic", lambda: False)
    assert b'"score":72' in results[0]
    assert b"private evidence" not in results[0]
    assert b'"status":503' in results[1]


def test_sync_updates_atomically_preserving_local_records(tmp_path):
    store = JobStore(tmp_path)
    original = store.manual(ManualJob(title="Owner title", posting_url=LISTING["url"]))
    public = {key: value for key, value in LISTING.items() if key != "url"}
    task_id = "12345678-abcd-4321-9876-abcdefabcdef"
    records = [
        {"cursor": 3, "kind": "job", "payload": {**public, "active": 1}},
        {"cursor": 4, "kind": "task", "payload": {
            "id": task_id, "job_seq": 7, "capability": "import", "state": "completed", "expires": 1800000000000}},
        {"cursor": 5, "kind": "notification", "payload": {
            "name": "discovery", "status": "ok", "checked": 1, "due": 2, "count": 1}},
    ]
    seen, receipts = [], []

    def remote(request):
        if request.method == "POST":
            receipts.append(request.content)
            return httpx.Response(200, json={"accepted": True})
        cursor = int(request.url.params["after"])
        seen.append(cursor)
        page = records if cursor == 0 else [
            {"cursor": 9, "kind": "job", "payload": {**public, "active": 0}},
            {"cursor": 10, "kind": "task", "payload": {"id": task_id, "deleted": 1}},
        ]
        if len(seen) == 2:
            page[-1]["payload"]["private"] = "reject"
        return httpx.Response(200, json={"cursor": page[-1]["cursor"], "changes": page})

    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(remote)) as client:
        assert not sync_changes(client, store, ORIGIN)
        with pytest.raises(ValueError, match="Invalid cloud metadata"):
            sync_changes(client, store, ORIGIN)
        with store._connection() as db:
            assert db.execute("SELECT active FROM job_observations WHERE source_id LIKE 'cloud:%'").fetchone()[0] == 1
        assert not sync_changes(client, store, ORIGIN)
    assert seen == [0, 5, 5]
    assert b'"status":"retrying"' in receipts[1]
    assert all(b"Owner title" not in receipt for receipt in receipts)
    with store._connection() as db:
        rows = db.execute("SELECT id,status,data FROM jobs").fetchall()
        assert len(rows) == 1
        assert rows[0]["id"] == str(original.id)
        assert rows[0]["status"] == "unknown"
        assert "Owner title" in rows[0]["data"]
        assert db.execute("SELECT kind FROM cloud_sync_metadata").fetchone()[0] == "notification"


def test_catalogue_cursor_is_durable_and_rejects_unexpected_fields(tmp_path):
    store = JobStore(tmp_path)
    seen = []

    def remote(request):
        seen.append(request.url.params["after"])
        if len(seen) == 1:
            return httpx.Response(200, json={"jobs": [{**LISTING, "email": "synthetic@example.test"}], "cursor": 7})
        if len(seen) == 2:
            return httpx.Response(200, json={"jobs": [LISTING], "cursor": 7})
        return httpx.Response(200, json={"jobs": [], "cursor": 7})

    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(remote)) as client:
        with pytest.raises(ValueError, match="Invalid public listing"):
            sync_catalogue(client, store, ORIGIN)
        assert sync_catalogue(client, store, ORIGIN) == 1
        assert sync_catalogue(client, JobStore(tmp_path), ORIGIN) == 0
    assert seen == ["0", "0", "7"]
    with store._connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_worker_import_recovers_from_lost_ack_without_duplicates(tmp_path):
    store = JobStore(tmp_path)
    task = {"id": "a" * 36, "lease": "b" * 36, "kind": "review_listing", "job_seq": 7, "listing": LISTING}
    receipts = []

    def remote(request):
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json={"task": task})
        receipts.append(request.content)
        return httpx.Response(503) if len(receipts) == 1 else httpx.Response(200, json={"accepted": True})

    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(remote)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            import_task(client, store)
    with httpx.Client(base_url="https://friday.renamed.workers.dev", transport=httpx.MockTransport(remote)) as client:
        assert import_task(client, store, source_origin=ORIGIN)
    assert receipts[0] == receipts[1]
    assert b"Synthetic Analyst" not in receipts[0]
    with store._connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_worker_reports_only_coarse_local_dispatch_outcomes(tmp_path):
    store = JobStore(tmp_path)
    task = {"id": "a" * 36, "lease": "b" * 36, "kind": "review_listing", "job_seq": 7, "listing": LISTING,
            "capability": "browser", "lease_until": int(time.time() * 1000) + 60_000}
    receipts, calls = [], []
    outcomes = iter(("needs_review", "captcha"))

    def remote(request):
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json={"task": task})
        receipts.append(request.content)
        return httpx.Response(200, json={"accepted": True})

    def dispatch(*args):
        calls.append(args)
        return next(outcomes)

    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(remote)) as client:
        assert import_task(client, store, dispatch=dispatch)
        assert import_task(client, store, dispatch=dispatch)
    assert calls[0] == calls[1]
    assert b'"state":"deferred","reason":"needs_review"' in receipts[0]
    assert b'"state":"released","reason":"captcha"' in receipts[1]
    assert all(calls[0][2].encode() not in receipt for receipt in receipts)


def test_worker_recovers_connection_and_isolates_manual_handoffs(tmp_path, monkeypatch):
    from backend import cloud_sync

    store = JobStore(tmp_path)
    task = {"id": "a" * 36, "lease": "b" * 36, "kind": "review_listing", "job_seq": 7, "listing": LISTING}
    capabilities = iter(["unsupported", "browser", "documents", "import"])
    receipts, prepared, sleeps, sync_requests = [], [], [], []
    disconnected = True

    def remote(request):
        nonlocal disconnected
        if request.url.path == "/worker/v2/changes":
            sync_requests.append(request.url.params["after"])
            return httpx.Response(200, json={"changes": [], "cursor": 0})
        if request.url.path == "/worker/v2/sync-status":
            return httpx.Response(200, json={"accepted": True})
        if request.url.path.endswith("/claim"):
            if disconnected:
                disconnected = False
                raise httpx.ConnectError("offline")
            return httpx.Response(200, json={"task": {**task, "capability": next(capabilities),
                                                     "lease_until": int(time.time() * 1000) + 60_000}})
        receipts.append(request.content)
        return httpx.Response(200, json={"accepted": True})

    def sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == 5:
            raise KeyboardInterrupt

    monkeypatch.setattr(cloud_sync.time, "sleep", sleep)
    monkeypatch.setattr(cloud_sync.random, "uniform", lambda *_: 0)
    with httpx.Client(base_url=ORIGIN, transport=httpx.MockTransport(remote)) as client:
        with pytest.raises(KeyboardInterrupt):
            cloud_sync.run_worker(client, store, 30, lambda *args: prepared.append(args), origin=ORIGIN)
    assert sleeps == [60, 120, 30, 30, 30]
    assert len(prepared) == 1
    assert sync_requests == ["0", "0"]
    assert [b'"state":"released"' in payload for payload in receipts] == [True, True, False]
    assert b'"reason":"unavailable"' in receipts[1]
    with store._connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
