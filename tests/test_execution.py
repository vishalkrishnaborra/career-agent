from __future__ import annotations

import asyncio
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel

from backend.ai import ModelInfo, ProviderError, ProviderReply
from backend.execution import ApprovalDecision, ExecutionPolicy
from backend.main import create_app
from backend.profile import ProfileStore
from backend.workflow_store import WorkflowStart

TOKEN = "synthetic-execution-local-token-2026"
SECRET = "synthetic-execution-private-data"
PREFIX = "/api/workflows"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class MockProvider:
    def __init__(self, provider_id="ollama", *, verified=True, block=False, fail=False):
        self.id = self.label = provider_id
        self.verified = verified
        self.fail = fail
        self.block = block
        self.called = asyncio.Event()
        self.prompts = []

    def validate_model(self, model):
        return None

    async def check_connection(self, model, key, timeout):
        return ModelInfo(structured=True, context_tokens=20000, zero_cost_verified=self.verified)

    async def generate_json(self, model, key, timeout, prompt, schema):
        self.prompts.append(prompt)
        self.called.set()
        if self.block:
            await asyncio.Future()
        if self.fail:
            raise RuntimeError(SECRET)
        return ProviderReply(text='{"value":8}', input_tokens=7, output_tokens=3, reported_cost_usd=0)


def app_and_client(path, *providers):
    app = create_app(profile_store=ProfileStore(path), local_auth_token=TOKEN)
    app.state.model_gateway.providers.update({provider.id: provider for provider in providers})
    return app, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH)


async def wait_state(http, workflow_id, status):
    async with asyncio.timeout(4):
        while True:
            response = await http.get(f"{PREFIX}/{workflow_id}")
            assert response.status_code == 200
            value = response.json()
            if value["status"] == status:
                return value
            await asyncio.sleep(0.02)


async def submit(http, **body):
    if "model_provider" in body:
        body.setdefault("request_id", str(uuid4()))
    result = await http.post(PREFIX, json={"objective": "sum", "values": [3, 7, -2], **body})
    assert result.status_code == 202, result.text
    return result.json()["id"]


async def decision(http, workflow_id, revision=1, action="approve", **body):
    return await http.post(f"{PREFIX}/{workflow_id}/approval", json={
        "revision": revision, "decision": action, **body,
    })


async def model_setup(http, provider="ollama"):
    body = {"model": "synthetic-math"}
    if provider == "openrouter":
        body["api_key"] = SECRET
    assert (await http.put(f"/api/ai/settings?provider={provider}", json=body)).status_code == 204
    assert (await http.put(f"{PREFIX}/control", json={
        "mode": "autonomous", "allow_model_generation": True, "allow_cloud_samples": provider == "openrouter",
    })).status_code == 204


def test_manual_preview_revise_approve_and_deduplicate_after_restart(tmp_path):
    async def exercise():
        app, http = app_and_client(tmp_path)
        request_id = str(uuid4())
        async with http:
            assert (await http.get(f"{PREFIX}/control")).json()["policy"]["mode"] == "assisted"
            assert (await http.get(f"{PREFIX}/history", headers={"Authorization": ""})).status_code == 401
            assert (await http.put(f"{PREFIX}/control", json={"mode": "manual"})).status_code == 204
            workflow_id = await submit(http, request_id=request_id)
            assert await submit(http, request_id=request_id) == workflow_id
            mismatch = await http.post(PREFIX, json={"objective": "sum", "values": [1], "request_id": request_id})
            assert mismatch.status_code == 409
            await wait_state(http, workflow_id, "awaiting_approval")
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 409
            revised = await decision(http, workflow_id, action="modify", values=[3, 5])
            assert revised.status_code == 200 and revised.json()["status"] == "pending"
            assert revised.json()["preview"]["values"] == [3, 5]
            assert (await decision(http, workflow_id)).status_code == 409
        await app.state.workflows.close()

        app, http = app_and_client(tmp_path)
        async with http:
            pending = (await http.get(f"{PREFIX}/approvals")).json()[0]
            assert pending["revision"] == 2 and pending["workflow_id"] == workflow_id
            assert (await decision(http, workflow_id, revision=2)).status_code == 200
            assert (await decision(http, workflow_id, revision=2)).status_code == 409
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 202
            final = await wait_state(http, workflow_id, "completed")
            assert final["result"] == 8
            assert await submit(http, request_id=request_id) == workflow_id
            history = (await http.get(f"{PREFIX}/history")).json()
            assert {item["approval"] for item in history} >= {"pending", "modified", "approved", "used"}
            assert sum(item["event"] == "started" for item in history) == 1
            other = await submit(http)
            scoped = await http.get(f"{PREFIX}/history", params={"workflow_id": workflow_id})
            assert scoped.status_code == 200 and scoped.headers["cache-control"] == "no-store"
            assert scoped.json() == [event for event in history if event["workflow_id"] == workflow_id]
            assert all(event["workflow_id"] == other for event in
                       (await http.get(f"{PREFIX}/history", params={"workflow_id": other})).json())
            assert (await http.get(f"{PREFIX}/history", params={"workflow_id": "invalid"})).status_code == 422
            assert (await http.get(f"{PREFIX}/history", params={"workflow_id": workflow_id},
                                   headers={"Authorization": ""})).status_code == 401
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_rejection_expiration_and_scope(tmp_path, monkeypatch):
    async def exercise():
        app, http = app_and_client(tmp_path)
        async with http:
            assert (await http.put(f"{PREFIX}/control", json={
                "mode": "manual", "approval_seconds": 5, "allow_workspace_reads": False,
            })).status_code == 204
            denied = await http.post(PREFIX, json={"objective": "career_review"})
            assert denied.status_code == 403 and SECRET not in denied.text
            workflow_id = await submit(http)
            await wait_state(http, workflow_id, "awaiting_approval")
            rejected = await decision(http, workflow_id, action="reject")
            assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 409
            another = await submit(http)
            await wait_state(http, another, "awaiting_approval")
            clock = time.time()
            monkeypatch.setattr("backend.workflow_store.time.time", lambda: clock + 6)
            assert (await decision(http, another)).status_code == 409
            cancelled = await wait_state(http, another, "cancelled")
            assert cancelled["errors"][-1]["code"] == "approval_expired"
            assert any(item["status"] == "expired" for item in (await http.get(f"{PREFIX}/approvals")).json())
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_autonomous_model_still_requires_explicit_approval_and_records_usage(tmp_path):
    async def exercise():
        provider = MockProvider()
        app, http = app_and_client(tmp_path, provider)

        class Output(BaseModel):
            value: int

        async with http:
            with pytest.raises(ProviderError):
                await app.state.model_gateway.generate("unauthorized", Output)
            no_id = await http.post(PREFIX, json={"objective": "sum", "values": [8], "model_provider": "ollama"})
            assert no_id.status_code == 422
            blocked = await http.post(PREFIX, json={
                "objective": "sum", "values": [8], "model_provider": "ollama", "request_id": str(uuid4()),
            })
            assert blocked.status_code == 403
            await model_setup(http)
            workflow_id = await submit(http, model_provider="ollama")
            await wait_state(http, workflow_id, "awaiting_approval")
            assert not provider.prompts
            approval = (await http.get(f"{PREFIX}/approvals")).json()[0]
            assert approval["preview"]["provider"] == "ollama"
            assert approval["preview"]["model"] == "synthetic-math"
            assert (await decision(http, workflow_id)).status_code == 200
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 202
            await wait_state(http, workflow_id, "completed")
            assert provider.prompts == ["Compute the sum of [3, 7, -2]. Return the numeric value."]
            history = (await http.get(f"{PREFIX}/history")).json()
            assert any(event["event"] == "provider_dispatched" for event in history)
            assert any(event["event"] == "provider_result" and event["tokens_in"] == 7 for event in history)
            assert provider.prompts[0] not in str(history) and TOKEN not in str(history)
        await app.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("change", ["unverified", "rotated", "revoked"])
def test_model_fails_closed_when_scope_or_eligibility_changes(tmp_path, change):
    async def exercise():
        provider = MockProvider("openrouter", verified=change != "unverified")
        app, http = app_and_client(tmp_path, provider, MockProvider())
        async with http:
            await model_setup(http, "openrouter")
            workflow_id = await submit(http, model_provider="openrouter")
            await wait_state(http, workflow_id, "awaiting_approval")
            assert (await decision(http, workflow_id)).status_code == 200
            if change == "rotated":
                assert (await http.put("/api/ai/settings?provider=openrouter", json={
                    "model": "new-model", "api_key": "different-synthetic-provider-key",
                })).status_code == 204
            if change == "revoked":
                await http.put(f"{PREFIX}/control", json={"allow_model_generation": True, "allow_cloud_samples": False})
            resumed = await http.post(f"{PREFIX}/{workflow_id}/resume")
            if change == "revoked":
                assert resumed.status_code == 403
            else:
                assert resumed.status_code == 202
                final = await wait_state(http, workflow_id, "interrupted" if change == "unverified" else "failed")
                assert final["result"] is None
            assert not provider.prompts and not app.state.model_gateway.providers["ollama"].prompts
            journal = (await http.get(f"{PREFIX}/history")).text
            assert SECRET not in journal
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_emergency_stop_records_uncertain_dispatch_and_persists(tmp_path):
    async def exercise():
        provider = MockProvider(block=True)
        app, http = app_and_client(tmp_path, provider)
        async with http:
            await model_setup(http)
            workflow_id = await submit(http, model_provider="ollama")
            await wait_state(http, workflow_id, "awaiting_approval")
            assert (await decision(http, workflow_id)).status_code == 200
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 202
            async with asyncio.timeout(3):
                await provider.called.wait()
            assert (await http.post(f"{PREFIX}/emergency", json={"engaged": True})).status_code == 204
            failed = await wait_state(http, workflow_id, "failed")
            assert failed["errors"][-1]["code"] == "delivery_uncertain"
            assert (await http.get(f"{PREFIX}/approvals")).json()[0]["status"] == "uncertain"
        await app.state.workflows.close()

        app, http = app_and_client(tmp_path, provider)
        async with http:
            assert (await http.get(f"{PREFIX}/control")).json()["emergency_stop"]
            assert (await http.post(PREFIX, json={"objective": "sum", "values": [8]})).status_code == 409
            assert (await http.post(f"{PREFIX}/emergency", json={"engaged": False})).status_code == 204
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 409
            assert len(provider.prompts) == 1
        await app.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("permit_sent", [True, False])
def test_stale_lease_recovers_only_safe_actions(tmp_path: Path, permit_sent: bool):
    async def exercise():
        provider = MockProvider()
        app, http = app_and_client(tmp_path, provider)
        store = app.state.workflows.store
        async with http:
            await model_setup(http)
            workflow_id = await submit(http, model_provider="ollama")
            await wait_state(http, workflow_id, "awaiting_approval")
            assert (await decision(http, workflow_id)).status_code == 200
            _, owner = store.claim(workflow_id, 11)
            if permit_sent:
                _, version = app.state.model_gateway.credentials.configured_model("ollama")
                store.authorize(workflow_id, owner, provider="ollama", configuration=version, dispatch=True)
            # Simulate an abruptly lost worker with a previously persisted execution lease.
            with store._connection(write=True) as db:
                db.execute("UPDATE workflows SET lease_until = ? WHERE id = ?", (time.time() - 1, workflow_id))
            restarted, second = app_and_client(tmp_path, provider)
            async with second:
                status = "failed" if permit_sent else "interrupted"
                recovered = await wait_state(second, workflow_id, status)
                history = (await second.get(f"{PREFIX}/history")).json()
                assert any(event["event"] == "lease_recovered" for event in history)
                assert not store.checkpoint(store.get(workflow_id), owner)
                if permit_sent:
                    assert recovered["errors"][-1]["code"] == "delivery_uncertain"
                    assert (await second.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 409
                else:
                    assert (await second.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 202
                    await wait_state(second, workflow_id, "completed")
            await restarted.state.workflows.close()
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_tool_limits_and_redacted_history(tmp_path):
    async def exercise():
        app, http = app_and_client(tmp_path)
        async with http:
            assert (await http.put(f"{PREFIX}/control", json={"mode": "autonomous", "max_tools": 1})).status_code == 204
            started = await http.post(PREFIX, json={"objective": "career_review"})
            failed = await wait_state(http, started.json()["id"], "failed")
            assert failed["tool_calls"] == 1 and failed["errors"][-1]["code"] == "permission_denied"
            events = await http.get(f"{PREFIX}/history")
            assert any(event["event"] == "tool_finished" for event in events.json())
            assert SECRET not in events.text
            assert events.headers["cache-control"] == "no-store"
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_provider_exception_does_not_leak_details_and_is_never_retried(tmp_path):
    async def exercise():
        provider = MockProvider(fail=True)
        app, http = app_and_client(tmp_path, provider)
        async with http:
            await model_setup(http)
            workflow_id = await submit(http, model_provider="ollama")
            await wait_state(http, workflow_id, "awaiting_approval")
            assert (await decision(http, workflow_id)).status_code == 200
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 202
            failed = await wait_state(http, workflow_id, "failed")
            assert failed["errors"][-1]["code"] == "delivery_uncertain"
            assert (await http.post(f"{PREFIX}/{workflow_id}/resume")).status_code == 409
            assert len(provider.prompts) == 1
            assert SECRET not in (await http.get(f"{PREFIX}/history")).text
            assert SECRET.encode() not in (tmp_path / "workflows.sqlite3").read_bytes()
        await app.state.workflows.close()

    asyncio.run(exercise())
