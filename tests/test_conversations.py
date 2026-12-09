import asyncio
import os
from uuid import uuid4

import httpx

from backend.execution import WorkflowError
from backend.main import create_app
from test_resume_preparation import wait
from test_resume_tailoring import TOKEN, make_app, seed, send

BASE = "/api/conversations"


def connect(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                             headers={"Authorization": "Bearer " + TOKEN})


async def message(client, thread, text, **scope):
    return await send(client, f"{BASE}/{thread}/messages", {"request_id": str(uuid4()), "text": text, **scope}, expected=202)


def turn_path(thread, item):
    return f"{BASE}/{thread}/turns/{item['id']}"


async def finish(client, path, item):
    workflow = "/api/workflows/" + item["workflow_id"]
    await wait(client, workflow, "awaiting_approval")
    view = await send(client, path, method="GET")
    approval = view["approval"]
    assert approval["status"] == "pending" and approval["preview"]["provider"] is None
    await send(client, path, {"action": "resume"}, expected=409)
    await send(client, path, {"action": "approve", "revision": approval["revision"] + 1}, expected=409)
    await send(client, path, {"action": "approve", "revision": approval["revision"]})
    await send(client, path, {"action": "resume"})
    await wait(client, workflow, "completed")
    return await send(client, path, method="GET")


def test_conversation_runs_real_workflows_with_scoped_approval_and_history(tmp_path):
    async def exercise():
        app, templates, template = make_app(tmp_path)
        async with connect(app) as http:
            unauthenticated = await http.get(BASE, headers={"Authorization": ""})
            assert unauthenticated.status_code == 401 and unauthenticated.headers["cache-control"] == "no-store"
            job, career, _ = await seed(http, template)
            thread = (await send(http, BASE))["id"]
            other = (await send(http, BASE))["id"]
            first = await message(http, thread, "Find Analyst jobs")
            discovery = await finish(http, turn_path(thread, first), first)
            assert discovery["discovery"]["matches"][0]["id"] == job["id"]
            assert any(row["tool"] == "rank_opportunities" for row in discovery["activity"])
            await send(http, f"{BASE}/{other}/turns/{first['id']}", {"action": "cancel"}, expected=404)

            ambiguous = await message(http, other, "Evaluate this job")
            assert not ambiguous["workflow_id"] and "Choose a job" in ambiguous["note"]
            follow_up = await message(http, thread, "Evaluate these jobs")
            assert (await finish(http, turn_path(thread, follow_up), follow_up))["discovery"]["total"] == 1
            selected = await message(http, thread, "Evaluate this job", job_id=job["id"], career_id=career["id"])
            result = await finish(http, turn_path(thread, selected), selected)
            assert result["approval"]["preview"]["discovery"]["job_id"] == job["id"]
            assert result["discovery"]["job_ids"] == [job["id"]]

            docs = await message(http, thread, "Tailor my resume for this job")
            await wait(http, "/api/workflows/" + docs["workflow_id"], "awaiting_approval")
            prepared = await send(http, turn_path(thread, docs), method="GET")
            assert str(prepared["approval"]["preview"]["preparation"][0]["job_id"]) == job["id"]
            management = await message(http, thread, "Cancel this workflow")
            assert management["target_turn"] == docs["id"] and management["action"] == "cancel"
            assert (await send(http, turn_path(thread, management), {"action": "cancel"}))["status"] == "cancelled"
            if os.environ.get("FRIDAY_TEST_COMPILER") == "1":
                rendered = await message(http, thread, "Prepare resumes for shortlisted jobs")
                output = await finish(http, turn_path(thread, rendered), rendered)
                document = output["documents"][0]
                assert document["resume"]["render_id"] and document["resume"]["status"] != "approved"
                preview = await http.get(f"/api/tailoring/drafts/{document['draft_id']}/comparison-pdf",
                                         params={"version": document["resume"]["version"]})
                assert preview.status_code == 200 and preview.content.startswith(b"%PDF")

            record = await send(http, "/api/applications", {"job_id": job["id"], "career_id": career["id"]})
            application = await message(http, thread, "Prepare this application", application_id=record["id"])
            result = await finish(http, turn_path(thread, application), application)
            assert result["application"]["id"] == record["id"] and result["application"]["unanswered"] > 0
            assert not {"answers", "questions"} & result["application"].keys()

            advice = await message(http, thread, "How should I improve my career strategy?")
            result = await finish(http, turn_path(thread, advice), advice)
            assert result["approval"]["preview"]["career_thread_id"] == thread
            assert result["career"]["roles"] == ["Analyst"]
            cleared = await message(http, thread, "Evaluate this job", clear_job=True)
            assert not cleared["workflow_id"] and "Choose a job" in cleared["note"]
            assert not (await message(http, thread, "Evaluate this job"))["workflow_id"]
            assert b"How should I improve my career strategy?" not in app.state.workflows.applications.path.read_bytes()
        await app.state.workflows.close()
        restarted = create_app(profile_store=app.state.profile_store, template_store=templates, local_auth_token=TOKEN)
        async with connect(restarted) as http:
            turns = await send(http, f"{BASE}/{thread}", method="GET")
            assert any(item["workflow_id"] == advice["workflow_id"] for item in turns)
            assert (await send(http, turn_path(thread, advice), method="GET"))["status"] == "completed"
            assert (await send(http, f"{BASE}/{other}", method="GET")) == [ambiguous]
    asyncio.run(exercise())


def test_interrupted_start_reuses_request_scope_and_external_actions_are_not_routed(tmp_path, monkeypatch):
    async def exercise():
        app, _, template = make_app(tmp_path)
        async with connect(app) as http:
            await seed(http, template)
            thread = (await send(http, BASE))["id"]
            unsafe = await message(http, thread, "Submit this application and send my email")
            assert unsafe["intent"] == "clarification" and not unsafe["workflow_id"]
            setup = await message(http, thread, "Continue onboarding")
            assert setup["intent"] == "onboarding" and not setup["workflow_id"] and not setup["retryable"]
            request_id = str(uuid4())
            request = {"request_id": request_id, "text": "Find Analyst jobs"}
            original = app.state.workflows.start
            attempts = []
            def start(plan):
                attempts.append(plan.request_id)
                if len(attempts) == 1:
                    raise WorkflowError(409, "A workflow is already running.")
                return original(plan)
            monkeypatch.setattr(app.state.workflows, "start", start)
            url = f"{BASE}/{thread}/messages"
            failed = await send(http, url, request, expected=202)
            assert failed["retryable"] and "already running" in failed["note"]
            assert (await send(http, f"{BASE}/{thread}", method="GET"))[-1] == failed
            resumed = await send(http, turn_path(thread, failed), {"action": "retry"})
            assert resumed["workflow_id"] and attempts[0] == attempts[1]
            duplicate = await send(http, url, request, expected=202)
            assert duplicate["workflow_id"] == resumed["workflow_id"] and len(attempts) == 2
            await send(http, url, {**request, "text": "Evaluate this job"}, expected=409)
            response = await send(http, url, {"request_id": str(uuid4()), "text": "token=synthetic-private-value"}, expected=422)
            assert "synthetic-private-value" not in str(response)
        await app.state.workflows.close()
    asyncio.run(exercise())
