import asyncio
import os
from uuid import uuid4

import httpx
import pytest

from backend.execution import WorkflowError
from backend.main import create_app
from test_resume_preparation import wait
from test_resume_tailoring import TOKEN, make_app, seed, send

BASE = "/api/conversations"


def test_routine_policy_runs_discovery_and_drafts_without_review(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path)
        async with connect(app) as http:
            job, career, _ = await seed(http, template)
            await send(http, "/api/workflows/control", {"routine_autonomy": True}, method="PUT")
            thread = (await send(http, BASE))["id"]
            greeting = await message(http, thread, "Hello")
            assert not greeting["workflow_id"] and "find jobs" in greeting["note"]
            await send(http, "/api/jobs/manual", {"title": "Analyst Intern", "company": "Synthetic Lab",
                       "employment_type": "internship"})
            for command in ("Find Analyst jobs", "Find and rank the 10 best internships for my profile",
                            "Prepare a resume for this job"):
                item = await message(http, thread, command, job_id=job["id"], career_id=career["id"])
                run = await wait(http, "/api/workflows/" + item["workflow_id"], "completed")
                assert run["status"] == "completed"
                result = await send(http, turn_path(thread, item), method="GET")
                assert result["approval"] is None
                if "internships" in command:
                    assert result["discovery"]["matches"][0]["title"] == "Analyst Intern"
        await app.state.workflows.close()

    asyncio.run(exercise())


def test_conversation_search_refinement_is_explicit():
    from backend.conversation_intent import ConversationIntent
    from backend.job_models import OpportunitySearch

    prior = OpportunitySearch(query="robotics", employment_type="internship", location="India")
    change = ConversationIntent(action="search", prior_search=True, query="fabricated topic",
                                workplace="remote", limit=3, clear_filters=["location"])
    result = change.search("Only remote ones, anywhere in the world", prior)
    assert (result.query, result.employment_type, result.location, result.workplace) == ("robotics", "internship", "", "remote")
    confused = ConversationIntent(action="search", location="Sample Employer", company="Sample Employer")
    result = confused.search("Any remote internships at Sample Employer?")
    assert (result.company, result.location, result.employment_type) == ("Sample Employer", "", "internship")


@pytest.mark.skipif(not os.getenv("FRIDAY_TEST_OLLAMA"), reason="requires the loopback Ollama model")
def test_private_conversation_interprets_and_runs_an_internship_search(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path)
        async with connect(app) as http:
            await seed(http, template)
            await send(http, "/api/jobs/manual", {"title": "Robotics Intern", "company": "Synthetic Lab",
                                                 "employment_type": "internship"})
            await send(http, "/api/ai/settings?provider=ollama",
                       {"model": os.environ["FRIDAY_TEST_OLLAMA"], "timeout_seconds": 30}, method="PUT")
            await send(http, "/api/workflows/control",
                       {"routine_autonomy": True, "allow_model_generation": True}, method="PUT")
            thread = (await send(http, BASE))["id"]
            item = await message(http, thread, "Find and rank the 10 best internships for my profile")
            assert item["interpreted_locally"] and item["workflow_id"], item
            await wait(http, "/api/workflows/" + item["workflow_id"], "completed")
            view = await send(http, turn_path(thread, item), method="GET")
            assert view["approval"] is None
            assert [job["title"] for job in view["discovery"]["matches"]] == ["Robotics Intern"]
            assert any(row["tool"] == "rank_opportunities" for row in view["activity"])
        await app.state.workflows.close()

    asyncio.run(exercise())


def connect(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                             headers={"Authorization": "Bearer " + TOKEN})


async def message(client, thread, text, **scope):
    return await send(client, f"{BASE}/{thread}/messages", {"request_id": str(uuid4()), "text": text, **scope}, expected=202)


def turn_path(thread, item):
    return f"{BASE}/{thread}/turns/{item['id']}"


def test_goal_parallel_failure_fallback_and_clarification(tmp_path, monkeypatch):
    from backend.specialist_tools import ToolExecution

    async def exercise():
        app, _, template = make_app(tmp_path)
        engine = app.state.workflows
        execute = engine._tools.execute
        both = asyncio.Event()
        started = set()

        async def controlled(agent, name, arguments):
            if name in {"professional_evidence", "job_catalogue"}:
                started.add(name)
                if len(started) == 2:
                    both.set()
                await asyncio.wait_for(both.wait(), 2)
                if name == "job_catalogue":
                    return ToolExecution(tool=name, status="failed")
            return await execute(agent, name, arguments)

        async with connect(app) as client:
            job, _, _ = await seed(client, template)
            thread = (await send(client, BASE))["id"]
            missing = await message(client, thread, "Use local AI to review this job")
            assert not missing["workflow_id"] and "Choose a job" in missing["note"]
            unsafe = await message(client, thread, "Find jobs and submit an application")
            assert not unsafe["workflow_id"]
            monkeypatch.setattr(engine._tools, "execute", controlled)
            item = await message(client, thread, "Find Analyst jobs and review my evidence; check recruitment")
            view = await finish(client, turn_path(thread, item), item)
            steps = {step["task"]: step for step in view["goal_steps"]}
            assert steps["ranking"]["after"] == ["catalogue"]
            progress = {step["task"]: step for step in view["goal_progress"]}
            assert progress["catalogue"]["status"] == "failed"
            assert progress["evidence"]["status"] == "completed"
            assert progress["ranking"]["reason"] == "using_saved_catalogue"
            assert view["discovery"]["total"] == 1
            unavailable = await message(client, thread, "Use local AI to review this job", job_id=job["id"])
            skipped = await finish(client, turn_path(thread, unavailable), unavailable)
            assert next(step for step in skipped["goal_progress"] if step["task"] == "semantic")["status"] == "skipped"
            assert skipped["semantic_suggestions"] is None
        await engine.close()

    asyncio.run(exercise())


def test_goal_resumes_only_unfinished_read_after_restart(tmp_path, monkeypatch):
    async def exercise():
        app, templates, template = make_app(tmp_path)
        engine = app.state.workflows
        in_progress = asyncio.Event()

        async def interruptible(agent, name, arguments):
            if name == "document_inventory":
                in_progress.set()
                await asyncio.Event().wait()
            return await execute(agent, name, arguments)

        execute = engine._tools.execute
        monkeypatch.setattr(engine._tools, "execute", interruptible)
        async with connect(app) as client:
            await seed(client, template)
            thread = (await send(client, BASE))["id"]
            turn = await message(client, thread, "Review my evidence and check my resumes")
            path = turn_path(thread, turn)
            run = "/api/workflows/" + turn["workflow_id"]
            await wait(client, run, "awaiting_approval")
            approval = (await send(client, path, method="GET"))["approval"]
            await send(client, path, {"action": "approve", "revision": approval["revision"]})
            await send(client, path, {"action": "resume"})
            await asyncio.wait_for(in_progress.wait(), 3)
            async with asyncio.timeout(3):
                while True:
                    view = await send(client, path, method="GET")
                    if any(item["task"] == "evidence" and item["status"] == "completed" for item in view["goal_progress"]):
                        break
                    await asyncio.sleep(.02)
        await engine.close()

        from backend.profile import ProfileStore

        reopened = create_app(profile_store=ProfileStore(tmp_path / "data"), template_store=templates,
                              local_auth_token=TOKEN)
        execute = reopened.state.workflows._tools.execute

        async def resumed(agent, name, arguments):
            assert name == "document_inventory"
            return await execute(agent, name, arguments)

        monkeypatch.setattr(reopened.state.workflows._tools, "execute", resumed)
        async with connect(reopened) as client:
            assert (await send(client, path, method="GET"))["status"] == "interrupted"
            await send(client, path, {"action": "resume"})
            await wait(client, run, "completed")
            view = await send(client, path, method="GET")
            assert all(step["status"] == "completed" for step in view["goal_progress"])
            assert view["tool_calls"] == 3
        await reopened.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.skipif(not os.getenv("FRIDAY_TEST_OLLAMA"), reason="requires the loopback Ollama model")
def test_goal_routes_approved_review_to_real_ollama(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path)
        async with connect(app) as client:
            job, career, _ = await seed(client, template)
            await send(client, "/api/ai/settings?provider=ollama",
                       {"model": os.environ["FRIDAY_TEST_OLLAMA"], "timeout_seconds": 30}, method="PUT")
            await send(client, "/api/workflows/control", {"allow_model_generation": True}, method="PUT")
            thread = (await send(client, BASE))["id"]
            turn = await message(client, thread, "Evaluate this job and check my resumes; use local AI",
                                 job_id=job["id"], career_id=career["id"])
            path = turn_path(thread, turn)
            run = "/api/workflows/" + turn["workflow_id"]
            await wait(client, run, "awaiting_approval")
            approval = (await send(client, path, method="GET"))["approval"]
            assert approval["preview"]["provider"] == "ollama" and approval["preview"]["input_digest"]
            assert approval["preview"]["goal"]["job_id"] == job["id"]
            await send(client, path, {"action": "approve", "revision": approval["revision"]})
            await send(client, path, {"action": "resume"})
            async with asyncio.timeout(112):
                while True:
                    state = await send(client, path, method="GET")
                    if state["status"] != "running":
                        break
                    await asyncio.sleep(.2)
            assert state["status"] == "completed" and state["approval"]["status"] == "used", state
            assert next(step for step in state["goal_progress"] if step["task"] == "semantic")["status"] == "completed"
            assert state["semantic_suggestions"] is not None
        await app.state.workflows.close()

    asyncio.run(exercise())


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
