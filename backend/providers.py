from __future__ import annotations

import asyncio
import re
from time import monotonic
from decimal import Decimal, InvalidOperation

import httpx
from pydantic import SecretStr

from backend.ai import ModelInfo, ProviderError, ProviderReply, QuotaSnapshot
from backend.provider_http import count, dollars, request_json

_SEGMENT = r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}"
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _objects(value: object) -> list[dict]:
    if not isinstance(value, list):
        raise ProviderError("invalid_response")
    return [item for item in value if isinstance(item, dict)]


def _zero_price(value: object) -> bool:
    if type(value) not in (str, int, float) or len(str(value)) > 64:
        return False
    try:
        return Decimal(str(value)) == 0
    except InvalidOperation:
        return False


class _ChatProvider:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def _call(self, method: str, path: str, credential: SecretStr, timeout: float, body: dict | None = None):
        return await request_json(
            method, self._url + path, timeout, transport=self._transport, body=body,
            headers={"Authorization": f"Bearer {credential.get_secret_value()}"},
        )

    async def generate_json(self, model, credential, timeout, prompt, schema) -> ProviderReply:
        self.validate_model(model)
        payload, quota = await self._call("POST", "/chat/completions", credential, timeout, {
            "model": model, "messages": [{"role": "user", "content": prompt}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "friday_result", "schema": schema},
            },
            "max_completion_tokens": 1024,
            **self._options(),
        })
        try:
            choice = payload["choices"][0]
            content = choice["message"]["content"]
            if choice["finish_reason"] != "stop" or not isinstance(content, str) or not content.strip():
                raise ValueError
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("invalid_response", quota=quota) from None
        usage = payload.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return ProviderReply(
            text=content, input_tokens=count(usage.get("prompt_tokens")),
            output_tokens=count(usage.get("completion_tokens")),
            reported_cost_usd=dollars(usage.get("cost")), quota=quota,
        )

    def _options(self) -> dict:
        return {}


class GroqProvider(_ChatProvider):
    id = "groq"
    label = "Groq"
    _url = "https://api.groq.com/openai/v1"

    def validate_model(self, model: str) -> None:
        if not re.fullmatch(rf"{_SEGMENT}(?:/{_SEGMENT})?", model):
            raise ProviderError("invalid_model")

    async def check_connection(self, model, credential, timeout) -> ModelInfo:
        self.validate_model(model)
        catalog, quota = await self._call("GET", "/models", credential, timeout)
        entry = next((item for item in _objects(catalog.get("data")) if item.get("id") == model), None)
        if entry is None or entry.get("active") is False:
            raise ProviderError("invalid_model")
        return ModelInfo(context_tokens=count(entry.get("context_window")) or None, quota=quota)


class OpenRouterProvider(_ChatProvider):
    id = "openrouter"
    label = "OpenRouter"
    _url = "https://openrouter.ai/api/v1"

    def validate_model(self, model: str) -> None:
        if not re.fullmatch(rf"{_SEGMENT}/{_SEGMENT}(?::free)?", model):
            raise ProviderError("invalid_model")

    def _options(self) -> dict:
        return {"provider": {
            "allow_fallbacks": False, "require_parameters": True,
            "max_price": {"prompt": 0, "completion": 0, "request": 0},
        }}

    async def check_connection(self, model, credential, timeout) -> ModelInfo:
        self.validate_model(model)
        try:
            async with asyncio.timeout(timeout):
                key, _ = await self._call("GET", "/key", credential, timeout)
                catalog, _ = await self._call("GET", "/models", credential, timeout)
        except TimeoutError:
            raise ProviderError("timeout") from None
        account = key.get("data")
        if not isinstance(account, dict):
            raise ProviderError("invalid_response")
        if account.get("disabled") is True:
            raise ProviderError("authentication")
        entry = next((item for item in _objects(catalog.get("data")) if item.get("id") == model), None)
        if entry is None:
            raise ProviderError("invalid_model")
        pricing = entry.get("pricing")
        free = (
            model.endswith(":free") and account.get("is_free_tier") is True and isinstance(pricing, dict)
            and {"prompt", "completion", "request"}.issubset(pricing)
            and all(_zero_price(value) for value in pricing.values())
        )
        params = entry.get("supported_parameters")
        daily = account.get("free_model_daily_requests")
        remaining = count(daily.get("remaining")) if isinstance(daily, dict) else None
        return ModelInfo(
            structured=isinstance(params, list) and "structured_outputs" in params,
            context_tokens=count(entry.get("context_length")) or None, zero_cost_verified=free,
            quota=QuotaSnapshot(remaining_requests=remaining) if remaining is not None else None,
        )

    async def generate_json(self, model, credential, timeout, prompt, schema) -> ProviderReply:
        if not model.endswith(":free"):
            raise ProviderError("invalid_model")
        return await super().generate_json(model, credential, timeout, prompt, schema)


class OllamaProvider:
    id = "ollama"
    label = "Ollama"
    _url = "http://127.0.0.1:11434"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._warm_lock = asyncio.Lock()
        self._warmed_model = None
        self._warm_until = 0.0

    async def warm_model(self, model, credential):
        """Coalesce promptless local loads without charging a generation reservation."""
        async with self._warm_lock:
            if model == self._warmed_model and monotonic() < self._warm_until:
                return
            await self.check_connection(model, credential, 3)
            status = await self._call("POST", "/api/generate", 65, {
                "model": model, "stream": False, "keep_alive": "2m",
            })
            if status.get("done") is not True or status.get("done_reason") != "load":
                raise ProviderError("invalid_response")
            self._warmed_model = model
            self._warm_until = monotonic() + 90

    def validate_model(self, model: str) -> None:
        if "cloud" in model.casefold() or not re.fullmatch(rf"{_SEGMENT}(?:/{_SEGMENT})?(?::{_SEGMENT})?", model):
            raise ProviderError("invalid_model")

    async def _call(self, method: str, path: str, timeout: float, body: dict | None = None) -> dict:
        payload, _ = await request_json(
            method, self._url + path, timeout, transport=self._transport, body=body,
        )
        return payload

    async def check_connection(self, model, credential, timeout) -> ModelInfo:
        self.validate_model(model)
        names = {model} if ":" in model else {model, f"{model}:latest"}
        try:
            async with asyncio.timeout(timeout):
                listing = await self._call("GET", "/api/tags", timeout)
                installed = next((
                    item for item in _objects(listing.get("models"))
                    if item.get("name") in names and _DIGEST.fullmatch(str(item.get("digest", "")))
                    and not item.get("remote_model") and not item.get("remote_host")
                ), None)
                if installed is None:
                    raise ProviderError("invalid_model")
                details = await self._call("POST", "/api/show", timeout, {"model": model})
        except TimeoutError:
            raise ProviderError("timeout") from None
        if details.get("remote_model") or details.get("remote_host"):
            raise ProviderError("invalid_model")
        info = details.get("model_info")
        limits = [
            length for name, value in info.items()
            if name.endswith(".context_length") and (length := count(value))
        ] if isinstance(info, dict) else []
        capabilities = details.get("capabilities")
        return ModelInfo(
            structured=isinstance(capabilities, list) and "completion" in capabilities,
            context_tokens=min(limits, default=None), zero_cost_verified=True,
        )

    async def generate_json(self, model, credential, timeout, prompt, schema) -> ProviderReply:
        self.validate_model(model)
        try:
            result = await self._call("POST", "/api/chat", timeout, {
                "model": model, "messages": [{"role": "user", "content": prompt}],
                "stream": False, "think": False, "format": schema, "keep_alive": "2m",
                "options": {"num_predict": 1024, "temperature": 0},
            })
        except (ProviderError, asyncio.CancelledError):
            self._warm_until = 0
            raise
        message = result.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if result.get("done") is not True or result.get("done_reason") != "stop" or not isinstance(content, str) or not content.strip():
            raise ProviderError("invalid_response")
        if self._warmed_model == model:
            self._warm_until = monotonic() + 90
        return ProviderReply(
            text=content, input_tokens=count(result.get("prompt_eval_count")),
            output_tokens=count(result.get("eval_count")),
        )
