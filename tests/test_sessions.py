import sqlite3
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
    assert client.get("/api/session", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 401
    assert client.get("/api/session", headers={"Origin": "https://other.example.test"}).status_code == 403
    assert client.post("/api/profile", json={}, headers=cookie_headers(csrf)).status_code == 201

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
