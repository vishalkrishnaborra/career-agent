import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest

from backend.recruitment import analyze_mail
from backend.browser_inspection import BrowserTarget
from backend.resume_templates import TemplateError
from test_gmail import email
from test_live_applications import HOST, portal
import test_live_applications as portal_fixture
from test_resume_tailoring import TOKEN, create, make_app, review, seed, send


def test_external_import_reconciles_portal_and_gmail_and_keeps_private_links_local(tmp_path, monkeypatch, portal):
    posts, _ = portal
    moment = datetime.now(UTC)
    label = "Under review"
    job_url = f"https://{HOST}/jobs/941"
    status_url = f"https://{HOST}/applications/status"
    secret_url = f"https://{HOST}/application-status?access=SyntheticPrivateLink"
    reference = "synthetic-reference-941"

    def page(path):
        if path == "/jobs/941":
            data = {"@type": "JobPosting", "title": "Synthetic Analyst",
                    "hiringOrganization": {"name": "Synthetic Employer"},
                    "validThrough": (moment + timedelta(days=1)).isoformat()}
            return ('<script type="application/ld+json">' + json.dumps(data) + "</script>").encode()
        if path == "/applications/status":
            if label == "CAPTCHA":
                return b'<main><div id="challenge-form">Human verification</div></main>'
            return f"<p><strong>Application status:</strong> {label}</p>".encode()
        raise AssertionError("A private or unapproved URL was fetched")

    monkeypatch.setattr(portal_fixture, "get_form", page)

    async def exercise():
        app, _, _ = make_app(tmp_path)
        scheduler = app.state.scheduler
        scheduler.now = lambda: (moment + timedelta(minutes=1)).timestamp()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            command = {"job_url": job_url, "status_url": status_url, "reference": reference,
                       "submitted_at": (moment - timedelta(days=2)).isoformat(), "confirmed": True,
                       "fetch_details": True, "monitor": True}
            assert (await client.post("/api/applications/external", json=command)).status_code == 401
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            await send(client, "/api/applications/external", {**command, "status_url": secret_url}, expected=422)
            imported = await send(client, "/api/applications/external", command, expected=201)
            identifier = imported["id"]
            assert imported == await send(client, "/api/applications/external", command, expected=201)
            path = f"/api/applications/{identifier}"
            detail = await send(client, path, method="GET")
            assert detail["title"] == "Synthetic Analyst"
            live = app.state.live_applications
            with live.applications._db() as db, pytest.raises(TemplateError, match="already has a submission"):
                live._reservation_keys(db, UUID(identifier), BrowserTarget(
                    expected_version=detail["version"], expected_link=job_url,
                ))
            manual = await send(client, "/api/applications/external", {
                "title": "Private Portal Role", "status_url": secret_url, "confirmed": True,
                "submitted_at": command["submitted_at"],
            }, expected=201)
            assert manual["intervention"] == "manual_only"
            assert manual["id"] == (await send(client, "/api/applications/external", {
                "title": "Private Portal Role", "status_url": secret_url, "confirmed": True,
                "submitted_at": command["submitted_at"],
            }, expected=201))["id"]
            await send(client, f"/api/applications/{manual['id']}/external/monitor", {"enabled": True}, method="PUT", expected=422)
            assert "SyntheticPrivateLink" not in json.dumps(manual)
            inbox = await send(client, "/api/briefings/refresh")
            assert any(item["kind"] == "application_status" for item in inbox["items"])
            assert any(item["kind"] == "deadline" for item in inbox["items"])
            tracked = await send(client, path + "/external", method="GET")
            assert tracked["status"] == "acknowledged" and tracked["checked"]
            before = [item["id"] for item in inbox["items"] if item["kind"] == "application_status"]
            refreshed = await send(client, "/api/briefings/refresh")
            assert before == [item["id"] for item in refreshed["items"] if item["kind"] == "application_status"]

            agent = app.state.communications
            received = moment - timedelta(days=1)
            message = email("Interview invitation for Synthetic Analyst", reference, sender=f"recruiter@{HOST}")
            message["internalDate"] = str(int(received.timestamp() * 1000))
            message["payload"]["headers"][-1]["value"] = f"mx.google.com; dmarc=pass header.from={HOST}"
            report = analyze_mail(message, agent._applications())
            assert report["application_id"] == identifier and report["decision"] == "automatic"
            agent._record("synthetic-email", report)
            agent._record("synthetic-email", report)
            assert (await send(client, path + "/external", method="GET"))["status"] == "interview"
            analytics = await send(client, "/api/analytics", {
                "start": (moment.date() - timedelta(days=3)).isoformat(), "end": moment.date().isoformat(),
            })
            assert analytics["metrics"]["submitted"] == 2 and analytics["metrics"]["interviewed"] == 1

            nonlocal label
            label = "Status may have changed"
            scheduler.now = lambda: (moment + timedelta(days=1, minutes=2)).timestamp()
            await send(client, "/api/briefings/refresh")
            tracked = await send(client, path + "/external", method="GET")
            assert tracked["status"] == "interview" and tracked["intervention"] == "ambiguous_status"
            label = "CAPTCHA"
            scheduler.now = lambda: (moment + timedelta(days=2, minutes=3)).timestamp()
            await send(client, "/api/briefings/refresh")
            tracked = await send(client, path + "/external", method="GET")
            assert tracked["status"] == "interview" and tracked["intervention"] == "captcha" and not tracked["monitor"]
            assert "SyntheticPrivateLink" not in json.dumps(await send(client, "/api/applications", method="GET"))
            apps = app.state.workflows.applications
            assert b"SyntheticPrivateLink" not in apps.path.read_bytes() and reference.encode() not in apps.path.read_bytes()
            assert not posts
        await app.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the local LaTeX compiler")
def test_manual_submission_keeps_exact_render_and_natural_language_replays(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path, page_limit=1)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            job, career, _ = await seed(client, template)
            draft = await create(client, job, career)
            await review(client, draft)
            base = f"/api/tailoring/drafts/{draft['id']}"
            render = (await send(client, base + "/render", {"expected_version": 1}))["render"]
            assert render["pages"] == 1
            await send(client, base + "/render/approve", {"expected_version": 1, "render_id": render["id"]})
            thread = (await send(client, "/api/conversations"))["id"]
            path = f"/api/conversations/{thread}/messages"
            await send(client, path, {"request_id": str(uuid4()), "text": "I applied to this job"}, expected=202)
            await send(client, path, {"request_id": str(uuid4()), "text": "I applied to https://employer.example/status?token=hidden on 2026-01-10"}, expected=422)
            submitted = (datetime.now(UTC).date() - timedelta(days=2)).isoformat()
            scope = {"draft_id": draft["id"], "version": 1, "render_id": render["id"]}
            imported = await send(client, "/api/applications/external", {
                "job_id": job["id"], "career_id": career["id"], "confirmed": True, "resume": scope,
                "submitted_at": submitted + "T00:00:00Z",
            }, expected=201)
            assert imported["resume"] == scope
            command = {"request_id": str(uuid4()), "text": f"I applied to this job on {submitted}", "job_id": job["id"]}
            result = await send(client, path, command, expected=202)
            assert result["selected_application"] == imported["id"]
            assert (await send(client, path, command, expected=202))["selected_application"] == imported["id"]
            assert len((await send(client, "/api/applications", method="GET"))["applications"]) == 1
            association = await send(client, "/api/analytics", {
                "start": submitted, "end": datetime.now(UTC).date().isoformat(), "group": "resume",
            })
            assert association["metrics"]["submitted"] == 1
            assert str(draft["id"]) in association["groups"][0]["label"]
        await app.state.workflows.close()

    asyncio.run(exercise())
