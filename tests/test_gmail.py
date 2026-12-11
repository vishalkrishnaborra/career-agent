import asyncio
import base64
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from backend.applications import ApplicationStart
from backend.gmail import CALLBACK, SCOPE, _OAuthLogFilter
from backend.job_models import ManualJob
from backend.main import create_app
from backend.profile import ProfileStore
from backend.recruitment import analyze_mail

TOKEN = "synthetic-friday-local-authorization-token"
SECRET = "synthetic-oauth-secret"
REFRESH = "synthetic-google-refresh"
RECEIPT = "receipt-12345"


def email(subject, body, *, sender="recruiter@employer.example", verified=True):
    headers = [{"name": "Subject", "value": subject}, {"name": "From", "value": sender}]
    if verified:
        headers.append({"name": "Authentication-Results",
                        "value": "mx.google.com; dmarc=pass header.from=employer.example"})
    return {"labelIds": ["INBOX"], "internalDate": str(int((datetime.now(UTC) + timedelta(seconds=1)).timestamp() * 1000)),
            "payload": {"mimeType": "text/plain", "headers": headers,
                        "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


@pytest.mark.parametrize(("subject", "body", "expected"), [
    ("Application received", "", "acknowledged"),
    ("Application update", "We will not move forward with your application", "rejected"),
    ("Application update", "You were not selected for this position.", "rejected"),
    ("Application update", "We have decided not to move forward with your application.", "rejected"),
    ("Interview invitation", "Your interview is 2027-01-20T10:00:00+05:30", "interview"),
    ("Next steps", "Complete your online assessment by January 21, 2027", "assessment"),
    ("Offer letter", "Review the offer in our portal", "offer"),
    ("Recruiter message", "Can we talk?", "recruiter"),
    ("A message", "<img src=https://external.example>\n> Interview invitation", None),
])
def test_deterministic_classification(subject, body, expected):
    report = analyze_mail(email(subject, body), [])
    assert (report["kind"] if report else None) == expected
    if expected == "interview":
        assert report["dates"] == [{"value": "2027-01-20T10:00:00+05:30", "kind": "interview", "timezone_confirmed": True}]
    if expected == "assessment":
        assert report["dates"] == [{"value": "January 21, 2027", "kind": "deadline", "timezone_confirmed": False}]


def test_exact_match_disallows_ambiguous_forwarded_or_unauthenticated_mail():
    app = {"id": "a", "title": "Developer Intern", "company": "Synthetic Employer", "created": "2000",
           "link": "https://employer.example/careers/123", "receipt": RECEIPT, "submitted": "2000"}
    subject = "Interview invitation for Developer Intern at Synthetic Employer"
    assert analyze_mail(email(subject, RECEIPT), [app])["application_id"] == "a"
    assert analyze_mail(email(subject, RECEIPT), [app, {**app, "id": "b"}])["application_id"] is None
    assert analyze_mail(email("Fwd: " + subject, RECEIPT), [app])["application_id"] is None
    assert analyze_mail(email(subject, RECEIPT, verified=False), [app])["application_id"] is None
    assert analyze_mail(email(subject, RECEIPT), [{**app, "link": "https://jobs.lever.co/employer"}])["application_id"] is None
    assert analyze_mail(email(subject, RECEIPT, sender="recruiter@other.example"), [app])["application_id"] is None
    ambiguous = email(subject, RECEIPT)
    ambiguous["payload"]["headers"].append({"name": "Authentication-Results", "value": "mx.google.com; dmarc=fail"})
    assert analyze_mail(ambiguous, [app])["application_id"] is None


def test_mocked_oauth_incremental_sync_recovery_review_and_redaction(tmp_path):
    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        agent = app.state.communications
        job = agent.apps.workspace.jobs.manual(ManualJob(
            title="Developer Intern", company="Synthetic Employer", posting_url="https://employer.example/jobs/123",
        ))
        application_id = agent.apps.create(ApplicationStart(job_id=job.id))["id"]
        with agent.apps._db(write=True) as db:
            db.execute("INSERT INTO application_executions(application_id,status,receipt,updated) VALUES (?,?,?,?)",
                       (application_id, "submitted", RECEIPT, datetime.now(UTC).isoformat()))

        calls = []
        allow_refresh = False
        interrupt = True
        expired = False
        scope = SCOPE

        def google(request):
            nonlocal interrupt
            path = request.url.path
            calls.append(path)
            if request.url.host == "oauth2.googleapis.com":
                assert request.method == "POST" and path == "/token"
                grant = parse_qs(request.content.decode())
                assert grant["client_secret"] == [SECRET]
                if grant["grant_type"] == ["authorization_code"]:
                    assert len(grant["code_verifier"][0]) >= 43 and grant["redirect_uri"] == [CALLBACK]
                    return httpx.Response(200, json={"token_type": "Bearer", "access_token": "synthetic-access",
                                                    "refresh_token": REFRESH, "scope": scope})
                assert allow_refresh and grant["refresh_token"] == [REFRESH]
                return httpx.Response(200, json={"token_type": "Bearer", "access_token": "synthetic-access"})
            assert request.url.host == "gmail.googleapis.com" and request.method == "GET"
            assert request.headers["Authorization"] == "Bearer synthetic-access"
            assert "friday" not in str(request.url)
            if path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": "synthetic@example.invalid", "historyId": "100"})
            if path.endswith("/history"):
                if expired:
                    return httpx.Response(404)
                assert request.url.params["startHistoryId"] in ("100", "101")
                return httpx.Response(200, json={"historyId": "101", "history": [{"messagesAdded": [
                    {"message": {"id": "first"}}, {"message": {"id": "new"}}, {"message": {"id": "other"}},
                ]}]})
            if path.endswith("/messages"):
                assert "newer_than:90d" in request.url.params["q"]
                return httpx.Response(200, json={"messages": [{"id": "first"}]})
            if path.endswith("/first"):
                return httpx.Response(200, json=email("Application received", "Developer Intern at Synthetic Employer " + RECEIPT))
            if path.endswith("/new"):
                return httpx.Response(200, json=email("Interview invitation", "Developer Intern at Synthetic Employer " + RECEIPT))
            if path.endswith("/other"):
                if interrupt:
                    interrupt = False
                    return httpx.Response(429)
                return httpx.Response(200, json=email("Offer letter", "developer intern at Synthetic Employer", verified=False))
            pytest.fail("Unexpected Google request")

        agent.transport = httpx.MockTransport(google)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            base = "/api/communications"
            assert (await client.get(base + "/gmail")).status_code == 401
            assert (await client.post(base + "/gmail/sync")).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            bad = await client.put(base + "/gmail", json={"client_id": SECRET, "client_secret": SECRET})
            assert bad.status_code == 422 and SECRET not in bad.text
            configured = await client.put(base + "/gmail", json={
                "client_id": "synthetic.apps.googleusercontent.com", "client_secret": SECRET})
            assert configured.json()["configured"] and configured.headers["Cache-Control"] == "no-store"

            async def authorize():
                result = await client.post(base + "/gmail/authorize")
                params = parse_qs(urlsplit(result.json()["url"]).query)
                assert params["scope"] == [SCOPE] and params["code_challenge_method"] == ["S256"]
                assert "client_secret" not in params
                return params["state"][0]

            state = await authorize()
            callback = base + "/gmail/callback"
            assert (await client.get(callback, params={"state": "wrong", "code": "invalid"})).status_code == 409
            assert calls == []
            scope = SCOPE + " https://mail.google.com/"
            assert (await client.get(callback, params={"state": state, "code": "synthetic"})).status_code == 409
            scope = SCOPE
            state = await authorize()
            complete = await client.get(callback, params={"state": state, "code": "synthetic"})
            assert complete.status_code == 200 and complete.headers["Referrer-Policy"] == "no-referrer"
            assert (await client.get(callback, params={"state": state, "code": "synthetic"})).status_code == 409
            allow_refresh = True
            sync = base + "/gmail/sync"
            detail = "/api/applications/" + application_id
            assert (await client.post(sync)).json()["recruitment"] == 1
            assert (await client.get(detail)).json()["recruitment"]["kind"] == "acknowledged"
            assert (await client.post(sync)).status_code == 503
            assert (await client.get(detail)).json()["recruitment"]["kind"] == "interview"
            assert agent.connection().history_id == "100"
            assert (await client.post(sync)).json()["recruitment"] == 1
            assert agent.connection().history_id == "101"
            assert calls.count("/gmail/v1/users/me/messages/first") == 1
            assert calls.count("/gmail/v1/users/me/messages/new") == 1
            expired = True
            assert (await client.post(sync)).json()["recruitment"] == 0
            assert agent.connection().history_id == "100"
            queue = await client.get(base + "/review")
            assert queue.headers["Cache-Control"] == "no-store"
            first = queue.json()["items"][0]
            assert first["decision"] == "pending" and first["candidates"] == [application_id]
            assert (await client.put(base + "/review/" + first["id"], json={"application_id": application_id})).is_success
            assert (await client.get(detail)).json()["recruitment"]["kind"] == "offer"
            assert (await client.put(base + "/review/" + first["id"], json={"application_id": None})).status_code == 409
            status = (await client.get(base + "/gmail")).text
            assert all(value not in status for value in [SECRET, REFRESH, RECEIPT, "Offer letter", "synthetic@example.invalid"])
            db_bytes = agent.apps.path.read_bytes()
            assert all(value.encode() not in db_bytes for value in [SECRET, REFRESH, "Offer letter", "synthetic@example.invalid"])

            assert (await client.put("/api/workflows/control", json={"mode": "autonomous"})).status_code == 204
            run = (await client.post("/api/workflows", json={"objective": "communication"})).json()
            async with asyncio.timeout(10):
                while run["status"] == "running":
                    await asyncio.sleep(.025)
                    run = (await client.get("/api/workflows/" + run["id"])).json()
            assert run["status"] == "completed"
            assert run["specialist_reports"][0]["tools"][1]["result"] == {"kind": "recruitment_summary", "pending": 0, "matched": 3}
            assert (await client.delete(base + "/gmail")).json()["connected"] is False
            assert (await client.post(sync)).status_code == 409
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_callback_log_redacts_query():
    message = logging.LogRecord("uvicorn.access", logging.INFO, "", 0,
                                "GET /api/communications/gmail/callback?code=synthetic", (), None)
    assert not _OAuthLogFilter().filter(message)
