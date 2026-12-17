import asyncio
import json
import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from langsmith import get_current_run_tree
from pydantic import SecretStr

import backend.workflows as workflows
from backend.ai import CredentialStore, ModelGateway, ModelInfo, ProviderError, ProviderReply
from backend.main import create_app
from backend.profile import ProfileStore
from backend.workflow_store import WorkflowError, WorkflowPlan, WorkflowStart
from backend.workflows import WorkflowEngine

TOKEN = "synthetic-local-token-for-workflows"
KEY = "synthetic-model-key-for-workflows"
PRIVATE_MARKER = "synthetic-private-workflow-marker"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/workflows"
STAGES = ["planning", "execution", "validation", "completion"]


async def wait_for(read, status: str):
    async with asyncio.timeout(3):
        while True:
            state = await read()
            if state["status"] == status:
                return state
            await asyncio.sleep(0.01)


def test_local_worker_inference_executes_once_after_review(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_WORKER_AUTOMATION", "1")
    monkeypatch.setattr("backend.main.machine_busy", lambda: False)

    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        router = app.state.model_gateway
        ollama = router.providers["ollama"]
        router.credentials.save(ollama, "synthetic", 10, None)
        calls = []

        async def check(*args):
            return ModelInfo(structured=True, context_tokens=8192, zero_cost_verified=True)

        async def generate(*args):
            calls.append(args[0])
            return ProviderReply(text='{"pairs":[]}')

        monkeypatch.setattr(ollama, "check_connection", check)
        monkeypatch.setattr(ollama, "generate_json", generate)
        async def warm(*args):
            return None
        monkeypatch.setattr(ollama, "warm_model", warm)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost", headers=AUTH,
        ) as client:
            policy = (await client.get(BASE + "/control")).json()["policy"]
            policy["allow_model_generation"] = True
            assert (await client.put(BASE + "/control", json=policy)).status_code == 204
            assert (await client.post("/api/profile", json={})).is_success
            assert (await client.post("/api/knowledge", json={
                "category": "skill", "data": {"name": "Python"}, "confirmed": True,
            })).is_success
            job = (await client.post("/api/jobs/manual", json={
                "title": "Synthetic analyst", "requirements": {"required_skills": ["SQL"]},
            })).json()
            route = f"{BASE}/local-worker/inference/{job['id']}/{uuid4()}"
            assert (await client.post(route)).json()["status"] == "running"

            async def latest():
                return (await client.get(BASE)).json()[0]

            state = await wait_for(latest, "awaiting_approval")
            assert (await client.post(route)).json()["status"] == "needs_review"
            assert not calls
            workflow = f"{BASE}/{state['id']}"
            approval = await client.post(workflow + "/approval", json={"revision": 1, "decision": "approve"})
            assert approval.is_success
            assert (await client.post(route)).json()["status"] == "running"
            await wait_for(latest, "completed")
            assert (await client.post(route)).json()["status"] == "succeeded"
            assert (await client.post(route)).json()["status"] == "succeeded"
            assert calls == ["synthetic"]

    asyncio.run(exercise())


def test_restore_requires_reconciliation_and_never_retries_an_inflight_submission(tmp_path, monkeypatch):
    from backend.applications import ApplicationStart
    from backend.job_models import ManualJob
    from backend.resume_templates import LockChange, Snapshot, TemplateStore
    from test_resume_tailoring import SOURCE

    async def exercise():
        original = tmp_path / "original"
        restored = tmp_path / "restored"
        templates = TemplateStore(original / "templates")
        template = templates.create(Snapshot(name="Synthetic recovery template", source=SOURCE, page_limit=1))
        locked = templates.lock(template.id, LockChange(locked=True, expected_version=1))
        first = create_app(profile_store=ProfileStore(original), template_store=templates, local_auth_token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=first), base_url="http://test", headers=AUTH) as http:
            assert (await http.post("/api/profile", json={})).is_success
            assert (await http.put("/api/profile/sensitive", json={"personal": {"full_name": PRIVATE_MARKER},
                "confirmed_fields": ["personal.full_name"]})).is_success
        apps = first.state.application_batches.applications
        job = apps.workspace.jobs.manual(ManualJob(title="Synthetic recovery",
                                                    posting_url="https://employer.example/jobs/recovery"))
        record = apps.create(ApplicationStart(job_id=job.id))
        with apps._db(write=True) as db:
            db.execute("""INSERT INTO application_executions(application_id,request_id,status,updated)
                          VALUES (?,?,'dispatching','2026-12-10T00:00:00+00:00')""", (record["id"], str(uuid4())))
        shutil.copytree(original, restored)
        profile = ProfileStore(restored)
        monkeypatch.setenv("FRIDAY_RECOVERY_MODE", "1")
        restored_templates = TemplateStore(restored / "templates")
        restarted = create_app(profile_store=profile, template_store=restored_templates, local_auth_token=TOKEN)
        async with restarted.router.lifespan_context(restarted), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted), base_url="http://test", headers=AUTH,
        ) as http:
            assert (await http.get(BASE + "/control")).json()["emergency_stop"]
            assert (await http.post(BASE + "/emergency", json={"engaged": False})).status_code == 409
            execution = await http.get(f"/api/applications/{record['id']}/execution")
            assert execution.json()["status"] == "uncertain"
            assert profile.confirmed_application_values(("personal.full_name",), authorized=True) == {
                "personal.full_name": PRIVATE_MARKER}
            saved = (await http.get("/api/templates")).json()
            assert any(row["id"] == str(template.id) and row["locked"] and row["version"] == locked.version
                       for row in saved)
        monkeypatch.delenv("FRIDAY_RECOVERY_MODE")
        reconciled = create_app(profile_store=profile, template_store=restored_templates, local_auth_token=TOKEN)
        assert reconciled.state.workflows.store.policy()[1]  # Explicit release still required.

    asyncio.run(exercise())


def test_workflow_poll_does_not_need_the_write_lock(tmp_path):
    engine = WorkflowEngine(tmp_path)
    assert engine.store.recent() == []
    with sqlite3.connect(engine.store.path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert engine.store.recent() == []


def test_protected_api_and_restart_resume(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def new_app():
        return create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)

    async def exercise():
        first = new_app()
        async with first.router.lifespan_context(first), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=first), base_url="http://testserver",
        ) as http:
            arbitrary_id = str(uuid4())
            for method, route in [
                ("GET", ""), ("POST", ""), ("GET", f"/{arbitrary_id}"),
                ("POST", f"/{arbitrary_id}/pause"), ("POST", f"/{arbitrary_id}/resume"),
                ("POST", f"/{arbitrary_id}/cancel"),
            ]:
                denied = await http.request(method, BASE + route)
                assert denied.status_code == 401
                assert denied.headers["cache-control"] == "no-store"
            http.headers.update(AUTH)
            assert (await http.get(f"{BASE}/{arbitrary_id}")).status_code == 404
            assert (await http.post("/api/profile", json={})).status_code == 201
            assert (await http.put("/api/profile/sensitive", json={
                "personal": {"full_name": PRIVATE_MARKER},
            })).status_code == 200
            assert (await http.put("/api/ai/settings", json={
                "model": "gemini-3.8-flash", "api_key": KEY,
            })).status_code == 204
            for body in [
                {"objective": KEY, "values": [1]},
                {"objective": "sum", "values": [PRIVATE_MARKER]},
                {"objective": "sum", "values": [True]},
                {"objective": "sum", "values": [1] * 33},
                {"objective": "sum", "values": [1001]},
                {"objective": "sum", "values": [1], KEY: PRIVATE_MARKER},
            ]:
                refused = await http.post(BASE, json=body)
                assert refused.status_code == 422
                assert refused.json() == {"detail": "Invalid workflow request."}

            started = await http.post(BASE, json={
                "objective": "sum", "values": [3, 7, -2], "pause_after_plan": True,
            })
            assert started.status_code == 202
            workflow_id = started.json()["id"]

            async def read():
                return (await http.get(f"{BASE}/{workflow_id}")).json()

            paused = await wait_for(read, "interrupted")
            assert paused["stage"] == "execution" and paused["completed_stages"] == ["planning"]
            assert paused["plan"] == {"operation": "sum", "item_count": 3, "delegates": [], "job_catalogue": False}
            assert paused["attempts"] == 0
            assert paused["updated_at"] >= paused["created_at"]

        restarted = new_app()
        async with restarted.router.lifespan_context(restarted), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted), base_url="http://testserver", headers=AUTH,
        ) as http:
            assert (await http.get(BASE)).json() == [paused]
            resumed = await http.post(f"{BASE}/{workflow_id}/resume")
            assert resumed.status_code == 202
            complete = await wait_for(read, "completed")
            assert complete["completed_stages"] == STAGES
            assert complete["attempts"] == 1 and complete["result"] == 8
            assert complete["finished_at"] is not None
            assert (await http.post(f"{BASE}/{workflow_id}/resume")).status_code == 409
            assert (await http.post(f"{BASE}/{workflow_id}/cancel")).status_code == 409

            other = (await http.post(BASE, json={
                "objective": "maximum", "values": [-2, -7], "pause_after_plan": True,
            })).json()
            cancelled = await http.post(f"{BASE}/{other['id']}/cancel")
            assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
            assert (await http.post(f"{BASE}/{other['id']}/cancel")).status_code == 200
            assert (await http.post(f"{BASE}/{other['id']}/resume")).status_code == 409

    asyncio.run(exercise())
    contents = (tmp_path / "workflows.sqlite3").read_bytes()
    for secret in (TOKEN, KEY, PRIVATE_MARKER):
        assert secret.encode() not in contents
        assert secret not in caplog.text


class MockProvider:
    id = "mock"
    label = "Mock provider"

    def __init__(self, responses: list[object]) -> None:
        self.responses = iter(responses)
        self.prompts: list[str] = []

    def validate_model(self, model: str) -> None:
        assert model == "mock-model"

    async def generate_json(self, model, credential, timeout, prompt, schema):
        assert credential.get_secret_value() == KEY
        assert "value" in schema["properties"]
        assert get_current_run_tree() is None
        self.prompts.append(prompt)
        reply = next(self.responses)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, float):
            await asyncio.sleep(reply)
        return json.dumps({"value": reply})


def engine_with_mock(tmp_path: Path, provider: MockProvider) -> WorkflowEngine:
    credentials = CredentialStore(tmp_path)
    credentials.save(provider, "mock-model", 5, SecretStr(KEY))
    gateway = ModelGateway(provider, credentials, generation_enabled=True)
    return WorkflowEngine(tmp_path, model_gateway=gateway)


@pytest.mark.parametrize(("responses", "status", "codes", "attempts"), [
    ([ProviderError("unavailable"), 7], "completed", ["provider_unavailable"], 2),
    ([ProviderError("rate_limited")] * 3, "failed", ["rate_limited"] * 3, 3),
    ([ProviderError("quota_exhausted")], "failed", ["provider_error"], 1),
    ([7.0, 7.0, 7.0], "timed_out", ["attempt_timeout"] * 3, 3),
    ([999], "failed", ["invalid_result"], 1),
    ([RuntimeError(PRIVATE_MARKER)], "failed", ["execution_error"], 1),
])
def test_gateway_mock_retry_timeout_and_validation(tmp_path, monkeypatch, responses, status, codes, attempts):
    monkeypatch.setattr(workflows, "_ATTEMPT_SECONDS", 0.05)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    provider = MockProvider(responses)

    async def exercise():
        engine = engine_with_mock(tmp_path, provider)
        started = engine.start(WorkflowStart(objective="maximum", values=[3, 7, -2]))

        async def read():
            return engine.store.get(started.id).model_dump()

        final = await wait_for(read, status)
        assert [error["code"] for error in final["errors"]] == codes
        assert final["attempts"] == attempts
        assert final["result"] == (7 if status == "completed" else None)
        assert all(KEY not in prompt and PRIVATE_MARKER not in prompt for prompt in provider.prompts)
        await engine.close()

    asyncio.run(exercise())
    assert PRIVATE_MARKER.encode() not in (tmp_path / "workflows.sqlite3").read_bytes()


def test_lease_recovery_and_stale_writer_rejected(tmp_path: Path) -> None:
    async def exercise():
        worker = WorkflowEngine(tmp_path)
        crashed, old_owner = worker.store.claim(WorkflowStart(objective="sum", values=[4]), 0.05)
        crashed.stage = "execution"
        crashed.completed_stages = ["planning"]
        crashed.plan = WorkflowPlan(operation="sum", item_count=1)
        crashed.attempts = 1
        assert worker.store.checkpoint(crashed, old_owner)
        with pytest.raises(WorkflowError, match="already running"):
            worker.start(WorkflowStart(objective="sum", values=[9]))
        await asyncio.sleep(0.06)

        new_worker = WorkflowEngine(tmp_path)
        assert new_worker.store.get(crashed.id).status == "interrupted"
        resumed = new_worker.start(crashed.id)
        assert resumed.attempts == 1 and resumed.stage == "execution"
        assert not worker.store.checkpoint(crashed, old_owner)

        async def read():
            return new_worker.store.get(resumed.id).model_dump()

        result = await wait_for(read, "completed")
        assert result["attempts"] == 2 and result["result"] == 4
        await new_worker.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("action", ["pause", "cancel", "close", "deadline"])
def test_interrupt_in_flight_work(tmp_path, monkeypatch, action):
    if action == "deadline":
        monkeypatch.setattr(workflows, "_EXECUTION_SECONDS", 0.15)
    provider = MockProvider([9.0, 7])

    async def exercise():
        engine = engine_with_mock(tmp_path, provider)
        started = engine.start(WorkflowStart(objective="sum", values=[7]))

        async def read():
            return engine.store.get(started.id).model_dump()

        async with asyncio.timeout(2):
            while not provider.prompts:
                await asyncio.sleep(0.005)
        if action == "close":
            await engine.close()
        elif action != "deadline":
            engine.stop(started.id, cancel=action == "cancel")
        expected = {"close": "interrupted", "pause": "interrupted", "cancel": "cancelled", "deadline": "timed_out"}
        result = await wait_for(read, expected[action])
        assert result["result"] is None and result["attempts"] == 1
        if action == "deadline":
            assert result["errors"][-1]["code"] == "deadline"
        if action in ("pause", "close"):
            engine.start(started.id)
            final = await wait_for(read, "completed")
            assert final["attempts"] == 2
        await engine.close()

    asyncio.run(exercise())
