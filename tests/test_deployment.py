import pytest
from fastapi.testclient import TestClient

from backend.config import ConfigurationError
from backend.main import create_app
from backend.sessions import COOKIE, CSRF_HEADER

ORIGIN = "https://friday.example.ts.net"


def private_config(monkeypatch, data):
    monkeypatch.setenv("FRIDAY_DEPLOYMENT", "private-https")
    monkeypatch.setenv("FRIDAY_AUTH_MODE", "required")
    monkeypatch.setenv("FRIDAY_DASHBOARD_ORIGIN", ORIGIN)
    monkeypatch.setenv("FRIDAY_DATA_DIR", str(data))
    monkeypatch.delenv("FRIDAY_PROFILE_TOKEN", raising=False)


@pytest.mark.parametrize(("name", "value"), [
    ("FRIDAY_DEPLOYMENT", "public"),
    ("FRIDAY_DASHBOARD_ORIGIN", ""),
    ("FRIDAY_DASHBOARD_ORIGIN", "https://outside.example.test"),
    ("FRIDAY_DASHBOARD_ORIGIN", "https://friday.example.ts.net:8443"),
    ("FRIDAY_AUTH_MODE", "local"),
    ("FRIDAY_PROFILE_TOKEN", "synthetic-legacy-bearer"),
    ("FRIDAY_DATA_DIR", "relative-data"),
])
def test_private_deployment_rejects_unsafe_configuration(tmp_path, monkeypatch, name, value):
    private_config(monkeypatch, tmp_path)
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError):
        create_app()


def test_private_https_readiness_and_same_origin_session(tmp_path, monkeypatch):
    private_config(monkeypatch, tmp_path)
    app = create_app()
    client = TestClient(app, base_url=ORIGIN)
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/ready").status_code == 503
    with client:
        readiness = client.get("/api/ready")
        assert readiness.json() == {"status": "ready"}
        assert readiness.headers["cache-control"] == "no-store"
        assert client.get("/api/profile").status_code == 401
        code = app.state.sessions.issue_code()
        payload = {"code": code}
        assert client.post("/api/session", json=payload, headers={"Origin": "http://localhost:3000"}).status_code == 403
        result = client.post("/api/session", json=payload, headers={"Origin": ORIGIN})
        assert result.status_code == 201 and COOKIE in client.cookies
        assert "Secure" in result.headers["set-cookie"] and "SameSite=strict" in result.headers["set-cookie"]
        assert client.post("/api/profile", json={}, headers={"Origin": ORIGIN}).status_code == 403
        assert client.post("/api/profile", json={}, headers={
            "Origin": ORIGIN, CSRF_HEADER: result.json()["csrf"],
        }).status_code == 201
    assert client.get("/api/ready").status_code == 503
