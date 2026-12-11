import asyncio
from uuid import uuid4

import httpx
import pytest

from backend.job_models import JobData, ManualJob, OpportunitySearch, SourceInput
from backend.jobs import JobStore
from backend.job_matching import JobMatching
from backend.job_workspace import JobWorkspace
from backend.documents import DocumentStore
from backend.knowledge import KnowledgeBase
from backend.main import create_app
from backend.profile import ProfileStore

TOKEN = "synthetic-discovery-workspace-token"
POSTING = "https://example.com/jobs/python"
DESCRIPTION = "Required skills: Python, SQL\n" + ("Build reliable data pipelines for this team. " * 5)


def board_payload():
    return {"jobs": [{
        "id": 1, "title": "Python Internship", "absolute_url": POSTING, "location": {"name": "India"},
        "content": DESCRIPTION,
    }], "meta": {"total": 1}}


async def wait_run(client, job_id, status):
    async with asyncio.timeout(5):
        while True:
            response = await client.get(f"/api/workflows/{job_id}")
            assert response.status_code == 200
            state = response.json()
            if state["status"] == status:
                return state
            assert state["status"] not in ("failed", "cancelled", "completed", "timed_out"), state
            await asyncio.sleep(.02)


async def add_source(client, board):
    response = await client.post("/api/jobs/sources", json={
        "provider": "greenhouse", "board": board, "company": "Synthetic Team", "permission_confirmed": True,
    })
    assert response.status_code == 201
    return response.json()["id"]


def test_internship_search_uses_title_when_employment_type_is_missing(tmp_path):
    profiles = ProfileStore(tmp_path)
    jobs = JobStore(tmp_path)
    matching = JobMatching(jobs, profiles, KnowledgeBase(profiles, DocumentStore(tmp_path)))
    settings = matching.settings().model_copy(update={"allowed_employment_types": ["internship"]})
    matching.save_settings(settings)
    for title, employment_type in (("Python Intern", None), ("Internship Coordinator", "full-time")):
        jobs.manual(ManualJob(company="Synthetic Team", title=title, employment_type=employment_type))
    page = JobWorkspace(jobs, matching).search(OpportunitySearch(employment_type="internship"), 10, 0)
    assert page.total == 1


def test_career_search_preferences_and_workflow_scope(tmp_path):
    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            for role in ("Research Analyst", "Retail Supervisor"):
                response = await client.post("/api/jobs/manual", json={"title": role})
                assert response.status_code == 201
            response = await client.post("/api/tailoring/careers", json={
                "name": "Research", "preferences": {"target_roles": ["Research Analyst"]},
            })
            assert response.status_code == 201, response.text
            identifier = response.json()["id"]
            path = "/api/jobs/opportunities/preferences"
            assert (await client.put(path, json={"query": "Retail"})).status_code == 200
            assert (await client.put(path, params={"career_id": identifier}, json={"query": "Research"})).status_code == 200
            assert (await client.get(path)).json()["query"] == "Retail"
            assert (await client.get(path, params={"career_id": identifier})).json()["query"] == "Research"
            assert (await client.get(path, params={"career_id": str(uuid4())})).status_code == 404
            result = await client.post("/api/jobs/opportunities/search", params={"career_id": identifier}, json={})
            assert result.json()["items"][0]["title"] == "Research Analyst"
            launch = await client.post("/api/workflows", json={
                "objective": "discover_opportunities", "request_id": str(uuid4()),
                "discovery": {"career_id": identifier, "search": {"query": "Research"}},
            })
            assert launch.status_code == 202, launch.text
            assert launch.json()["discovery"]["career_id"] == identifier
        await app.state.workflows.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("mode", ["assisted", "autonomous"])
def test_discovery_scope_dedup_partial_results_and_queue(tmp_path, monkeypatch, mode):
    monkeypatch.setattr("backend.jobs._HOST_INTERVAL", 0)

    async def exercise():
        calls = []
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)

        async def network(request):
            assert request.method == "GET" and request.url.host == "boards-api.greenhouse.io"
            assert "authorization" not in request.headers and "python" not in str(request.url)
            calls.append(request.url.path)
            if "/blocked/" in request.url.path:
                return httpx.Response(403)
            return httpx.Response(200, json=board_payload())

        async def forbid_model(*args, **kwargs):
            pytest.fail("Deterministic discovery must not dispatch model generation.")

        monkeypatch.setattr(app.state.model_gateway, "generate", forbid_model)
        app.state.job_discovery.transport = httpx.MockTransport(network)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            assert (await client.post("/api/jobs/opportunities/search", json={})).status_code == 401
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            if mode == "autonomous":
                assert (await client.put("/api/workflows/control", json={"mode": mode})).status_code == 204
            first, second, blocked, unselected = [await add_source(client, board) for board in ("one", "two", "blocked", "never")]
            parsed = (await client.post("/api/jobs/opportunities/interpret", json={
                "text": "Find remote Python internships in India at Synthetic Team",
            })).json()
            assert {key: parsed[key] for key in ("query", "location", "company", "employment_type", "workplace")} == {
                "query": "Python", "location": "India", "company": "Synthetic Team",
                "employment_type": "intern", "workplace": "remote",
            }
            criteria = {"query": "Python", "location": "India"}
            request = {
                "objective": "discover_opportunities", "request_id": str(uuid4()),
                "discovery": {"search": criteria, "source_ids": [first, second, blocked]},
            }
            start = await client.post("/api/workflows", json=request)
            assert start.status_code == 202, start.text
            workflow_id = start.json()["id"]
            if mode == "assisted":
                await wait_run(client, workflow_id, "awaiting_approval")
                assert not calls
                approval = (await client.get("/api/workflows/approvals")).json()[0]["preview"]
                assert approval["kind"] == "workspace_read"
                assert approval["discovery"]["source_ids"] == [first, second, blocked]
                assert (await client.post(f"/api/workflows/{workflow_id}/resume")).status_code == 409
                await client.post(f"/api/workflows/{workflow_id}/approval", json={"revision": 1, "decision": "approve"})
                await client.post(f"/api/workflows/{workflow_id}/resume")
            final = await wait_run(client, workflow_id, "completed")
            assert final["plan"]["delegates"] == ["job_discovery", "job_evaluation"]
            assert [(result["status"], result["added"]) for result in final["source_outcomes"]] == [
                ("complete", 1), ("complete", 0), ("restricted", 0),
            ]
            assert final["opportunities"]["total"] == 1
            assert (await client.post("/api/workflows", json=request)).json()["id"] == workflow_id
            assert len(calls) == 3 and not any("/never/" in path for path in calls)
            found = await client.post("/api/jobs/opportunities/search", json={**criteria, "source_id": second})
            assert found.headers["cache-control"] == "no-store"
            job = found.json()["items"][0]
            assert (await client.post("/api/jobs/opportunities/search", json={**criteria, "source_id": unselected})).json()["total"] == 0
            detail = (await client.get(f"/api/jobs/opportunities/{job['id']}")).json()
            assert {item["source_id"] for item in detail["job"]["observations"]} == {first, second}
            assert detail["match"]["eligibility"] == job["eligibility"]
            assert detail["job"]["details"]["posting_url"] == POSTING
            for action, view in [("shortlisted", "shortlisted"), ("dismissed", "dismissed"), ("new", "active"), ("reevaluate", "active")]:
                change = await client.post("/api/jobs/opportunities/bulk", json={"action": action,"ids": [job["id"], job["id"]]})
                assert change.json() == {"processed": 1}
                assert (await client.post("/api/jobs/opportunities/search", json={"view": view})).json()["total"] == 1
            search = await client.post("/api/jobs/opportunities/saved", json={"name": "Python", "search": criteria})
            preferences = await client.put("/api/jobs/opportunities/preferences", json={**criteria, "sort": "recent"})
            assert preferences.json()["sort"] == "recent"
            restarted = JobStore(tmp_path)
            assert restarted.opportunity_preferences().query == "Python"
            assert restarted.saved_searches()[0]["search"].location == "India"
            assert (await client.delete(f"/api/jobs/opportunities/saved/{search.json()['id']}")).status_code == 200
            assert (await client.post("/api/jobs/opportunities/search?offset=20", json={})).json() == {"items": [], "total": 1}
            assert len(calls) == 3

    asyncio.run(exercise())


def test_cancellation_preserves_completed_sources_and_releases_active_claim(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.jobs._HOST_INTERVAL", 0)

    async def exercise():
        waiting, released = asyncio.Event(), asyncio.Event()
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        calls = []

        async def network(request):
            calls.append(request.url.path)
            if "/slow/" in request.url.path:
                waiting.set()
                try:
                    await asyncio.Future()
                finally:
                    released.set()
            return httpx.Response(200, json=board_payload())

        app.state.job_discovery.transport = httpx.MockTransport(network)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as client:
            await client.put("/api/workflows/control", json={"mode": "autonomous"})
            source_ids = [await add_source(client, board) for board in ("first", "slow", "last")]
            started = (await client.post("/api/workflows", json={
                "objective": "discover_opportunities", "request_id": str(uuid4()),
                "discovery": {"source_ids": source_ids},
            })).json()
            async with asyncio.timeout(5):
                await waiting.wait()
                response = await client.post(f"/api/workflows/{started['id']}/cancel")
                await released.wait()
            cancelled = response.json()
            assert cancelled["status"] == "cancelled"
            assert [value["status"] for value in cancelled["source_outcomes"]] == ["complete", "interrupted"]
            assert (await client.post("/api/jobs/opportunities/search", json={})).json()["total"] == 1
            await asyncio.sleep(.02)
            sources = (await client.get("/api/jobs/sources")).json()
            assert next(source for source in sources if source["id"] == source_ids[1])["status"] == "paused"
            assert len(calls) == 2

    asyncio.run(exercise())


def test_shortlist_survives_deduplication_and_reopen(tmp_path):
    store = JobStore(tmp_path)
    a = store.manual(ManualJob(company="Synthetic Team", title="Python Internship", posting_url=POSTING))
    b = store.manual(ManualJob(company="Synthetic Team", title="Python Internship", description=DESCRIPTION,
                               posting_url="https://example.com/jobs/duplicate", locations=["India"]))
    assert a.id != b.id
    store.dispositions([str(b.id)], "shortlisted")
    source = store.add_source(SourceInput(provider="greenhouse", board="test", company="Synthetic Team", permission_confirmed=True))
    claimed, owner, _ = store.claim(source.id)
    store.finish(claimed, owner, [("1", JobData(
        company="Synthetic Team", title="Python Internship", posting_url=POSTING, locations=["India"], description=DESCRIPTION,
    ))], status="complete", skipped=0)
    reopened = JobStore(tmp_path)
    rows = list(reopened.opportunity_candidates(0, OpportunitySearch(view="shortlisted")))
    result, = rows
    assert result["id"] in {a.id, b.id}
    assert len(reopened.get(result["id"]).observations) == 3


def test_title_pagination_evaluates_only_the_requested_page(tmp_path, monkeypatch):
    from backend import job_matching

    jobs = JobStore(tmp_path)
    profiles = ProfileStore(tmp_path)
    matching = JobMatching(jobs, profiles, KnowledgeBase(profiles, DocumentStore(tmp_path)))
    workspace = JobWorkspace(jobs, matching)
    for index in range(23):
        jobs.manual(ManualJob(title=f"Engineer {index:02}", posting_url=f"https://example.com/jobs/{index}"))
    evaluate = job_matching.evaluate
    calls = []

    def observe(*args):
        calls.append(args[0])
        return evaluate(*args)

    monkeypatch.setattr(job_matching, "evaluate", observe)
    search = OpportunitySearch(sort="title")
    page = workspace.search(search, 20, 20)
    assert page.total == 23
    assert [item.title for item in page.items] == ["Engineer 20", "Engineer 21", "Engineer 22"]
    assert len(calls) == 3
    assert workspace.search(search, 20, 40).total == 23
    assert len(calls) == 3
