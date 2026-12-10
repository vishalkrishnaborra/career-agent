import time

import httpx
import pytest

from backend.cloud_sync import import_task, sync_catalogue
from backend.jobs import JobStore

ORIGIN = "https://friday.owner-test.workers.dev"
LISTING = {"seq": 7, "board": "synthetic", "source_id": "42", "title": "Synthetic Analyst",
           "location": "Remote", "url": "https://job-boards.greenhouse.io/synthetic/jobs/42"}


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
        assert import_task(client, store)
    assert receipts[0] == receipts[1]
    assert b"Synthetic Analyst" not in receipts[0]
    with store._connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


def test_worker_recovers_connection_and_isolates_manual_handoffs(tmp_path, monkeypatch):
    from backend import cloud_sync

    store = JobStore(tmp_path)
    task = {"id": "a" * 36, "lease": "b" * 36, "kind": "review_listing", "job_seq": 7, "listing": LISTING}
    capabilities = iter(["unsupported", "browser", "documents", "import"])
    receipts, prepared, sleeps = [], [], []
    disconnected = True

    def remote(request):
        nonlocal disconnected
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
            cloud_sync.run_worker(client, store, 30, lambda *args: prepared.append(args))
    assert sleeps == [60, 120, 30, 30, 30]
    assert len(prepared) == 1
    assert [b'"state":"released"' in payload for payload in receipts] == [True, True, False]
    with store._connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
