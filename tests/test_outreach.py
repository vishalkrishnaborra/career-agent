import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs, urlsplit

import httpx

from backend.applications import ApplicationStart
from backend.gmail import CALLBACK, SEND_CALLBACK, SEND_SCOPE, SCOPE
from backend.job_models import ManualJob
from backend.knowledge import KnowledgeEntryInput
from backend.main import create_app
from backend.profile import ProfileCreate, ProfileStore
from test_gmail import TOKEN

BASE = "/api/communications"
MAILBOX = "synthetic@example.invalid"
RECIPIENT = "recruiter@synthetic-employer.example"
FACT = "Built Python integrations using typed schemas."
UNCONFIRMED = "Managed a global engineering division."


def seed(tmp_path):
    app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
    outreach = app.state.outreach
    outreach.apps.profiles.create_profile(ProfileCreate())
    outreach.apps.knowledge.add(KnowledgeEntryInput(category="project",
        data={"name": "Synthetic verified project", "summary": FACT}, confirmed=True))
    outreach.apps.knowledge.add(KnowledgeEntryInput(category="project",
        data={"name": "Unconfirmed claim", "summary": UNCONFIRMED}, confirmed=False))
    return app


def application(app, label="One", *, submitted=False):
    outreach = app.state.outreach
    job = outreach.apps.workspace.jobs.manual(ManualJob(
        company="Synthetic Employer " + label, title="Python Developer " + label,
    ))
    identifier = outreach.apps.create(ApplicationStart(job_id=job.id))["id"]
    if submitted:
        with outreach.apps._db(write=True) as db:
            db.execute("INSERT INTO application_executions(application_id,status,receipt,updated) VALUES (?,?,?,?)",
                       (identifier, "submitted", "receipt-12345", (datetime.now(UTC) - timedelta(days=10)).isoformat()))
    return identifier


async def create(client, application_id, *, channel="gmail", kind="outreach", recipient=RECIPIENT):
    response = await client.post(BASE + "/outreach", json={
        "application_id": application_id, "channel": channel, "kind": kind, "recipient": recipient,
    })
    return response


async def activate(client, purpose, client_id):
    path = BASE + "/gmail" + purpose
    settings = {"client_id": client_id + ".apps.googleusercontent.com", "client_secret": "mock-oauth-only"}
    assert (await client.put(path, json=settings)).status_code == 200
    auth = await client.post(path + "/authorize")
    params = parse_qs(urlsplit(auth.json()["url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["include_granted_scopes"] == ["false"]
    assert params["redirect_uri"] == [SEND_CALLBACK if purpose else CALLBACK]
    return params["state"][0], params["scope"][0], path + "/callback"


def test_linkedin_is_assisted_and_tracks_versions_and_reminders(tmp_path):
    async def run():
        app = seed(tmp_path)
        identifier = application(app, submitted=True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get(BASE + "/outreach")).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            overview = (await client.get(BASE + "/outreach")).json()
            assert overview["due"] == 1 and overview["reminders"][0]["id"] == identifier
            settings = BASE + "/outreach/application/" + identifier
            response = await client.put(settings, json={"interval_days": 5, "closed": False, "snooze_days": 2})
            assert response.is_success and not response.json()["conversation"]["reminder_due"]
            assert (await create(client, identifier, channel="linkedin", kind="follow_up")).status_code == 409
            await client.put(settings, json={"interval_days": 5, "closed": False, "snooze_days": 0})
            draft = (await create(client, identifier, channel="linkedin", kind="follow_up", recipient="Confirmed Contact")).json()
            assert FACT in draft["body"] and UNCONFIRMED not in draft["body"]
            assert "following up on my application" in draft["body"]
            path = BASE + "/outreach/" + draft["id"]
            approve = {"expected_version": 1, "confirmed": True}
            assert (await client.post(path + "/send", json={"expected_version": 1})).status_code == 409
            assert (await client.post(path + "/approve", json=approve)).json()["status"] == "approved"
            edited = await client.put(path, json={"expected_version": 1, "subject": "Revised subject", "body": "Revised body"})
            assert edited.json()["version"] == 2 and edited.json()["status"] == "draft" and len(edited.json()["versions"]) == 2
            assert (await client.post(path + "/manual-sent", json=approve)).status_code == 409
            approve["expected_version"] = 2
            await client.post(path + "/approve", json=approve)
            assert (await client.post(path + "/manual-sent", json=approve)).json()["status"] == "manual_sent"
            assert (await client.post(path + "/manual-sent", json=approve)).status_code == 409
            assert (await create(client, identifier, channel="linkedin")).status_code == 409
            assert (await client.get(BASE + "/outreach")).json()["due"] == 0
            await client.put(settings, json={"interval_days": 5, "closed": True})
            assert (await client.get(settings)).json()["conversation"]["reason"] == "Conversation closed"
            assert b"Revised body" not in app.state.outreach.apps.path.read_bytes()
    asyncio.run(run())


def test_gmail_separate_grants_exact_approval_no_retry_and_recovery(tmp_path):
    async def run():
        app = seed(tmp_path)
        outreach = app.state.outreach
        successful, uncertain, failed, gated = [application(app, str(i), submitted=i == 3) for i in range(4)]
        google_email = "different@example.invalid"
        delivery = "success"
        sent = []
        reconciled = False
        reply = None

        def google(request):
            nonlocal reply
            path = request.url.path
            if request.url.host == "oauth2.googleapis.com":
                fields = parse_qs(request.content.decode())
                is_send = fields["client_id"][0].startswith("send.")
                scope = SEND_SCOPE if is_send else SCOPE
                auth_type = "synthetic-send" if is_send else "synthetic-read"
                return httpx.Response(200, json={"token_type": "Bearer", "access_token": auth_type + "-access",
                                                  "refresh_token": auth_type + "-refresh", "scope": scope})
            if request.url.host == "openidconnect.googleapis.com":
                assert request.headers["Authorization"] == "Bearer synthetic-send-access"
                return httpx.Response(200, json={"email": google_email, "email_verified": True})
            assert request.url.host == "gmail.googleapis.com"
            if path.endswith("/messages/send"):
                assert request.headers["Authorization"] == "Bearer synthetic-send-access"
                message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(json.loads(request.content)["raw"]))
                sent.append(message)
                if delivery == "uncertain":
                    raise httpx.ReadTimeout("synthetic timeout")
                if delivery == "failed":
                    return httpx.Response(403)
                return httpx.Response(200, json={"id": "mock-gmail-receipt"})
            assert request.headers["Authorization"] == "Bearer synthetic-read-access" and request.method == "GET"
            if path.endswith("/profile"):
                return httpx.Response(200, json={"emailAddress": MAILBOX, "historyId": "100"})
            if path.endswith("/history"):
                return httpx.Response(200, json={"historyId": "101", "history": [
                    {"messagesAdded": [{"message": {"id": "reply"}}]}] if reply else []})
            if path.endswith("/messages/reply"):
                return httpx.Response(200, json={"labelIds": ["INBOX"], "internalDate": "1700000000000",
                   "payload": {"headers": [{"name": "Subject", "value": "Re: Quick note"},
                                           {"name": "In-Reply-To", "value": reply}]}})
            if path.endswith("/messages/mock-reconciled"):
                return httpx.Response(200, json={"labelIds": ["SENT"], "payload": {"headers": [
                    {"name": "Message-ID", "value": str(sent[-2]["Message-ID"])}]}})
            if path.endswith("/messages") and request.url.params.get("labelIds") == "SENT":
                assert request.url.params["q"] == "rfc822msgid:" + str(sent[-2]["Message-ID"]).strip("<>")
                return httpx.Response(200, json={"messages": [{"id": "mock-reconciled"}] if reconciled else []})
            assert path.endswith("/messages")
            return httpx.Response(200, json={"messages": []})

        outreach.sender.transport = outreach.gmail.transport = httpx.MockTransport(google)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            state, scope, cb = await activate(client, "", "read")
            assert scope == SCOPE
            assert (await client.get(cb, params={"state": state, "code": "mock-read"})).status_code == 200
            bad = await client.put(BASE + "/gmail/send", json={"client_id": "read.apps.googleusercontent.com",
                                                               "client_secret": "mock-oauth-only"})
            assert bad.status_code == 409
            draft = (await create(client, successful)).json()
            path = BASE + "/outreach/" + draft["id"]
            approved = {"expected_version": 1, "confirmed": True, "sender": MAILBOX}
            assert (await client.put(path, json={"expected_version": 1, "body": "Safe",
                                                  "subject": "Title\r\nBcc: other@example.invalid"})).status_code == 422
            assert (await client.post(path + "/approve", json={**approved, "confirmed": False})).status_code == 422
            assert (await client.post(path + "/approve", json=approved)).status_code == 409
            state, scope, cb = await activate(client, "/send", "send")
            assert scope == SEND_SCOPE and SCOPE not in scope.split()
            assert (await client.get(cb, params={"state": state, "code": "mock-send"})).status_code == 409
            google_email = MAILBOX
            state, _, cb = await activate(client, "/send", "send")
            assert (await client.get(cb, params={"state": state, "code": "mock-send"})).status_code == 200
            assert (await client.post(path + "/approve", json=approved)).json()["status"] == "approved"
            assert not sent
            version = {"expected_version": 1}
            assert (await client.post("/api/workflows/emergency", json={"engaged": True})).status_code == 204
            assert (await client.post(path + "/send", json=version)).status_code == 409
            assert not sent
            assert (await client.post("/api/workflows/emergency", json={"engaged": False})).status_code == 204
            results = await asyncio.gather(*(client.post(path + "/send", json=version) for _ in range(2)))
            assert sorted(r.status_code for r in results) == [200, 409]
            assert len(sent) == 1 and sent[0]["To"] == RECIPIENT and sent[0]["From"] == MAILBOX
            assert sent[0].get_body().get_content().replace("\r\n", "\n").strip() == draft["body"]
            assert not sent[0]["Bcc"] and not sent[0]["Cc"]
            assert (await client.get(path)).json()["status"] == "sent"
            reply = str(sent[0]["Message-ID"])
            for _ in range(2):
                assert (await client.post(BASE + "/gmail/sync")).is_success
            status = (await client.get(BASE + "/outreach/application/" + successful)).json()["conversation"]
            assert status["reason"] == "Reply received"

            for identifier, expected in [(uncertain, "uncertain"), (failed, "failed")]:
                delivery = expected
                draft = (await create(client, identifier)).json()
                endpoint = BASE + "/outreach/" + draft["id"]
                assert (await client.post(endpoint + "/approve", json=approved)).is_success
                assert (await client.post(endpoint + "/send", json=version)).json()["status"] == expected
                assert (await client.post(endpoint + "/send", json=version)).status_code == 409
                if expected == "uncertain":
                    uncertain_path = endpoint
                    with outreach.apps._db(write=True) as db:
                        db.execute("UPDATE outreach_messages SET status='dispatching' WHERE id=?", (draft["id"],))
                    outreach.recover()
                    assert (await create(client, identifier)).status_code == 409
            assert len(sent) == 3
            assert (await client.post(uncertain_path + "/reconcile", json=version)).json()["status"] == "uncertain"
            reconciled = True
            assert (await client.post(uncertain_path + "/reconcile", json=version)).json()["status"] == "sent"
            assert len(sent) == 3

            draft = (await create(client, gated, kind="follow_up")).json()
            endpoint = BASE + "/outreach/" + draft["id"]
            assert (await client.post(endpoint + "/approve", json=approved)).is_success
            outreach.gmail._record("synthetic-rejection", {
                "kind": "rejected", "subject": "Outcome", "received": datetime.now(UTC).isoformat(),
                "candidates": [gated], "application_id": None, "dates": [], "action": None, "decision": "pending",
            })
            assert (await client.post(endpoint + "/send", json=version)).status_code == 409
            assert len(sent) == 3
            assert (await client.get(BASE + "/gmail/send")).headers["Cache-Control"] == "no-store"
            stored = outreach.apps.path.read_bytes()
            assert all(value.encode() not in stored for value in (RECIPIENT, MAILBOX, "synthetic-send-refresh", FACT))
            assert (await client.delete(BASE + "/gmail/send")).json()["connected"] is False
            assert (await client.get(BASE + "/gmail")).json()["connected"] is True

    asyncio.run(run())
