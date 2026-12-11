from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from backend.ai import CredentialStore, ModelInfo, ProviderError, ProviderReply, QuotaSnapshot
from backend.main import create_app
from backend.profile import ProfileStore
from backend.providers import GroqProvider, OllamaProvider, OpenRouterProvider
from backend.routing import ModelRouter, RoutingPaused, RoutingPreferences
from backend.workflow_store import WorkflowStart
from backend.workflows import WorkflowEngine

TOKEN = "synthetic-routing-local-token-2026"
GROQ_KEY = "synthetic-routing-groq-key"
ROUTER_KEY = "synthetic-routing-openrouter-key"
FREE = "owner/mock-model:free"
LOCAL = "example:latest"


class Result(BaseModel):
    value: int


def test_provider_metadata_and_payloads() -> None:
    observed = []

    async def transport(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        assert not request.url.query
        path = request.url.path
        if path == "/openai/v1/models":
            assert request.headers["authorization"] == f"Bearer {GROQ_KEY}"
            return httpx.Response(200, headers={"x-ratelimit-remaining-requests": "12"}, json={
                "data": [{"id": "owner/groq-mock", "context_window": 20000}],
            })
        if path == "/api/v1/key":
            assert request.headers["authorization"] == f"Bearer {ROUTER_KEY}"
            return httpx.Response(200, json={"data": {
                "is_free_tier": True, "free_model_daily_requests": {"remaining": 7},
                "label": ROUTER_KEY,
            }})
        if path == "/api/v1/models":
            return httpx.Response(200, json={"data": [{
                "id": FREE, "pricing": {"prompt": "0", "completion": "0", "request": "0"},
                "supported_parameters": ["structured_outputs"], "context_length": 20000,
            }]})
        if path == "/api/v1/chat/completions" or path == "/openai/v1/chat/completions":
            request_json = json.loads(request.content)
            assert request_json["response_format"]["json_schema"]["schema"] == Result.model_json_schema()
            if path.startswith("/api/"):
                assert request_json["provider"]["allow_fallbacks"] is False
                assert set(request_json["provider"]["max_price"].values()) == {0}
            return httpx.Response(200, json={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"value": 4}'}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost": 0},
            })
        assert request.url.host == "127.0.0.1" and request.url.port == 11434
        assert "authorization" not in request.headers
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": LOCAL, "digest": "a" * 64}]})
        if path == "/api/show":
            assert json.loads(request.content) == {"model": LOCAL}
            return httpx.Response(200, json={
                "capabilities": ["completion"], "model_info": {"llama.context_length": 8192},
            })
        assert path == "/api/chat"
        body = json.loads(request.content)
        assert body["stream"] is False and body["format"] == Result.model_json_schema()
        return httpx.Response(200, json={
            "done": True, "done_reason": "stop", "message": {"content": '{"value": 4}'},
            "prompt_eval_count": 5, "eval_count": 2,
        })

    async def exercise():
        clients = httpx.MockTransport(transport)
        groq, remote, local = GroqProvider(clients), OpenRouterProvider(clients), OllamaProvider(clients)
        groq_info = await groq.check_connection("owner/groq-mock", SecretStr(GROQ_KEY), 1)
        assert not groq_info.zero_cost_verified and groq_info.quota.remaining_requests == 12
        info = await remote.check_connection(FREE, SecretStr(ROUTER_KEY), 1)
        assert info.zero_cost_verified and info.quota.remaining_requests == 7 and info.structured
        info = await local.check_connection(LOCAL, SecretStr(""), 1)
        assert info.zero_cost_verified and info.structured and info.context_tokens == 8192
        for provider, model, key in [(groq, "owner/groq-mock", GROQ_KEY), (remote, FREE, ROUTER_KEY), (local, LOCAL, "")]:
            reply = await provider.generate_json(model, SecretStr(key), 1, "public test", Result.model_json_schema())
            assert Result.model_validate_json(reply.text).value == 4
            assert reply.input_tokens in (3, 5) and reply.output_tokens == 2

    asyncio.run(exercise())
    assert len(observed) == 8


@pytest.mark.parametrize(("price", "free_tier"), [(None, True), ("1e-900", True), ("0", False), ("0", None)])
def test_openrouter_unknown_or_nonzero_pricing_is_ineligible(price, free_tier) -> None:
    async def transport(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"is_free_tier": free_tier}})
        return httpx.Response(200, json={"data": [{
            "id": FREE, "pricing": {"prompt": price, "completion": 0, "request": 0},
            "supported_parameters": ["structured_outputs"], "context_length": 10000,
        }]})

    provider = OpenRouterProvider(httpx.MockTransport(transport))
    assert not asyncio.run(provider.check_connection(FREE, SecretStr(ROUTER_KEY), 1)).zero_cost_verified


def test_ollama_refuses_cloud_models_and_redirects() -> None:
    async def cloud(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{
            "name": LOCAL, "digest": "a" * 64, "remote_host": "https://example.test",
        }]})

    provider = OllamaProvider(httpx.MockTransport(cloud))
    with pytest.raises(ProviderError, match="selected model"):
        asyncio.run(provider.check_connection(LOCAL, SecretStr(""), 1))
    with pytest.raises(ProviderError, match="selected model"):
        provider.validate_model("model:cloud")

    calls = []

    async def redirect(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": "https://example.test"})

    with pytest.raises(ProviderError, match="unavailable"):
        asyncio.run(OllamaProvider(httpx.MockTransport(redirect)).check_connection(LOCAL, SecretStr(""), 1))
    assert len(calls) == 1 and calls[0].url.host == "127.0.0.1"


def test_ollama_warmup_is_promptless_coalesced_and_resets_after_disconnect():
    calls = []
    fail_chat = True

    async def wire(request):
        path = request.url.path
        calls.append(path)
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": LOCAL, "digest": "a" * 64}]})
        if path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"],
                                            "model_info": {"test.context_length": 8192}})
        if path == "/api/generate":
            assert json.loads(request.content) == {"model": LOCAL, "stream": False, "keep_alive": "2m"}
            await asyncio.sleep(0.01)
            return httpx.Response(200, json={"done": True, "done_reason": "load"})
        if fail_chat:
            raise httpx.ConnectError("synthetic disconnect", request=request)
        return httpx.Response(200, json={"done": True, "done_reason": "stop", "message": {"content": '{"value":42}'}})

    async def exercise():
        nonlocal fail_chat
        provider = OllamaProvider(httpx.MockTransport(wire))
        key = SecretStr("")
        await asyncio.gather(*(provider.warm_model(LOCAL, key) for _ in range(5)))
        assert calls.count("/api/generate") == 1
        with pytest.raises(ProviderError):
            await provider.generate_json(LOCAL, key, 1, "Synthetic", Result.model_json_schema())
        await provider.warm_model(LOCAL, key)
        fail_chat = False
        result = await provider.generate_json(LOCAL, key, 1, "Synthetic", Result.model_json_schema())
        assert Result.model_validate_json(result.text).value == 42
        assert calls.count("/api/generate") == 2

    asyncio.run(exercise())


class MockProvider:
    def __init__(self, provider_id: str, replies=(), *, verified=True, context=30000):
        self.id = self.label = provider_id
        self.replies = iter(replies)
        self.info = ModelInfo(structured=True, zero_cost_verified=verified, context_tokens=context)
        self.prompts: list[str] = []
        self.checks = 0

    def validate_model(self, model):
        assert model

    async def check_connection(self, model, key, timeout):
        self.checks += 1
        return self.info.model_copy(deep=True)

    async def generate_json(self, model, key, timeout, prompt, schema):
        self.prompts.append(prompt)
        response = next(self.replies)
        if isinstance(response, ProviderError):
            raise response
        return ProviderReply(
            text=json.dumps({"value": response}), input_tokens=2, output_tokens=3, reported_cost_usd=0,
        ) if isinstance(response, int) else response


def configure(path, *providers, enabled=True):
    credentials = CredentialStore(path)
    for provider in providers:
        key = None if provider.id == "ollama" else SecretStr("synthetic-key-for-" + provider.id)
        credentials.save(provider, "mock-model", 1, key)
    return ModelRouter({provider.id: provider for provider in providers}, credentials, generation_enabled=enabled)


def test_public_duplicates_share_validated_response_and_report_redacted_metrics(tmp_path):
    remote = MockProvider("openrouter", replies=[42])
    router = configure(tmp_path, remote)

    async def exercise():
        answers = await asyncio.gather(*(router.generate("synthetic input", Result, privacy="public",
            allowed_cloud=frozenset({"openrouter"})) for _ in range(5)))
        assert [answer.value for answer in answers] == [42] * 5 and len(remote.prompts) == 1
        decisions = router.store.decisions()
        assert [item.outcome for item in decisions].count("cache_hit") == 4
        assert all(item.context_bytes > 0 and item.provider == "openrouter" for item in decisions)
        assert "synthetic input" not in str(decisions)

    asyncio.run(exercise())


def test_adaptive_order_uses_observed_latency_without_widening_privacy(tmp_path):
    from backend.routing import RoutingDecision

    local, remote = MockProvider("ollama", replies=[1]), MockProvider("openrouter", replies=[2])
    router = configure(tmp_path, local, remote)
    router.store.save_preferences(RoutingPreferences(adaptive=True, cache_seconds=0))

    async def exercise():
        await router.check(local)
        await router.check(remote)
        for _ in range(3):
            for name, delay in (("ollama", 500), ("openrouter", 10)):
                router.store.record_decision(RoutingDecision(task="planning", privacy="public", provider=name,
                    outcome="selected", latency_ms=delay, context_bytes=100, pinned=False))
        allowed = frozenset({"openrouter"})
        assert (await router.generate("public sample", Result, privacy="public", allowed_cloud=allowed)).value == 2
        assert router.store.decisions()[0].strategy == "latency"
        assert (await router.generate("private sample", Result, privacy="local", allowed_cloud=allowed)).value == 1
        assert remote.prompts == ["public sample"]

    asyncio.run(exercise())


def test_gemini_confirmation_is_scoped_and_quota_stops_fallback(tmp_path):
    gemini = MockProvider("gemini", replies=[7, ProviderError("quota_exhausted")], verified=False)
    fallback = MockProvider("openrouter")
    router = configure(tmp_path, gemini, fallback)
    router.store.save_preferences(RoutingPreferences(planning=["gemini"], cache_seconds=0))

    async def exercise():
        auth = frozenset({"gemini", "openrouter"})

        async def generate(privacy="public"):
            return await router.generate("synthetic numbers", Result, privacy=privacy, allowed_cloud=auth)

        with pytest.raises(RoutingPaused):
            await generate()
        assert not gemini.prompts
        router.store.confirm_gemini(True)
        assert router.view(gemini).free_tier_confirmed
        assert not router.view(gemini).zero_cost_verified
        with pytest.raises(RoutingPaused):
            await generate("local")
        assert (await generate()).value == 7
        router.store.save_preferences(RoutingPreferences(planning=["gemini", "openrouter"], cache_seconds=0))
        for _ in range(2):
            with pytest.raises(RoutingPaused):
                await generate()
        assert len(gemini.prompts) == 2 and not fallback.prompts
        router.credentials.save(gemini, "other-model", 1, None)
        router.credentials.save(gemini, "mock-model", 1, None)
        assert not router.view(gemini).free_tier_confirmed
        assert router.view(gemini).has_api_key

    asyncio.run(exercise())


def test_task_fallback_billing_privacy_cache_and_usage(tmp_path):
    local = MockProvider("ollama", replies=[ProviderError("unavailable"), 3, 4])
    remote = MockProvider("openrouter", replies=[2, 5])
    unknown = MockProvider("groq", verified=False)
    router = configure(tmp_path, local, remote, unknown)
    router.store.save_preferences(RoutingPreferences(evaluation=["groq", "ollama", "openrouter"]))

    async def exercise():
        auth = frozenset({"groq", "openrouter"})
        assert (await router.generate("public sample", Result, task="evaluation", privacy="public", allowed_cloud=auth)).value == 2
        assert not unknown.prompts
        assert (await router.generate("public sample", Result, task="evaluation", privacy="public", allowed_cloud=auth)).value == 2
        assert len(remote.prompts) == 1
        await asyncio.sleep(0.17)
        assert (await router.generate("private sample", Result, privacy="local", allowed_cloud=auth)).value == 3
        assert (await router.generate("private sample", Result, privacy="local", allowed_cloud=auth)).value == 4
        assert remote.prompts == ["public sample"]
        router.store.save_preferences(RoutingPreferences(extraction=["openrouter"]))
        with pytest.raises(RoutingPaused):
            await router.generate("public sample", Result, task="extraction", privacy="public")
        assert (await router.generate("public sample", Result, task="extraction", privacy="public", allowed_cloud=auth)).value == 5

    asyncio.run(exercise())
    ledger = {row.provider: row for row in router.store.usage(router.providers)}
    assert ledger["ollama"].requests == 3 and ledger["ollama"].responses == 2
    assert ledger["openrouter"].requests == 2 and ledger["openrouter"].output_tokens == 6
    assert ledger["openrouter"].estimated_cost_usd == 0
    assert ledger["groq"].checks == 1 and ledger["groq"].requests == 0
    database = router.credentials.path.read_bytes()
    assert b"public sample" not in database and b"private sample" not in database and b"synthetic-key-for-" not in database


@pytest.mark.skipif(not os.getenv("FRIDAY_TEST_OLLAMA"), reason="requires an installed loopback Ollama model")
def test_real_ollama_fallback_after_simulated_free_quota(tmp_path):
    local = OllamaProvider()
    limited = MockProvider("openrouter", replies=[ProviderError("quota_exhausted")])
    router = configure(tmp_path, local, limited)
    router.credentials.save(local, os.environ["FRIDAY_TEST_OLLAMA"], 30, None)
    router.store.save_preferences(RoutingPreferences(planning=["openrouter", "ollama"], cache_seconds=0, retries=0))

    async def exercise():
        prompt = 'Return this test object exactly: {"value":42}'
        auth = frozenset({"openrouter"})
        assert (await router.generate(prompt, Result, privacy="public", allowed_cloud=auth)).value == 42
        assert (await router.generate(prompt, Result, privacy="public", allowed_cloud=auth)).value == 42
        assert limited.prompts == [prompt]
        local_row = next(item for item in router.store.usage(router.providers) if item.provider == "ollama")
        assert local_row.responses == 2

    asyncio.run(exercise())


@pytest.mark.parametrize("code", ["rate_limited", "quota_exhausted"])
def test_quota_cooldown_pauses_and_later_recovers(tmp_path, code, monkeypatch):
    clock = time.time()
    monkeypatch.setattr("backend.routing.time.time", lambda: clock)
    local = MockProvider("ollama", replies=[
        ProviderError(code, quota=QuotaSnapshot(remaining_requests=0, retry_after_seconds=5)), 7,
    ])
    provider = MockProvider("openrouter", replies=[6])
    router = configure(tmp_path, local, provider)

    async def exercise():
        nonlocal clock
        answer = await router.generate("public", Result, privacy="public", allowed_cloud=frozenset({"openrouter"}))
        assert answer.value == 6
        with pytest.raises(RoutingPaused) as paused:
            await router.generate("private", Result)
        assert paused.value.retry_at == clock + 5
        assert router.view(local).quota.remaining_requests == 0
        clock += 6
        assert (await router.generate("private", Result)).value == 7
        assert local.checks == 2

    asyncio.run(exercise())


def test_retry_bounds_context_and_atomic_daily_budget(tmp_path):
    local = MockProvider("ollama", replies=[ProviderError("unavailable"), 7, 8])
    router = configure(tmp_path, local)
    router.store.save_preferences(RoutingPreferences(daily_requests=2, retries=1, context_bytes=1024))

    async def exercise():
        with pytest.raises(ProviderError) as oversized:
            await router.generate("x" * 1024, Result)
        assert oversized.value.code == "context_limit" and not local.prompts
        assert (await router.generate("small", Result)).value == 7
        with pytest.raises(RoutingPaused) as paused:
            await router.generate("uncached", Result)
        assert paused.value.retry_at is not None

    asyncio.run(exercise())
    assert router.store.usage(router.providers)[0].requests == 2
    assert len(local.prompts) == 2


def test_slow_provider_times_out_before_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.routing._PROVIDER_TIMEOUT", 0.03)
    local = MockProvider("ollama")
    cloud = MockProvider("openrouter", replies=[8])
    router = configure(tmp_path, local, cloud)

    async def slow(*args):
        await asyncio.sleep(5)

    monkeypatch.setattr(local, "generate_json", slow)

    async def exercise():
        assert (await router.generate(
            "public", Result, privacy="public", allowed_cloud=frozenset({"openrouter"}),
        )).value == 8
        assert router.view(local).blocked_until is not None

    asyncio.run(exercise())
    assert router.store.usage(router.providers)[0].requests == 1


def test_context_capability_and_cost_alert(tmp_path):
    small = MockProvider("ollama", context=100)
    charged = MockProvider("openrouter", replies=[ProviderReply(text='{"value": 7}', reported_cost_usd=0.01)])
    router = configure(tmp_path, small, charged)

    async def exercise():
        for _ in range(2):
            with pytest.raises(RoutingPaused):
                await router.generate("test", Result, privacy="public", allowed_cloud=frozenset({"openrouter"}))
        assert not small.prompts
        assert charged.prompts == ["test"] and router.view(charged).cost_alert

    asyncio.run(exercise())
    assert router.store.usage(router.providers)[1].reported_cost_usd == 0.01


def test_disabled_router_and_paused_workflow(tmp_path):
    provider = MockProvider("ollama", replies=[5], verified=False)
    router = configure(tmp_path, provider, enabled=False)

    async def exercise():
        with pytest.raises(ProviderError) as disabled:
            await router.generate("test", Result)
        assert disabled.value.code == "generation_disabled" and provider.checks == 0
        enabled = ModelRouter(router.providers, router.credentials, generation_enabled=True)
        engine = WorkflowEngine(tmp_path, model_gateway=enabled)
        try:
            run = engine.start(WorkflowStart(objective="sum", values=[5]))
            async with asyncio.timeout(3):
                while engine.store.get(run.id).status == "running":
                    await asyncio.sleep(0.02)
            stored = engine.store.get(run.id)
            assert stored.status == "interrupted" and stored.errors[-1].code == "routing_paused"
            assert stored.result is None and not provider.prompts
        finally:
            await engine.close()

    asyncio.run(exercise())


def test_protected_settings_independent_keys_and_status(tmp_path):
    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        router = app.state.model_gateway
        providers = [MockProvider("groq", verified=False), MockProvider("openrouter"), MockProvider("ollama")]
        router.providers.update({item.id: item for item in providers})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            for path in ("providers", "routing", "usage"):
                assert (await client.get("/api/ai/" + path)).status_code == 401
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            for name, model, key in [("groq", "mock-groq", GROQ_KEY), ("openrouter", FREE, ROUTER_KEY), ("ollama", LOCAL, None)]:
                args = {"model": model, **({"api_key": key} if key else {})}
                assert (await client.put(f"/api/ai/settings?provider={name}", json=args)).status_code == 204
                assert (await client.post(f"/api/ai/test?provider={name}", json={"confirmed": False})).status_code == 422
                assert (await client.post(f"/api/ai/test?provider={name}", json={"confirmed": True})).status_code == 204
            checked = await client.get("/api/ai/providers")
            assert checked.headers["cache-control"] == "no-store"
            assert TOKEN not in checked.text and GROQ_KEY not in checked.text and ROUTER_KEY not in checked.text
            rows = {item["provider"]: item for item in checked.json()}
            assert rows["groq"]["connection"] == "connected" and not rows["groq"]["zero_cost_verified"]
            assert rows["openrouter"]["zero_cost_verified"]
            assert rows["ollama"]["requires_key"] is False
            assert (await client.put("/api/ai/routing", json={"planning": ["ollama", "ollama"]})).status_code == 422
            assert (await client.put("/api/ai/routing", json={"planning": ["openrouter", "ollama"], "daily_requests": 8})).status_code == 204
            assert (await client.get("/api/ai/routing")).json()["daily_requests"] == 8
            assert (await client.delete("/api/ai/key?provider=groq")).status_code == 204
            assert router.credentials.configured("openrouter")[2].get_secret_value() == ROUTER_KEY
            with pytest.raises(ProviderError) as missing:
                router.credentials.configured("groq")
            assert missing.value.code == "not_configured"
            assert sum(row["checks"] for row in (await client.get("/api/ai/usage")).json()) == 3

    asyncio.run(exercise())
