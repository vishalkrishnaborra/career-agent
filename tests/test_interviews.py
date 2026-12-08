import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from backend.gmail import CALENDAR_CALLBACK, CALENDAR_SCOPE
from backend.interviews import utc
from backend.job_models import ManualJob
from backend.applications import ApplicationStart
from backend.recruitment import analyze_mail
from backend.resume_templates import TemplateError
from test_gmail import TOKEN, email
from test_outreach import FACT, UNCONFIRMED, seed


def test_timezone_and_extraction():
    assert utc("2027-01-21T10:00", "Asia/Kolkata").isoformat() == "2027-01-21T04:30:00+00:00"
    for wall_time in ("2027-03-14T02:30", "2027-11-07T01:30"):
        with pytest.raises(TemplateError, match="skipped or repeated"):
            utc(wall_time, "America/New_York")
    assert utc("2027-11-07T01:30-05:00", "America/New_York").hour == 6
    report = analyze_mail(email("Interview invitation",
        "Interview 2027-01-21T10:00+05:30\nMeeting link https://meet.google.com/abc-defg-hij\nApplication deadline January 20, 2027"), [])
    assert report["meeting_link"] == "https://meet.google.com/abc-defg-hij"
    assert [(d["kind"], d["timezone_confirmed"]) for d in report["dates"]] == [("interview", True), ("deadline", False)]


def test_calendar_exact_review_conflicts_and_recovery(tmp_path):
    async def run():
        app = seed(tmp_path)
        service = app.state.interviews
        job = service.apps.workspace.jobs.manual(ManualJob(title="Python Engineer", company="Synthetic Employer",
                                                           description="Build Python integrations."))
        application = service.apps.create(ApplicationStart(job_id=job.id))["id"]
        report = analyze_mail(email("Interview invitation", "Interview 2027-01-21T10:00+05:30"), [])
        app.state.communications._record("email-example", {**report, "application_id": application, "decision": "confirmed"})
        remote = None
        conflict = False
        lost_ack = False
        writes = []

        def google(request):
            nonlocal remote
            path = request.url.path
            if request.url.host == "oauth2.googleapis.com":
                params = parse_qs(request.content.decode())
                assert params["client_secret"] == ["mock-calendar-secret"]
                return httpx.Response(200, json={"token_type": "Bearer", "access_token": "mock-calendar-access",
                                                 "refresh_token": "mock-calendar-refresh", "scope": CALENDAR_SCOPE})
            if request.url.host == "openidconnect.googleapis.com":
                return httpx.Response(200, json={"email": "calendar@example.invalid", "email_verified": True, "sub": "mock-id"})
            assert request.url.host == "www.googleapis.com" and "/calendars/primary/events" in path
            if request.method == "GET":
                if path.endswith("/events"):
                    assert request.url.params["singleEvents"] == "true"
                    entries = ([{"id": "busy"}] if conflict else []) + ([{"id": remote["id"]}] if remote else [])
                    return httpx.Response(200, json={"items": entries})
                return httpx.Response(200, json=remote) if remote else httpx.Response(404)
            assert request.url.params["sendUpdates"] == "none"
            writes.append(request.method)
            if request.method == "DELETE":
                assert request.headers["If-Match"] == remote["etag"]
                remote = None
                return httpx.Response(204)
            data = json.loads(request.content)
            assert "attendees" not in data and data["visibility"] == "private"
            assert data["reminders"]["overrides"] == [{"method": "popup", "minutes": 15}]
            if request.method == "PATCH":
                assert request.headers["If-Match"] == remote["etag"]
                data["id"] = remote["id"]
            remote = {**data, "etag": f'"tag-{len(writes)}"'}
            if lost_ack:
                raise httpx.ReadTimeout("synthetic timeout")
            return httpx.Response(200, json=remote)

        service.oauth.transport = httpx.MockTransport(google)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            prefix = "/api/communications"
            calendar, events = prefix + "/calendar", prefix + "/interviews"
            assert (await client.get(events)).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            assert (await client.get(events)).json()["sources"][0]["application_id"] == application
            assert (await client.put(calendar, json={"client_id": "mock-calendar.apps.googleusercontent.com",
                                                       "client_secret": "mock-calendar-secret"})).is_success
            auth = (await client.post(calendar + "/authorize")).json()
            params = parse_qs(urlsplit(auth["url"]).query)
            assert params["scope"] == [CALENDAR_SCOPE] and params["redirect_uri"] == [CALENDAR_CALLBACK]
            assert params["code_challenge_method"] == ["S256"]
            callback = calendar + "/callback"
            assert (await client.get(callback, params={"state": "invalid", "code": "mock"})).status_code == 409
            assert (await client.get(callback, params={"state": params["state"][0], "code": "mock"})).is_success
            draft = {"application_id": application, "source": "email-example", "kind": "interview", "title": "Synthetic interview",
                     "start": "2090-01-21T10:00", "end": "2090-01-21T11:00", "timezone": "Asia/Kolkata", "reminders": [15]}
            created = await client.post(events, json=draft)
            assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
            record = created.json()
            assert record["event"]["start"] == "2090-01-21T04:30:00Z"
            assert (await client.post(events, json=draft)).status_code == 409
            path = events + "/" + record["id"]

            async def preview(action="save"):
                command = {"action": action, "expected_version": record["version"]}
                result = await client.post(path + "/preview", json=command)
                assert result.is_success, result.text
                return {**command, "approval": result.json()["approval"], "confirmed": True}, result.json()["conflicts"]

            command, count = await preview()
            assert not count and not writes
            conflict = True
            assert (await client.post(path + "/apply", json=command)).status_code == 409
            assert (await preview())[1] == 1 and not writes
            conflict = False
            assert (await client.post(path + "/apply", json={**command, "confirmed": False})).status_code == 422
            lost_ack = True
            record = (await client.post(path + "/apply", json=command)).json()
            assert record["status"] == "uncertain" and writes == ["POST"]
            assert (await client.post(path + "/apply", json=command)).status_code == 409
            with service.apps._db(write=True) as db:
                db.execute("UPDATE interviews SET status='dispatching'")
            service.recover()
            record = (await client.post(path + "/reconcile", json={"expected_version": record["version"]})).json()
            assert record["status"] == "scheduled" and writes == ["POST"]
            old = record["published"]
            lost_ack = False
            edit = {k: v for k, v in draft.items() if k not in {"application_id", "source"}}
            record = (await client.put(path, json={**edit, "start": "2090-01-22T10:00", "end": "2090-01-22T11:00",
                                                   "expected_version": record["version"]})).json()
            assert record["published"] == old
            assert (await client.post(path + "/apply", json=command)).status_code == 409
            command, count = await preview()
            assert count == 0
            original_tag = remote["etag"]
            remote["etag"] = '"external-change"'
            assert (await client.post(path + "/apply", json=command)).status_code == 409
            assert writes == ["POST"]
            remote["etag"] = original_tag
            record = (await client.post(path + "/apply", json=command)).json()
            assert record["status"] == "scheduled" and record["published"] != old
            command, _ = await preview("cancel")
            record = (await client.post(path + "/apply", json=command)).json()
            assert record["status"] == "cancelled" and writes == ["POST", "PATCH", "DELETE"]
            brief = (await client.get(events + "/brief/" + application)).json()
            assert FACT in str(brief) and UNCONFIRMED not in str(brief)
            stored = service.apps.path.read_bytes()
            assert all(value not in stored for value in [b"Synthetic interview", b"mock-calendar-refresh", b"calendar@example.invalid"])
    asyncio.run(run())
