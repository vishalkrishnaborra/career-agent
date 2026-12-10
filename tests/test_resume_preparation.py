import asyncio
import os
import shutil
import time
from threading import Event
from uuid import uuid4

import httpx
import pytest

from backend import resume_compiler
from backend.cloud_sync import import_task, sync_changes
from backend.execution import WorkflowError
from backend.main import create_app
from backend.resume_preparation import interpret_preparation
from backend.profile import ProfileStore
from backend.resume_templates import TemplateError, TemplateStore
from test_resume_tailoring import SOURCE, TOKEN, make_app, review, seed, send


async def wait(client, path, status):
    async with asyncio.timeout(30):
        while True:
            state = await send(client, path, method="GET")
            if state["status"] == status:
                return state
            assert state["status"] not in ("failed", "cancelled", "completed", "timed_out"), state
            await asyncio.sleep(.05)


async def plan(client, job_ids=None, career_id=None):
    command = "Prepare documents for selected jobs" if job_ids else "Prepare resumes for shortlisted jobs"
    body = {"command": command, "job_ids": job_ids or [], "career_id": career_id, "request_id": str(uuid4())}
    run = await send(client, "/api/workflows/prepare", body)
    path = "/api/workflows/" + run["id"]
    await wait(client, path, "awaiting_approval")
    same = await send(client, "/api/workflows/prepare", body)
    assert same["id"] == run["id"]
    return path


async def approve_run(client, path):
    await send(client, path + "/approval", {"revision": 1, "decision": "approve"})
    await send(client, path + "/resume")


def test_preparation_command_requires_explicit_target_selection():
    assert interpret_preparation("Please prepare resumes for my shortlisted jobs.")
    assert not interpret_preparation("Prepare a resume for this job")
    with pytest.raises(TemplateError):
        interpret_preparation("Prepare resumes for shortlisted jobs and apply")


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_cloud_handoff_to_approved_local_pdf(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        origin = "https://friday.owner-test.workers.dev"
        public = {"seq": 42, "board": "synthetic", "source_id": "42", "title": "Analyst", "location": "Remote"}
        url = "https://job-boards.greenhouse.io/synthetic/jobs/42"
        identifier, lease = str(uuid4()), str(uuid4())
        staged, receipts = [], []
        acknowledged = False

        def coordinator(request):
            nonlocal acknowledged
            if request.url.path.endswith("/claim"):
                task = {"id": identifier, "lease": lease, "kind": "review_listing", "capability": "documents",
                        "lease_until": int(time.time() * 1000) + 60_000, "job_seq": 42,
                        "listing": {**public, "url": url}}
                return httpx.Response(200, json={"task": None if acknowledged else task})
            if request.url.path.endswith("/changes"):
                return httpx.Response(200, json={"cursor": 1, "changes": [
                    {"cursor": 1, "kind": "job", "payload": {**public, "active": 1}},
                ] if request.url.params["after"] == "0" else []})
            receipts.append(request.content)
            if request.url.path.endswith("/finish"):
                acknowledged = True
            return httpx.Response(200, json={"accepted": True})

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            _, career, _ = await seed(client, template_id)
            with httpx.Client(base_url=origin, transport=httpx.MockTransport(coordinator)) as cloud:
                store = app.state.job_discovery.store
                assert import_task(cloud, store, lambda *args: staged.append(args))
                assert not sync_changes(cloud, store, origin)
                assert not import_task(cloud, store, lambda *args: staged.append(args))
            [(request_id, job_id)] = staged
            assert request_id == identifier
            ranked = await send(client, "/api/jobs/matching/ranked?show_filtered=true", method="GET")
            assert any(item["job_id"] == job_id for item in ranked["items"])
            scope = {"command": "Prepare documents for selected jobs", "request_id": request_id, "job_ids": [job_id],
                     "career_id": career["id"]}
            plan_state = await send(client, "/api/workflows/prepare", scope)
            assert (await send(client, "/api/workflows/prepare", scope))["id"] == plan_state["id"]
            path = "/api/workflows/" + plan_state["id"]
            await wait(client, path, "awaiting_approval")
            await approve_run(client, path)
            await wait(client, path, "completed")
            [ready] = (await send(client, path + "/preparation", method="GET"))["jobs"]
            render = ready["resume"]["render_id"]
            assert render and ready["resume"]["status"] == "pending"
            draft_id = ready["draft_id"]
            approved_url = f"/api/tailoring/approved-documents/{job_id}/{draft_id}/1/{render}"
            assert (await client.get(approved_url)).status_code == 409
            draft_path = "/api/tailoring/drafts/" + draft_id
            await review(client, await send(client, draft_path, method="GET"))
            await send(client, draft_path + "/render/approve", {"expected_version": 1, "render_id": render})
            pdf = await client.get(approved_url)
            assert pdf.is_success and pdf.headers["cache-control"] == "no-store"
            assert "Synthetic Candidate" in resume_compiler.pdf_text(pdf.content)
            assert all(draft_id.encode() not in payload and render.encode() not in payload for payload in receipts)
        await app.state.workflows.close()
        # Reopen a copy with its original key material and exact approval scope.
        backup = tmp_path / "restore"
        shutil.copytree(tmp_path / "data", backup / "data")
        shutil.copytree(tmp_path / "template-store", backup / "template-store")
        restored = create_app(profile_store=ProfileStore(backup / "data"),
                              template_store=TemplateStore(backup / "template-store"), local_auth_token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restored), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            reopened = await client.get(approved_url)
            assert reopened.is_success and reopened.content == pdf.content
        await restored.state.workflows.close()

    asyncio.run(exercise())


def test_preparation_pause_resume_and_cancellation(tmp_path, monkeypatch):
    async def exercise():
        app, templates, template_id = make_app(tmp_path)
        engine = app.state.workflows
        service = engine.preparation
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            job, career, _ = await seed(client, template_id)
            start = Event()
            release = Event()
            finished = Event()
            calls = []

            def prepare(target, item, permit):
                calls.append(target.job_id)
                if len(calls) == 1:
                    start.set()
                    try:
                        assert release.wait(10)
                        with pytest.raises(WorkflowError, match="no longer owns"):
                            permit()
                    finally:
                        finished.set()
                return item

            monkeypatch.setattr(service, "prepare", prepare)
            path = await plan(client, [job["id"]], career["id"])
            await approve_run(client, path)
            assert await asyncio.to_thread(start.wait, 10)
            assert (await send(client, path + "/pause"))["status"] == "interrupted"
            release.set()
            assert await asyncio.to_thread(finished.wait, 10)
        await engine.close()
        restarted = create_app(profile_store=app.state.profile_store, template_store=templates, local_auth_token=TOKEN)
        engine = restarted.state.workflows
        monkeypatch.setattr(engine.preparation, "prepare", prepare)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            assert (await send(client, path, method="GET"))["status"] == "interrupted"
            await send(client, path + "/resume")
            complete = await wait(client, path, "completed")
            assert complete["tool_calls"] == 2 and len(calls) == 2
            pending = await plan(client)
            assert (await send(client, pending + "/cancel"))["status"] == "cancelled"
            await send(client, pending + "/resume", expected=409)
        await engine.close()

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_real_preparation_batch_approval_reuse_and_failure_isolation(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        engine = app.state.workflows
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/workflows/prepare", json={})).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            job, _, _ = await seed(client, template_id)
            overflow = SOURCE.replace(r"\begin{document}", r"\begin{document}\parbox{1pt}{OverflowFixture}")
            template = await send(client, "/api/templates", {"name": "Overflow fixture", "source": overflow,
                                                              "values": {"name": "Synthetic Candidate"}})
            await send(client, f"/api/templates/{template['id']}/lock", {"expected_version": 1, "locked": True}, method="PUT")
            bad_job = await send(client, "/api/jobs/manual", {
                "title": "Developer", "company": "Synthetic Failing Employer", "requirements": {"required_skills": ["Python"]},
            })
            await send(client, "/api/tailoring/careers", {
                "name": "Development", "template_id": template["id"], "preferences": {"target_roles": ["Developer"]},
            })
            selected = [bad_job["id"], job["id"]]
            path = await plan(client, selected)
            state = await send(client, path, method="GET")
            assert state["plan"]["delegates"] == ["job_evaluation", "resume_tailoring"]
            assert (await send(client, "/api/tailoring", method="GET"))["drafts"] == []
            await approve_run(client, path)
            state = await wait(client, path, "completed")
            assert state["tool_calls"] == 4
            failed, ready = (await send(client, path + "/preparation", method="GET"))["jobs"]
            assert failed["issues"] == ["resume_failed"] and failed["letter"]["render_id"]
            assert ready["issues"] == [] and ready["resume"]["render_id"] and ready["letter"]["render_id"]
            assert ready["resume"]["status"] == ready["letter"]["status"] == "pending"
            assert "SQL" in ready["missing_information"]
            draft_path = f"/api/tailoring/drafts/{ready['draft_id']}"
            draft = await send(client, draft_path, method="GET")
            await review(client, draft)
            await send(client, draft_path + "/render/approve", {"expected_version": 1, "render_id": ready["resume"]["render_id"]})
            scopes = [{"draft_id": row["draft_id"], "version": row["letter"]["version"], "render_id": row["letter"]["render_id"]}
                      for row in [ready, failed]]
            bad_scope = {**scopes[1], "render_id": str(uuid4())}
            await send(client, "/api/tailoring/letter-review", {"decision": "approve", "drafts": [scopes[0], bad_scope]}, expected=409)
            assert (await send(client, draft_path + "/letter", method="GET"))["status"] == "pending"
            await send(client, "/api/tailoring/letter-review", {"decision": "approve", "drafts": scopes})
            approved = f"/api/tailoring/approved-cover-letters/{job['id']}/{ready['draft_id']}/1/{scopes[0]['render_id']}"
            response = await client.get(approved)
            assert response.is_success and response.headers["cache-control"] == "no-store"
            assert "Synthetic Employer" in resume_compiler.pdf_text(response.content)
            assert (await client.get(approved.replace(job["id"], bad_job["id"]))).status_code == 409
            again = await plan(client)
            await approve_run(client, again)
            await wait(client, again, "completed")
            same = (await send(client, again + "/preparation", method="GET"))["jobs"][0]
            assert same["draft_id"] == ready["draft_id"] and same["resume"]["render_id"] == ready["resume"]["render_id"]
            assert same["resume"]["status"] == same["letter"]["status"] == "approved"
            assert same["letter"]["render_id"] == scopes[0]["render_id"]
            letter_path = draft_path + "/letter"
            before = await send(client, letter_path, method="GET")
            changed = await send(client, letter_path, {"expected_version": 1, "text": before["text"] + "\n\nI know SQL."}, method="PUT")
            assert changed["version"] == 2 and "unsupported_wording" in changed["issues"]
            assert (await client.get(approved)).status_code == 409
            unsupported = await send(client, letter_path + "/render", {"expected_version": 2})
            await send(client, "/api/tailoring/letter-review", {"decision": "approve", "drafts": [
                {"draft_id": draft["id"], "version": 2, "render_id": unsupported["render_id"]},
            ]}, expected=409)
            regenerated = await send(client, letter_path + "/regenerate", {"expected_version": 2})
            assert regenerated["version"] == 3 and regenerated["status"] == "pending" and not regenerated["issues"]
            fresh = await send(client, letter_path + "/render", {"expected_version": 3})
            await send(client, "/api/tailoring/letter-review", {"decision": "reject", "drafts": [
                {"draft_id": draft["id"], "version": 3, "render_id": fresh["render_id"]},
            ]})
            assert (await send(client, letter_path, method="GET"))["status"] == "rejected"
        await engine.close()

    asyncio.run(exercise())
