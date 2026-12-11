import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.profile import ProfileStore
from backend.sessions import ABSOLUTE, COOKIE, CSRF_HEADER, IDLE, SETUP_TTL, dashboard_origins, digest

ORIGIN = "https://dashboard.example.test"
LEGACY = "synthetic-existing-local-owner-key-2026"


def start(data: Path, at, monkeypatch, *, bearer=""):
    monkeypatch.setenv("FRIDAY_DASHBOARD_ORIGIN", ORIGIN)
    app = create_app(profile_store=ProfileStore(data), local_auth_token=bearer)
    app.state.sessions.clock = lambda: at[0]
    return app, TestClient(app, base_url=ORIGIN)


def login(client, code):
    return client.post("/api/session", json={"code": code}, headers={"Origin": ORIGIN})


def cookie_headers(csrf):
    return {"Origin": ORIGIN, CSRF_HEADER: csrf}


def test_cookie_auth_persists_across_app_restart_and_still_requires_workflow_approval(tmp_path, monkeypatch):
    at = [200_000.]
    first, client = start(tmp_path, at, monkeypatch)
    for path in ("/api/profile", "/api/ai/providers", "/api/templates", "/api/workflows", "/api/applications", "/api/communications/gmail"):
        response = client.get(path)
        assert response.status_code == 401 and response.headers["cache-control"] == "no-store"
    assert client.post("/api/profile", json={}).status_code == 401

    code = first.state.sessions.issue_code()
    assert client.post("/api/session", json={"code": code}).status_code == 403
    assert client.post("/api/session", json={"code": code}, headers={"Origin": "https://other.example.test"}).status_code == 403
    assert client.post("/api/session", data={"code": code}, headers={"Origin": ORIGIN}).status_code == 415
    signed_in = login(client, code)
    assert signed_in.status_code == 201 and code not in signed_in.text
    cookie = signed_in.headers["set-cookie"]
    assert cookie.startswith(COOKIE + "=")
    assert all(option in cookie for option in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", f"Max-Age={ABSOLUTE}"))
    assert "Domain" not in cookie and signed_in.headers["cache-control"] == "no-store"
    raw = client.cookies.get(COOKIE)
    csrf = signed_in.json()["csrf"]
    assert csrf != raw and raw not in signed_in.text
    assert login(TestClient(first, base_url=ORIGIN), code).status_code == 401
    with sqlite3.connect(first.state.sessions.path) as db:
        assert db.execute("SELECT id FROM dashboard_sessions").fetchone() == (digest(raw),)
    assert raw.encode() not in first.state.sessions.path.read_bytes()

    assert client.post("/api/profile", json={}, headers={"Origin": ORIGIN}).status_code == 403
    assert client.post("/api/profile", json={}, headers={CSRF_HEADER: csrf}).status_code == 403
    assert client.post("/api/profile", json={}, headers={**cookie_headers(csrf), "Origin": "https://other.example.test"}).status_code == 403
    assert client.post("/api/profile", json={}, headers=[
        ("Origin", ORIGIN), ("Origin", "https://other.example.test"), (CSRF_HEADER, csrf),
    ]).status_code == 403
    assert client.post("/api/profile", json={}, headers=[
        ("Origin", ORIGIN), (CSRF_HEADER, csrf), (CSRF_HEADER, "different"),
    ]).status_code == 403
    assert client.get("/api/session", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 401
    assert client.get("/api/session", headers={"Origin": "https://other.example.test"}).status_code == 403
    created = client.post("/api/profile", json={}, headers=cookie_headers(csrf))
    assert created.status_code == 201
    assert created.headers["x-content-type-options"] == "nosniff"
    assert created.headers["referrer-policy"] == "no-referrer"

    _, restarted = start(tmp_path, at, monkeypatch)
    restarted.cookies.set(COOKIE, raw)
    with restarted:
        assert restarted.get("/api/session").json() == {"csrf": csrf}
        assert restarted.get("/api/profile").status_code == 200
        workflow = restarted.post("/api/workflows", headers=cookie_headers(csrf), json={"objective": "career_intelligence"})
        assert workflow.status_code == 202
        path = "/api/workflows/" + workflow.json()["id"]
        import time
        for _ in range(80):
            if restarted.get(path).json()["status"] == "awaiting_approval":
                break
            time.sleep(.025)
        assert restarted.get(path).json()["status"] == "awaiting_approval"
        assert restarted.post(path + "/resume", headers=cookie_headers(csrf)).status_code == 409
        assert restarted.post(path + "/approval", json={"revision": 1, "decision": "approve"}, headers={"Origin": ORIGIN}).status_code == 403


def test_logout_revoke_all_recovery_and_isolate_csrf(tmp_path, monkeypatch):
    at = [200_000.]
    app, first = start(tmp_path, at, monkeypatch, bearer=LEGACY)
    second = TestClient(app, base_url=ORIGIN)
    csrf_first = login(first, app.state.sessions.issue_code()).json()["csrf"]
    csrf_second = login(second, LEGACY).json()["csrf"]
    raw_second = second.cookies.get(COOKIE)

    assert second.delete("/api/session", headers=cookie_headers(csrf_first)).status_code == 403
    logout = first.delete("/api/session", headers=cookie_headers(csrf_first))
    assert logout.status_code == 204 and "Max-Age=0" in logout.headers["set-cookie"]
    assert first.get("/api/session").status_code == 401 and second.get("/api/session").status_code == 200

    recovered = login(first, app.state.sessions.issue_code())
    assert recovered.status_code == 201
    unused = app.state.sessions.issue_code()
    assert first.delete("/api/session/all", headers=cookie_headers(recovered.json()["csrf"])).status_code == 204
    second.cookies.set(COOKIE, raw_second, domain="dashboard.example.test", path="/")
    assert second.get("/api/session").status_code == 401
    assert login(second, unused).status_code == 401
    assert second.get("/api/templates", headers={"Authorization": f"Bearer {LEGACY}"}).status_code == 200
    assert second.get("/api/session", headers={"Authorization": f"Bearer {LEGACY}"}).status_code == 401


def test_idle_absolute_expiration_and_setup_throttle(tmp_path, monkeypatch):
    at = [200_000.]
    app, client = start(tmp_path, at, monkeypatch)
    expired_setup = app.state.sessions.issue_code()
    at[0] += SETUP_TTL
    assert login(client, expired_setup).status_code == 401
    for _ in range(7):
        assert login(client, "x" * 43).status_code == 401
    assert login(client, "x" * 43).status_code == 429

    response = login(client, app.state.sessions.issue_code())
    assert response.status_code == 201
    at[0] += IDLE - 1
    assert client.get("/api/session").status_code == 200
    at[0] += 1
    assert client.get("/api/templates").status_code == 401

    new_at = at[0]
    csrf = login(client, app.state.sessions.issue_code()).json()["csrf"]
    while at[0] + IDLE / 2 < new_at + ABSOLUTE:
        at[0] += IDLE / 2
        response = client.post("/api/session/missing", headers=cookie_headers(csrf))
        assert response.status_code == 404
        # A protected request with a valid proof renews the idle window.
        assert client.post("/api/profile", json={}, headers=cookie_headers(csrf)).status_code in (201, 409)
    at[0] = new_at + ABSOLUTE
    assert client.get("/api/session").status_code == 401


@pytest.mark.parametrize("value", ["http://example.test", "https://example.test/", "https://x:y@example.test", "https://example.test?a=b"])
def test_cloud_scope_requires_an_exact_https_origin(value):
    with pytest.raises(ValueError):
        dashboard_origins(value)


def test_local_dashboard_is_tokenless_and_keeps_workflow_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_AUTH_MODE", "local")
    app = create_app(profile_store=ProfileStore(tmp_path))
    origin = "http://127.0.0.1:3000"
    proxy = {"X-Forwarded-Host": "127.0.0.1:3000", "X-Forwarded-For": "::ffff:127.0.0.1",
             "Sec-Fetch-Site": "same-origin"}
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 48300), headers=proxy) as client:
        response = client.get("/api/session")
        assert response.status_code == 200 and response.json() == {"mode": "local"}
        assert response.headers["cache-control"] == "no-store" and "set-cookie" not in response.headers
        assert client.get("/api/templates").status_code == 200
        assert client.post("/api/profile", json={}).status_code == 403
        assert client.post("/api/profile", json={}, headers={"Origin": origin}).status_code == 201
        assert client.post("/api/session", json={"code": LEGACY}, headers={"Origin": origin}).status_code == 404
        assert client.delete("/api/session/all", headers={"Origin": origin}).status_code == 404
        assert not app.state.sessions.path.exists()
        run = client.post("/api/workflows", headers={"Origin": origin}, json={"objective": "career_intelligence"})
        assert run.status_code == 202
        path = "/api/workflows/" + run.json()["id"]
        for _ in range(80):
            if client.get(path).json()["status"] == "awaiting_approval":
                break
            time.sleep(.025)
        assert client.get(path).json()["status"] == "awaiting_approval"
        assert client.post(path + "/resume", headers={"Origin": origin}).status_code == 409


def test_local_dashboard_rejects_public_or_forged_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_AUTH_MODE", "local")
    app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=LEGACY)
    proxy = {"X-Forwarded-Host": "127.0.0.1:3000", "Sec-Fetch-Site": "same-origin"}
    for base, peer, extra in [
        ("http://127.0.0.1:8000", "198.51.100.2", {"X-Forwarded-For": "127.0.0.1"}),
        ("http://192.0.2.1:8000", "127.0.0.1", {"Host": "localhost:8000"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"Host": "public.example.test"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"X-Forwarded-For": "127.0.0.1, 198.51.100.2"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"Forwarded": "for=127.0.0.1;host=127.0.0.1:3000"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"X-Forwarded-Proto": "https"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"Sec-Fetch-Site": "cross-site"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"Origin": "null"}),
        ("http://127.0.0.1:8000", "127.0.0.1", {"Origin": "http://localhost:3000"}),
    ]:
        client = TestClient(app, base_url=base, client=(peer, 48300), headers={**proxy, **extra})
        assert client.get("/api/session").status_code == 403
        assert client.get("/api/ai/providers", headers={"Authorization": "Bearer " + LEGACY}).status_code == 403
    bare = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 48300))
    assert bare.get("/api/profile").status_code == 403


@pytest.mark.parametrize("mode, origin", [("local", "https://dashboard.example.test"), ("disabled", "")])
def test_invalid_dashboard_auth_configuration_prevents_startup(tmp_path, monkeypatch, mode, origin):
    monkeypatch.setenv("FRIDAY_AUTH_MODE", mode)
    monkeypatch.setenv("FRIDAY_DASHBOARD_ORIGIN", origin)
    with pytest.raises(ValueError, match="FRIDAY_AUTH_MODE"):
        create_app(profile_store=ProfileStore(tmp_path))
