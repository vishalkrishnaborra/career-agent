"""Execute allowlisted workspace requests against the existing loopback API."""

import base64
import json
import re
import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from backend.config import PROJECT_ROOT


_ROUTES = json.loads((PROJECT_ROOT / "cloud/workspace-routes.json").read_text(encoding="utf-8"))
_TEMPLATES = [
    (re.compile(re.sub(r"\\\{[a-z_]+\\\}", lambda _: r"[A-Za-z0-9_.:\-]{1,128}", re.escape(path))), methods)
    for path, methods in _ROUTES.items() if "{" in path
]
_MEDIA = {"application/json", "application/pdf", "application/octet-stream", "image/png", "image/jpeg",
          "image/webp", "text/plain"}
_BODY_LIMIT = 540_000


def allowed_route(method, path):
    if not isinstance(path, str) or len(path) > 4096 or re.search(r"[\\#\x00-\x1f]", path):
        return False
    target = urlsplit(path)
    if (target.netloc or target.scheme or not re.fullmatch(r"/api(?:/[A-Za-z0-9_.:-]+)+", target.path)
            or any(segment in {".", ".."} for segment in target.path.split("/"))):
        return False
    methods = _ROUTES.get(target.path)
    if methods is None:
        methods = next((methods for rule, methods in _TEMPLATES if rule.fullmatch(target.path)), ())
    return method in methods


def _execute(local, token, command):
    path, method, media = (command.get(name) for name in ("path", "method", "type"))
    if not allowed_route(method, path):
        raise ValueError("Workspace route unavailable.")
    if media and not re.fullmatch(
        r"(?:application/json(?:; charset=utf-8)?|multipart/form-data; boundary=[A-Za-z0-9'()+_,./:=?\-]{1,100})",
        media, re.IGNORECASE,
    ):
        raise ValueError("Workspace media type unavailable.")
    data = base64.b64decode(command["data"], validate=True)
    if len(data) > _BODY_LIMIT or (method == "GET" and (data or media)):
        raise ValueError("Invalid workspace payload.")
    if method == "PUT" and urlsplit(path).path == "/api/ai/settings":
        settings = json.loads(data)
        if not isinstance(settings, dict) or settings.keys() - {"model", "timeout_seconds"}:
            raise ValueError("Provider credentials are local-only.")
    headers = {"Authorization": f"Bearer {token}"}
    if media:
        headers["Content-Type"] = media
    with local.stream(method, path, headers=headers, content=data) as response:
        result_type = response.headers.get("Content-Type", "application/json").split(";", 1)[0].strip()
        if result_type not in _MEDIA or response.is_redirect:
            raise ValueError("Unsupported local response.")
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > _BODY_LIMIT:
                raise ValueError("Local response exceeds the relay limit.")
            body.extend(chunk)
        return response.status_code, result_type, body


def relay_workspace(cloud, local, token, may_read, stop):
    """Drain bounded bursts without replaying a claimed mutation."""
    while not stop.is_set():
        delay = 4
        try:
            if may_read():
                local.get("/api/health", timeout=3).raise_for_status()
            for _ in range(12):
                if stop.is_set() or not may_read():
                    break
                claim = cloud.post("/worker/v1/workspace/claim")
                claim.raise_for_status()
                task = claim.json()["task"]
                if task is None:
                    break
                identifier, lease = (str(UUID(task[name])) for name in ("id", "lease"))
                if task["expires"] <= time.time() * 1000 or not may_read():
                    continue
                try:
                    status, media, body = _execute(local, token, task["command"])
                except (httpx.HTTPError, ValueError, TypeError, KeyError):
                    status, media, body = 409, "application/json", (
                        b'{"detail":"The local request did not return a usable result. Check the workspace record before repeating an action."}'
                    )
                if not may_read():
                    status, media, body = 503, "application/json", b'{"detail":"Local workspace access is paused."}'
                receipt = cloud.post("/worker/v1/workspace/finish", json={
                    "id": identifier, "lease": lease, "status": status, "type": media,
                    "data": base64.b64encode(body).decode("ascii"),
                })
                if receipt.status_code != 409:
                    receipt.raise_for_status()
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            delay = 30
        stop.wait(delay)
