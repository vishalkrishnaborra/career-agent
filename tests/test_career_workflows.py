import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx

from backend.main import create_app
from backend.resume_templates import TemplateError
from test_career_guidance import discovered
from test_resume_preparation import approve_run, wait
from test_resume_tailoring import TOKEN, make_app, seed, send

BASE = "/api/career-workflows"


def http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                             headers={"Authorization": f"Bearer {TOKEN}"})


async def start(client, career, question="Which skills should I learn next?", **options):
    body = {"career_id": career, "question": question, "request_id": str(uuid4()), **options}
    run = await send(client, BASE + "/question", body, expected=202)
    path = "/api/workflows/" + run["id"]
    await wait(client, path, "awaiting_approval")
    return body, run, path


def test_review_coordinates_evidence_memory_outcomes_goals_and_history(tmp_path):
    async def exercise():
        app, templates, template = make_app(tmp_path)
        async with http(app) as client:
            job, career, _ = await seed(client, template)
            other = await send(client, "/api/tailoring/careers", {"name": "Sparse synthetic scope"})
            cid = career["id"]
            path = f"{BASE}/careers/{cid}"
            listing = {"title": "Analyst", "company": "Synthetic report publisher",
                       "requirements": {"required_skills": ["Python", "SQL"]}}
            discovered(app.state.job_discovery.store, [
                {**listing, "posting_url": f"https://publisher.example/jobs/{index}"} for index in range(3)
            ])
            memory = await send(client, "/api/memory", {"kind": "procedure", "option": "collect_evidence",
                                                       "confirmed": True, "career_id": cid, "agent": "career_intelligence"})
            await send(client, "/api/memory", {"kind": "procedure", "option": "review_first",
                                               "confirmed": True, "career_id": other["id"], "agent": "career_intelligence"})
            await send(client, "/api/learning/settings", {"enabled": True, "revision": 0}, method="PUT")
            scope = {"setting": "work_mode", "task": "ranking", "career_id": cid}
            review = await send(client, "/api/learning/feedback", {**scope, "value": "remote"})
            await send(client, "/api/learning/approve", {**scope, "value": "remote", "token": review["choices"][0]["token"], "confirmed": True})
            missing = await client.get(path + "/history", headers={"Authorization": ""})
            assert missing.status_code == 401 and missing.headers["cache-control"] == "no-store"
            thread = str(uuid4())
            body, run, workflow = await start(client, cid, thread_id=thread)
            approvals = await send(client, "/api/workflows/approvals", method="GET")
            preview = next(item["preview"] for item in approvals if item["workflow_id"] == run["id"])
            assert preview["career_focus"] == "skills" and preview["career_id"] == cid and preview["career_thread_id"] == thread
            assert "coordinate_career_review" in preview["tools"] and preview["provider"] is None
            assert not await send(client, path + "/history", method="GET")
            assert (await send(client, BASE + "/question", body, expected=202))["id"] == run["id"]
            await send(client, BASE + "/question", {**body, "question": "What about my resume?"}, expected=409)
            await approve_run(client, workflow)
            completed = await wait(client, workflow, "completed")
            assert completed["career_assessment_id"] == run["id"]
            first = (await send(client, path + "/history", method="GET"))[0]
            assert first["memory"] == {"procedure": memory["id"]}
            assert "collect_evidence" not in str(first) and body["question"] not in str(completed)
            assert first["preferences"]["work_modes"] == ["remote"] and first["evidence"]["skill"] == 1
            assert first["counts"]["sample"] == 3 and first["counts"]["submitted"] == 0
            assert first["recommendations"][0]["kind"] == "skills" and first["recommendations"][0]["references"]
            assert any(item["kind"] == "opportunities" for item in first["recommendations"])

            selected = {"review_id": first["id"], "key": first["recommendations"][0]["key"]}
            plan = (await send(client, path + "/actions", selected))[0]
            assert (await send(client, path + "/actions", selected))[0]["id"] == plan["id"]
            await send(client, f"{BASE}/careers/{other['id']}/actions", selected, expected=404)
            action = path + "/actions/" + plan["id"]
            await send(client, action, {"status": "in_progress", "expected_version": 1}, method="PUT")
            plan = (await send(client, action, {"status": "completed", "expected_version": 2}, method="PUT"))[0]
            assert [item["status"] for item in plan["changes"]] == ["planned", "in_progress", "completed"]
            await send(client, action, {"status": "planned", "expected_version": 1}, method="PUT", expected=409)

            title = first["recommendations"][0]["title"]
            goal_path = f"/api/career-guidance/careers/{cid}/goals"
            goal = (await send(client, goal_path, {"name": "SQL"}))[0]
            await send(client, goal_path + "/" + goal["id"], {"expected_version": 1, "milestones": 2}, method="PUT")
            _, _, repeat = await start(client, cid)
            await approve_run(client, repeat)
            await wait(client, repeat, "completed")
            second = (await send(client, path + "/history", method="GET"))[0]
            assert second["previous_id"] == first["id"] and second["changes"]["sample"] == 0
            by_title = {item["title"]: item for item in second["recommendations"]}
            assert by_title[title]["key"] == selected["key"] and by_title[title]["reason"] != first["recommendations"][0]["reason"]
            assert goal["id"] in by_title[title]["references"]
            _, _, sparse = await start(client, other["id"], "Assess my career strategy")
            await approve_run(client, sparse)
            await wait(client, sparse, "completed")
            isolated = (await send(client, f"{BASE}/careers/{other['id']}/history", method="GET"))[0]
            assert isolated["counts"]["sample"] == 0 and not isolated["previous_id"]
            assert all(item["kind"] == "assessment" for item in isolated["recommendations"])
            assert first["memory"]["procedure"] not in str(isolated)

            now = datetime.now(UTC)
            worker = app.state.briefings
            summary = {"reviews": 1, "profiles_with_priority_gaps": 1}
            assert worker.career_reviews.weekly("synthetic-week", now, lambda: None) == summary
            assert worker.career_reviews.weekly("synthetic-week", now, lambda: None) == summary
            history = await send(client, path + "/history", method="GET")
            assert len(history) == 3 and history[0]["previous_id"] == second["id"]
            assert title.encode() not in app.state.workflows.applications.path.read_bytes()
        await app.state.workflows.close()
        restarted = create_app(profile_store=app.state.profile_store, template_store=templates, local_auth_token=TOKEN)
        async with http(restarted) as client:
            assert len(await send(client, path + "/history", method="GET")) == 3
            assert (await send(client, path + "/actions", method="GET"))[0]["changes"][-1]["status"] == "completed"
    asyncio.run(exercise())


def test_review_recovery_and_local_interview_practice(tmp_path, monkeypatch):
    async def exercise():
        app, _, template = make_app(tmp_path)
        async with http(app) as client:
            job, career, _ = await seed(client, template)
            other = await send(client, "/api/tailoring/careers", {"name": "Unrelated profile"})
            cid = career["id"]
            path = f"{BASE}/careers/{cid}"
            application = await send(client, "/api/applications", {"job_id": job["id"], "career_id": cid})
            practice = path + "/practice/" + application["id"]
            assert len(await send(client, path + "/practice", method="GET")) == 1
            prompts = await send(client, practice, method="GET")
            first = prompts["questions"][0]
            assert "Python" in first["question"] and first["evidence"]
            answer = "During a synthetic test I built Python reports and verified the result."
            response = await send(client, practice, {"prompt_id": first["id"], "answer": answer})
            assert all(item["signal"] for item in response["checks"])
            assert "wording cues" in response["guidance"] and answer not in str(response)
            weak = await send(client, practice, {"prompt_id": first["id"], "answer": "A generic description."})
            assert not any(item["signal"] for item in weak["checks"])
            assert answer.encode() not in app.state.workflows.applications.path.read_bytes()
            await send(client, practice, {"prompt_id": "f" * 64, "answer": answer}, expected=409)
            await send(client, f"{BASE}/careers/{other['id']}/practice/{application['id']}", method="GET", expected=404)

            service = app.state.career_reviews
            original = service.assess
            saved = []
            def interrupt(*args, **kwargs):
                saved.append(original(*args, **kwargs))
                if len(saved) == 1:
                    raise TemplateError(503, "Synthetic interruption after saving.")
                return saved[-1]
            monkeypatch.setattr(service, "assess", interrupt)
            _, workflow, target = await start(client, cid, "Can I prepare for an interview?")
            await approve_run(client, target)
            interrupted = await wait(client, target, "interrupted")
            assert interrupted["errors"][-1]["code"] == "execution_error"
            await send(client, target + "/resume", expected=202)
            state = await wait(client, target, "completed")
            assert UUID(state["career_assessment_id"]) == UUID(workflow["id"])
            assert saved == [workflow["id"], workflow["id"]]
            assert len(await send(client, path + "/history", method="GET")) == 1
            assert state["tool_calls"] == 2
            await send(client, "/api/workflows/emergency", {"engaged": True}, expected=204)
            await send(client, practice, method="GET", expected=409)
            await send(client, BASE + "/question", {"career_id": cid, "question": "Career strategy", "request_id": str(uuid4())}, expected=409)
        await app.state.workflows.close()
    asyncio.run(exercise())
