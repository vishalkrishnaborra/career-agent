import asyncio
import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from backend.ai import CredentialStore, ModelGateway, ProviderError
from backend.gemini import GeminiProvider
from backend.main import create_app
from backend.profile import ProfileStore

TOKEN = "synthetic-local-token-for-ai-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
KEY = "synthetic-gemini-test-key"
REPLACEMENT = "synthetic-replacement-key"
MODEL = "gemini-3.8-flash"
BASE = "/api/ai"


def test_api_key_lifecycle(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    calls = []

    async def gemini(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={
            "name": f"models/{MODEL}", "supportedGenerationMethods": ["generateContent"],
        })

    async def exercise() -> None:
        provider = GeminiProvider(httpx.MockTransport(gemini))

        def transport():
            return httpx.ASGITransport(app=create_app(
                profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN, ai_provider=provider,
            ))

        caplog.set_level("DEBUG")
        async with httpx.AsyncClient(transport=transport(), base_url="http://testserver") as http:
            for method, path in (
                ("GET", "settings"), ("PUT", "settings"), ("POST", "test"), ("DELETE", "key"),
            ):
                response = await http.request(method, f"{BASE}/{path}")
                assert response.status_code == 401
                assert response.headers["cache-control"] == "no-store"

            async def save(**values):
                return await http.put(f"{BASE}/settings", headers=AUTH, json={
                    "model": MODEL, "timeout_seconds": 3, **values,
                })

            invalid = await save(api_key=KEY + "\n")
            assert invalid.status_code == 422 and KEY not in invalid.text
            assert (await save(model="https://example.test", api_key=KEY)).status_code == 422
            assert (await save(api_key=KEY)).status_code == 204
            assert (await save(timeout_seconds=7)).status_code == 204
            for confirmation in ({}, {"confirmed": False}, {"confirmed": "true"}):
                assert (await http.post(f"{BASE}/test", headers=AUTH, json=confirmation)).status_code == 422
            assert not calls
            assert (await http.post(f"{BASE}/test", headers=AUTH, json={"confirmed": True})).status_code == 204
            assert (await save(api_key=REPLACEMENT)).status_code == 204

        async with httpx.AsyncClient(transport=transport(), base_url="http://testserver", headers=AUTH) as http:
            stored = await http.get(f"{BASE}/settings")
            assert stored.headers["cache-control"] == "no-store"
            assert stored.json() == {
                "provider": "gemini", "label": "Google Gemini", "model": MODEL,
                "timeout_seconds": 3, "has_api_key": True,
            }
            assert (await http.post(f"{BASE}/test", json={"confirmed": True})).status_code == 204
            contents = (tmp_path / "ai-settings.sqlite3").read_bytes()
            assert KEY.encode() not in contents and REPLACEMENT.encode() not in contents
            assert not (tmp_path / "profile.sqlite3").exists()
            assert (await http.delete(f"{BASE}/key")).status_code == 204
            assert (await http.get(f"{BASE}/settings")).json() == {**stored.json(), "has_api_key": False}
            failure = await http.post(f"{BASE}/test", json={"confirmed": True})
            assert failure.status_code == 409 and failure.json()["code"] == "not_configured"

    asyncio.run(exercise())
    assert [call.headers["x-goog-api-key"] for call in calls] == [KEY, REPLACEMENT]
    for call in calls:
        assert call.method == "GET"
        assert call.url == f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}"
        assert call.content == b""
    assert KEY not in caplog.text and REPLACEMENT not in caplog.text


@pytest.mark.parametrize(("status", "details", "code"), [
    (400, [{"reason": "API_KEY_INVALID"}], "authentication"),
    (403, [], "authentication"),
    (403, [{"reason": "BILLING_DISABLED"}], "quota_exhausted"),
    (402, [], "quota_exhausted"),
    (429, [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProject"}]}], "quota_exhausted"),
    (429, [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProject"}]}], "rate_limited"),
    (429, [], "limit_unknown"),
    (503, [], "unavailable"),
    (504, [], "timeout"),
    (404, [], "invalid_model"),
    (307, [], "unavailable"),
])
def test_provider_errors_are_normalized(status, details, code) -> None:
    requests = []

    async def mock(request):
        requests.append(request)
        return httpx.Response(
            status, headers={"location": "https://example.test"},
            json={"error": {"message": f"Unsafe upstream diagnostic {KEY}", "details": details}},
        )

    provider = GeminiProvider(httpx.MockTransport(mock))
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.check_connection(MODEL, SecretStr(KEY), 1))
    assert error.value.code == code
    assert KEY not in str(error.value)
    assert len(requests) == 1


def test_provider_deadline_and_network_error() -> None:
    async def slow(request):
        await asyncio.sleep(5)

    async def unavailable(request):
        raise httpx.ConnectError(f"Upstream diagnostic {KEY}")

    for mock, code in ((slow, "timeout"), (unavailable, "unavailable")):
        with pytest.raises(ProviderError) as error:
            asyncio.run(GeminiProvider(httpx.MockTransport(mock)).check_connection(MODEL, SecretStr(KEY), 0.01))
        assert error.value.code == code
        assert KEY not in str(error.value)


@pytest.mark.parametrize(("text", "reason", "valid"), [
    ('{"score":7}', "STOP", True),
    ('{"score":"7"}', "STOP", False),
    ('not-json', "STOP", False),
    ('{"score":7}', "MAX_TOKENS", False),
])
def test_gateway_validates_structured_output_and_disables_generation_by_default(
    tmp_path: Path, text: str, reason: str, valid: bool,
) -> None:
    class Result(BaseModel):
        score: int

    requests = []

    async def mock(request):
        requests.append(request)
        return httpx.Response(200, json={"candidates": [{
            "finishReason": reason,
            "content": {"parts": [{"thought": True, "text": "omitted"}, {"text": text}]},
        }]})

    provider = GeminiProvider(httpx.MockTransport(mock))
    store = CredentialStore(tmp_path)
    store.save(provider, MODEL, 3, SecretStr(KEY))
    with pytest.raises(ProviderError) as disabled:
        asyncio.run(ModelGateway(provider, store).generate("Synthetic prompt", Result))
    assert disabled.value.code == "generation_disabled"
    assert not requests

    call = ModelGateway(provider, store, generation_enabled=True).generate("Synthetic prompt", Result)
    if valid:
        assert asyncio.run(call) == Result(score=7)
    else:
        with pytest.raises(ProviderError) as error:
            asyncio.run(call)
        assert error.value.code == "invalid_response"
    body = json.loads(requests[0].content)
    assert body["contents"] == [{"role": "user", "parts": [{"text": "Synthetic prompt"}]}]
    assert body["generationConfig"]["responseJsonSchema"] == Result.model_json_schema()
    assert KEY not in requests[0].content.decode()


def test_missing_vault_key_fails_closed(tmp_path: Path) -> None:
    async def no_network(request):
        pytest.fail("The provider should not be called without a readable key")

    async def exercise() -> None:
        store = CredentialStore(tmp_path)
        provider = GeminiProvider(httpx.MockTransport(no_network))
        store.save(provider, MODEL, 3, SecretStr(KEY))
        store.vault.key_path.unlink()
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN, ai_provider=provider)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=AUTH,
        ) as http:
            check = await http.post(f"{BASE}/test", json={"confirmed": True})
            assert check.status_code == 503 and KEY not in check.text
            assert (await http.put(f"{BASE}/settings", json={"model": MODEL, "api_key": REPLACEMENT})).status_code == 503
            assert not store.vault.key_path.exists()
            assert (await http.delete(f"{BASE}/key")).status_code == 204

    asyncio.run(exercise())
