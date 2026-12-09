import asyncio
from uuid import uuid4

import httpx

from test_resume_preparation import approve_run, wait
from test_resume_tailoring import TOKEN, make_app, seed, send


def test_workspace_shortlist_to_batch_preparation_with_stale_record(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            endpoint = "/api/applications/preparation-batch"
            assert (await client.post(endpoint, json={})).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            first, career, _ = await seed(client, template)
            second = await send(client, "/api/jobs/manual", {
                "title": "Research analyst", "company": "Synthetic Records",
                "application_url": "https://example.com/careers/analyst",
            })
            jobs = [first["id"], second["id"]]
            await send(client, "/api/jobs/opportunities/bulk", {"action": "shortlisted", "ids": jobs})
            payload = {"job_ids": jobs, "career_id": career["id"], "request_id": str(uuid4())}
            await send(client, endpoint, {**payload, "job_ids": [jobs[0], jobs[0]]}, expected=422)
            planned = await send(client, endpoint, payload, expected=202)
            assert planned["issues"] == []
            run = planned["workflow"]
            assert (await send(client, endpoint, payload))["workflow"]["id"] == run["id"]
            path = "/api/workflows/" + run["id"]
            await wait(client, path, "awaiting_approval")
            first_scope, second_scope = run["application_batch"]
            changed = first_scope["application_id"]
            remaining = second_scope["application_id"]
            await send(client, f"/api/applications/{changed}/questions", {
                "expected_version": first_scope["version"], "text": "Describe a project",
            })
            await send(client, path + "/resume", expected=409)
            await approve_run(client, path)
            complete = await wait(client, path, "completed")
            assert [(item["application_id"], item["prepared"]) for item in complete["application_results"]] == [
                (changed, False), (remaining, True),
            ]
            board = await send(client, "/api/applications", method="GET")
            assert {item["id"]: item["lane"] for item in board["applications"]} == {
                changed: "draft", remaining: "prepared",
            }
            queue = await send(client, "/api/applications/review", method="GET")
            assert any(item["id"] == remaining and item["application_link"] == "https://example.com/careers/analyst"
                       for item in queue["items"])
            assert await send(client, f"/api/applications/{remaining}/timeline", method="GET") == []
        await app.state.workflows.close()

    asyncio.run(exercise())
