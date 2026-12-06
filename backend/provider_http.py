from __future__ import annotations

import asyncio
import json
import math
import re
from typing import Any, Callable

import httpx

from backend.ai import ErrorCode, ProviderError, QuotaSnapshot


def count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 10**12 else None


def dollars(value: object) -> float | None:
    if type(value) not in (int, float, str):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0 <= number <= 10**9 else None


def header_quota(headers: httpx.Headers) -> QuotaSnapshot | None:
    def integer(name: str) -> int | None:
        value = headers.get(name, "")
        return count(int(value)) if len(value) <= 13 and value.isascii() and value.isdecimal() else None

    delay = dollars(headers.get("retry-after"))
    requests = integer("x-ratelimit-remaining-requests")
    tokens = integer("x-ratelimit-remaining-tokens")
    resets = headers.get("x-ratelimit-reset-requests") if requests == 0 else headers.get("x-ratelimit-reset-tokens")
    if delay is None and (requests == 0 or tokens == 0) and resets:
        match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?", resets[:40])
        if match and any(match.groups()):
            hours, minutes, seconds = [float(item or 0) for item in match.groups()]
            delay = hours * 3600 + minutes * 60 + seconds
    if requests is None and tokens is None and delay is None:
        return None
    return QuotaSnapshot(
        remaining_requests=requests, remaining_tokens=tokens,
        retry_after_seconds=min(delay, 86400) if delay is not None else None,
    )


def common_error(status: int, payload: Any) -> ErrorCode:
    details = payload.get("error") if isinstance(payload, dict) else None
    code = details.get("code") if isinstance(details, dict) else None
    if status in (401, 403):
        return "authentication"
    if status == 402 or code == "insufficient_quota":
        return "quota_exhausted"
    if status == 429:
        return "rate_limited"
    if status == 404:
        return "invalid_model"
    if status in (408, 504):
        return "timeout"
    if status >= 500 or 300 <= status < 400:
        return "unavailable"
    return "invalid_request"


async def request_json(
    method: str, url: str, timeout: float, *,
    transport: httpx.AsyncBaseTransport | None,
    headers: dict[str, str] | None = None, body: dict | None = None,
    error_code: Callable[[int, Any], ErrorCode] = common_error,
) -> tuple[dict, QuotaSnapshot | None]:
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False, trust_env=False, transport=transport,
            ) as client, client.stream(method, url, headers=headers, json=body) as response:
                quota = header_quota(response.headers)
                payload = await read_json(response, 2_097_152)
                if not response.is_success:
                    raise ProviderError(error_code(response.status_code, payload), quota=quota)
                if not isinstance(payload, dict):
                    raise ProviderError("invalid_response", quota=quota)
                return payload, quota
    except (TimeoutError, httpx.TimeoutException):
        raise ProviderError("timeout") from None
    except httpx.RequestError:
        raise ProviderError("unavailable") from None


async def read_json(response: httpx.Response, max_bytes: int) -> Any:
    data = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=16_384):
        if len(data) + len(chunk) > max_bytes:
            return None
        data.extend(chunk)
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None
