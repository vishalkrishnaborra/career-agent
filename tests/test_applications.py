import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from backend import applications
from test_resume_preparation import approve_run, plan, wait
from test_resume_tailoring import TOKEN, make_app, review, seed, send


def questions(record):
    return {item["text"]: item for item in record["questions"]}


@pytest.mark.parametrize("merged", [False, True])
def test_application_identity_and_confirmed_standard_fields(tmp_path, merged):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/applications")).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            job, career, _ = await seed(client, template_id)
            start = {"job_id": job["id"], "career_id": career["id"], "country": "India"}
            records = await asyncio.gather(*(send(client, "/api/applications", start) for _ in range(4)))
            assert len({record["id"] for record in records}) == 1
            record = records[0]
            path = "/api/applications/" + record["id"]
            assert questions(record)["Full name"]["value"] is None
            assert questions(record)["Education history"]["source"] == "knowledge"
            assert questions(record)["Professional experience"]["source"] == "knowledge"
            await send(client, "/api/profile/sensitive", {
                "personal": {"full_name": "Synthetic Private Name", "email_addresses": ["private@example.test", "other@example.test"],
                             "work_authorization": [{"country": "India", "authorized": True, "sponsorship_required": False}]},
                "confirmed_fields": ["personal.full_name", "personal.email_addresses", "personal.work_authorization"],
            }, method="PUT")
            resolved = questions(await send(client, path, method="GET"))
            assert resolved["Full name"]["value"] == "Synthetic Private Name"
            assert resolved["Contact email"]["status"] == "ambiguous"
            assert resolved["Current work authorization for the application country"]["value"] is True
            assert resolved["Sponsorship requirement for the application country"]["value"] is False
            await send(client, "/api/profile/sensitive", {
                "personal": {"work_authorization": [
                    {"country": "India", "authorized": True}, {"country": "India", "authorized": False},
                ]}, "confirmed_fields": ["personal.work_authorization"],
            }, method="PUT")
            resolved = questions(await send(client, path, method="GET"))
            assert resolved["Current work authorization for the application country"]["status"] == "conflicting"
            await send(client, "/api/profile/sensitive", {
                "personal": {"full_name": "Unconfirmed Replacement",
                             "work_authorization": [{"country":"India", "authorized":True, "expires_on":"2000-01-01"}]},
                "confirmed_fields": ["personal.work_authorization"],
            }, method="PUT")
            resolved = questions(await send(client, path, method="GET"))
            assert resolved["Full name"]["value"] is None
            assert resolved["Current work authorization for the application country"]["status"] == "outdated"
            if merged:
                store = app.state.workflows.applications.workspace.jobs
                other = await send(client, "/api/jobs/manual", {"title": "Synthetic Consolidated Target", "company": "Synthetic Employer"})
                # Simulate the alias left by a listing merge. The application's identifier stays unchanged.
                with store._connection(write=True) as db:
                    db.execute("INSERT INTO job_aliases VALUES (?, ?)", (job["id"], other["id"]))
                reopened = await send(client, "/api/applications", {"job_id": other["id"], "career_id": career["id"]})
                assert reopened["id"] == record["id"] and reopened["job_id"] == other["id"]
            assert b"Synthetic Private Name" not in app.state.workflows.applications.path.read_bytes()

    asyncio.run(exercise())


def test_answer_bank_context_conflicts_history_and_manual_queue(tmp_path, monkeypatch):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            job, career, evidence = await seed(client, template_id)
            record = await send(client, "/api/applications", {"job_id": job["id"], "career_id": career["id"], "country": "India"})
            path = "/api/applications/" + record["id"]
            prompt = "Describe your Python experience"
            record = await send(client, path + "/questions", {"expected_version": 1, "text": prompt})
            assert questions(record)[prompt]["status"] == "review"
            assert any(ref["entry_id"] == evidence["skill"][0] for ref in questions(record)[prompt]["suggestions"])
            legal = "Do you consent to a background check?"
            record = await send(client, path + "/questions", {"expected_version": 2, "text": legal})
            assert questions(record)[legal]["status"] == "manual" and questions(record)[legal]["value"] is None
            await send(client, "/api/applications/answers", {"question": legal, "answer": "Yes"}, expected=422)

            async def bank(text, scope, *, expires=None, refs=()):
                saved = await send(client, "/api/applications/answers", {
                    "question": prompt, "answer": text, "scope": scope, "valid_until": expires, "evidence_ids": list(refs),
                })
                assert saved["status"] == "unconfirmed"
                return await send(client, f"/api/applications/answers/{saved['id']}/confirmation", {"expected_version": 1})

            await bank("Synthetic generic answer", {})
            scoped = await bank("Synthetic scoped answer", {"country": "India", "career_id": career["id"]},
                                refs=evidence["skill"][:1])
            competitor = await bank("Synthetic employer answer", {"employer": "Synthetic Employer"})
            assert questions(await send(client, path, method="GET"))[prompt]["status"] == "conflicting"
            await send(client, f"/api/applications/answers/{competitor['id']}/confirmation?confirmed=false", {"expected_version": 2})
            found = questions(await send(client, path, method="GET"))[prompt]
            assert found["value"] == "Synthetic scoped answer" and found["evidence"] == evidence["skill"][:1]
            scoped_path = f"/api/applications/answers/{scoped['id']}"
            changed = await send(client, scoped_path, {"expected_version": 2, "question": prompt, "answer": "Synthetic changed answer",
                                                       "scope": scoped["scope"], "evidence_ids": evidence["skill"][:1]}, method="PUT")
            assert changed["status"] == "unconfirmed"
            assert questions(await send(client, path, method="GET"))[prompt]["status"] == "unconfirmed"
            assert [item["version"] for item in await send(client, scoped_path, method="GET")] == [3, 2, 1]
            await send(client, scoped_path + "/confirmation", {"expected_version": 3})
            await send(client, "/api/knowledge/" + evidence["skill"][0] + "?confirm=true", method="DELETE")
            assert questions(await send(client, path, method="GET"))[prompt]["status"] == "outdated"
            clock = datetime.now(UTC)
            expiring = await bank("Synthetic time-limited answer", {"country": "India", "career_id": career["id"],
                                  "role": "Analyst"}, expires=clock.date().isoformat())
            assert expiring["status"] == "confirmed"
            monkeypatch.setattr(applications, "_now", lambda: clock + timedelta(days=1))
            assert questions(await send(client, path, method="GET"))[prompt]["status"] == "outdated"
            queue = await send(client, "/api/applications/review", method="GET")
            assert any(item["status"] == "manual" for item in queue["items"][0]["questions"])
            assert all("value" not in item and "suggestions" not in item for item in queue["items"][0]["questions"])
            raw = app.state.workflows.applications.path.read_bytes()
            assert b"Synthetic scoped answer" not in raw and legal.encode() not in raw and prompt.encode() not in raw

    asyncio.run(exercise())


def test_application_agent_policy_and_stale_record_scope(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            job, _, _ = await seed(client, template_id)
            record = await send(client, "/api/applications", {"job_id": job["id"]})
            path = "/api/applications/" + record["id"]
            control = await send(client, "/api/workflows/control", method="GET")
            policy = {**control["policy"], "allow_workspace_reads": False, "mode": "autonomous"}
            await send(client, "/api/workflows/control", policy, method="PUT")
            await send(client, path + "/prepare", {"expected_version": 1, "request_id": str(uuid4())}, expected=403)
            await send(client, "/api/workflows/control", {**policy, "allow_workspace_reads": True}, method="PUT")
            run = await send(client, path + "/prepare", {"expected_version": 1, "request_id": str(uuid4())})
            run_path = "/api/workflows/" + run["id"]
            await wait(client, run_path, "awaiting_approval")
            await send(client, path + "/questions", {"expected_version": 1, "text": "Describe a project"})
            await approve_run(client, run_path)
            await wait(client, run_path, "failed")
            record = await send(client, path, method="GET")
            assert record["version"] == 2 and record["prepared"] is None
        await app.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_application_agent_attaches_only_current_approved_documents(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            job, career, _ = await seed(client, template_id)
            documents = await plan(client, [job["id"]], career["id"])
            await approve_run(client, documents)
            await wait(client, documents, "completed")
            result = (await send(client, documents + "/preparation", method="GET"))["jobs"][0]
            draft_path = "/api/tailoring/drafts/" + result["draft_id"]
            draft = await send(client, draft_path, method="GET")
            await review(client, draft)
            await send(client, draft_path + "/render/approve", {"expected_version": 1, "render_id": result["resume"]["render_id"]})
            letter = {"draft_id": draft["id"], "version": 1, "render_id": result["letter"]["render_id"]}
            await send(client, "/api/tailoring/letter-review", {"decision": "approve", "drafts": [letter]})
            record = await send(client, "/api/applications", {"job_id": job["id"]})
            path = "/api/applications/" + record["id"]
            assert all(item["status"] == "missing" for item in record["documents"].values())
            workflow = await send(client, path + "/prepare", {"expected_version": 1, "request_id": str(uuid4())})
            run = "/api/workflows/" + workflow["id"]
            await wait(client, run, "awaiting_approval")
            approvals = await send(client, "/api/workflows/approvals", method="GET")
            preview = next(item["preview"] for item in approvals if item["workflow_id"] == workflow["id"])
            assert preview["application"] == {"application_id": record["id"], "version": 1}
            assert preview["agents"] == ["application"] and preview["provider"] is None
            await approve_run(client, run)
            assert (await wait(client, run, "completed"))["application_prepared"] is True
            prepared = await send(client, path, method="GET")
            assert prepared["prepared"] and prepared["version"] == 2
            assert all(item["status"] == "approved" for item in prepared["documents"].values())
            assert not prepared["ready"] and prepared["unanswered"] > 0
            service = app.state.workflows.applications
            for kind, route in (("resume", "approved-documents"), ("letter", "approved-cover-letters")):
                scope = prepared["documents"][kind]["scope"]
                status, pdf = service.browser_document(record["id"], 2, kind)
                expected = await client.get(f"/api/tailoring/{route}/{job['id']}/{scope['draft_id']}/"
                                            f"{scope['version']}/{scope['render_id']}")
                assert expected.is_success
                assert status == "approved" and pdf == expected.content and pdf.startswith(b"%PDF")
            await send(client, draft_path + "/letter/regenerate", {"expected_version": 1})
            assert service.browser_document(record["id"], 2, "letter") == ("outdated", None)
            refreshed = await send(client, path, method="GET")
            assert refreshed["documents"]["letter"]["status"] == "outdated"
            await send(client, path + "/documents", {"expected_version": 2, "letter": letter}, method="PUT", expected=409)
            history = await send(client, "/api/workflows/history", method="GET")
            assert any(item["tool"] == "prepare_application_record" and item["agent"] == "application" for item in history)
        await app.state.workflows.close()

    asyncio.run(exercise())
