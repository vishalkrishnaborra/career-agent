from __future__ import annotations

import re
from typing import Any

import httpx
from pydantic import SecretStr

from backend.ai import ErrorCode, ModelInfo, ProviderError, ProviderReply, QuotaSnapshot
from backend.provider_http import count, request_json

_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_MODEL_NAME = re.compile(r"gemini-[0-9][a-z0-9.-]{0,63}")


def _error_code(status: int, payload: Any) -> ErrorCode:
    error = payload.get("error") if isinstance(payload, dict) else None
    error = error if isinstance(error, dict) else {}
    details = error.get("details")
    details = details if isinstance(details, list) else []
    reasons = {
        str(detail.get("reason", "")).upper()
        for detail in details if isinstance(detail, dict)
    }
    reasons.add(str(error.get("status", "")).upper())
    if reasons.intersection({
        "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED",
        "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED",
    }):
        return "authentication"
    if status == 402 or reasons.intersection({"BILLING_DISABLED", "QUOTA_EXCEEDED", "PAYMENT_REQUIRED"}):
        return "quota_exhausted"
    if status in (401, 403):
        return "authentication"
    if status == 429:
        identifiers = [
            str(violation.get("quotaId", "")).lower()
            for detail in details if isinstance(detail, dict) and isinstance(detail.get("violations"), list)
            for violation in detail["violations"] if isinstance(violation, dict)
        ]
        if any("perday" in item or "permonth" in item for item in identifiers):
            return "quota_exhausted"
        if "RATE_LIMIT_EXCEEDED" in reasons or any(
            "perminute" in item or "persecond" in item for item in identifiers
        ):
            return "rate_limited"
        return "limit_unknown"
    if status == 404:
        return "invalid_model"
    if status in (408, 504):
        return "timeout"
    if status >= 500 or 300 <= status < 400:
        return "unavailable"
    return "invalid_request"


class GeminiProvider:
    id = "gemini"
    label = "Google Gemini"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def validate_model(self, model: str) -> None:
        if not _MODEL_NAME.fullmatch(model):
            raise ProviderError("invalid_model")

    async def _request(
        self, method: str, model: str, key: SecretStr, timeout: float,
        body: dict[str, Any] | None = None,
    ) -> tuple[dict, QuotaSnapshot | None]:
        self.validate_model(model)
        endpoint = f"{_BASE_URL}/{model}" + (":generateContent" if method == "POST" else "")
        return await request_json(
            method, endpoint, timeout, transport=self._transport,
            headers={"x-goog-api-key": key.get_secret_value()}, body=body, error_code=_error_code,
        )

    async def check_connection(self, model: str, credential: SecretStr, timeout: float) -> ModelInfo:
        payload, quota = await self._request("GET", model, credential, timeout)
        methods = payload.get("supportedGenerationMethods")
        if payload.get("name") != f"models/{model}" or not isinstance(methods, list):
            raise ProviderError("invalid_response")
        if "generateContent" not in methods:
            raise ProviderError("invalid_model")
        return ModelInfo(structured=True, context_tokens=count(payload.get("inputTokenLimit")) or None, quota=quota)

    async def generate_json(
        self, model: str, credential: SecretStr, timeout: float,
        prompt: str, schema: dict[str, Any],
    ) -> ProviderReply:
        payload, quota = await self._request("POST", model, credential, timeout, {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "maxOutputTokens": 1024,
            },
        })
        try:
            candidate = payload["candidates"][0]
            if candidate["finishReason"] != "STOP":
                raise ValueError
            parts = candidate["content"]["parts"]
            if not isinstance(parts, list):
                raise ValueError
            text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
            if not text.strip():
                raise ValueError
            usage = payload.get("usageMetadata")
            usage = usage if isinstance(usage, dict) else {}
            completion = count(usage.get("candidatesTokenCount"))
            if completion is not None:
                completion += count(usage.get("thoughtsTokenCount")) or 0
            return ProviderReply(
                text=text, input_tokens=count(usage.get("promptTokenCount")),
                output_tokens=completion, quota=quota,
            )
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise ProviderError("invalid_response") from None
