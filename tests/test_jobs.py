from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from backend.job_models import EmployerInput, JobError, ManualJob, OpportunitySearch, SourceInput, board_from_public_link
from backend.jobs import JobDiscovery, JobStore
from backend.main import create_app
from backend.profile import ProfileStore

TOKEN = "synthetic-job-discovery-local-token"
DESCRIPTION = "An explicitly reported role with detailed responsibilities and a clearly identified location for the candidate."

def add(store, provider="greenhouse", board="fixture", **values):
    return store.add_source(SourceInput(
        provider=provider, board=board, company="Example employer",
        employer_group="growth_stage", permission_confirmed=True, **values,
    ))


def greenhouse(id=1, **fields):
    return {
        "id": id, "internal_job_id": id, "title": "Engineer",
        "location": {"name": "Toronto"}, "absolute_url": f"https://job-boards.greenhouse.io/fixture/jobs/{id}",
        "content": f"&amp;lt;p&amp;gt;{DESCRIPTION}&amp;lt;/p&amp;gt;",
        "metadata": [{"name": "Visa sponsorship", "value": "No"}],
        "updated_at": "2025-01-01T12:00:00Z", **fields,
    }


def lever(id="test", **fields):
    return {
        "id": id, "text": "Engineer", "categories": {"location": "Toronto", "commitment": "Full-time"},
        "descriptionPlain": DESCRIPTION, "hostedUrl": f"https://jobs.lever.co/fixture/{id}",
        "applyUrl": f"https://jobs.lever.co/fixture/{id}/apply", **fields,
    }


def ashby(**fields):
    return {
        "title": "Engineer", "location": "Toronto", "isListed": True, "workplaceType": "Hybrid",
        "descriptionPlain": DESCRIPTION, "jobUrl": "https://jobs.ashbyhq.com/fixture/example",
        "applyUrl": "https://jobs.ashbyhq.com/fixture/example/apply",
        "publishedAt": "2025-01-04T10:00:00Z", "employmentType": "FullTime",
        "compensation": {"summaryComponents": [
            {"compensationType": "Salary", "currencyCode": "CAD", "interval": "1 YEAR", "minValue": 100, "maxValue": 200},
            {"compensationType": "EquityPercentage", "minValue": 0.5, "maxValue": 1},
        ]},
        **fields,
    }


@pytest.fixture
def unpaced(monkeypatch):
    monkeypatch.setattr("backend.jobs._REFRESH_INTERVAL", 0)
    monkeypatch.setattr("backend.jobs._HOST_INTERVAL", 0)


def test_board_candidates_and_career_strategies_are_local_and_scoped(tmp_path):
    assert board_from_public_link("https://boards.greenhouse.io/embed/job_board?for=sample").board == "sample"
    assert board_from_public_link("https://boards.greenhouse.io/embed/job_board?for=one&for=two") is None
    store = JobStore(tmp_path)
    entry = store.add_employer(EmployerInput(
        name="Synthetic employer", career_url="https://jobs.eu.lever.co/synthetic-eu",
        industries=["Research"], markets=["France"], categories=["research"],
    ))
    for title, url in (
        ("Analyst", "https://job-boards.greenhouse.io/synthetic/jobs/7"),
        ("Coordinator", "https://jobs.lever.co.attacker.example/no"),
        ("Engineer", "https://jobs.ashbyhq.com/%2e%2e/other"),
    ):
        store.manual(ManualJob(company=entry.name, title=title, application_url=url))
    assert {(board.provider, board.region, board.board) for board in store.board_candidates(entry.id)} == {
        ("lever", "eu", "synthetic-eu"), ("greenhouse", "global", "synthetic"),
    }
    assert store.sources() == []
    store.opportunity_preferences(OpportunitySearch(query="global"))
    store.opportunity_preferences(OpportunitySearch(query="research"), career_id="one")
    reopened = JobStore(tmp_path)
    assert reopened.opportunity_preferences(career_id="one").query == "research"
    assert reopened.opportunity_preferences(career_id="two").query == "global"


def test_large_metadata_fallback_keeps_detailed_observations(tmp_path, unpaced, monkeypatch):
    store = JobStore(tmp_path)
    source = add(store)
    monkeypatch.setattr("backend.job_sources.MAX_RESPONSE", 400_000)
    calls = []

    def fetch(request):
        content = request.url.params.get("content")
        calls.append(content)
        if len(calls) == 1:
            return httpx.Response(200, json={"jobs": [greenhouse(1), greenhouse(900)], "meta": {"total": 2}})
        if content:
            return httpx.Response(200, content=b"x" * 400_001)
        jobs = [{"id": index, "title": f"Role {index}", "absolute_url": f"https://job-boards.greenhouse.io/fixture/jobs/{index}"}
                for index in range(1, 601)]
        return httpx.Response(200, json={"jobs": jobs, "meta": {"total": len(jobs)}})

    discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(fetch))
    first = asyncio.run(discovery.refresh(source.id))
    assert first.source.status == "complete"
    second = asyncio.run(discovery.refresh(source.id))
    assert (second.source.status, second.received, second.added, second.closed) == ("partial", 600, 599, 0)
    assert calls == ["true", "true", None]
    rows = list(store.matching_candidates(time.time(), include_expired=False))
    assert len(rows) == 601 and any(DESCRIPTION in str(row["details"]) for row in rows)


def test_snapshots_provenance_manual_and_cross_source_dedup(tmp_path: Path, unpaced) -> None:
    calls = []

    async def respond(request):
        assert request.method == "GET" and "authorization" not in request.headers
        calls.append(request)
        if request.url.host == "boards-api.greenhouse.io":
            assert request.url.params["content"] == "true"
            assert request.url.path == "/v1/boards/fixture/jobs"
            row = greenhouse(content=f"<p>{DESCRIPTION}</p><script>hidden_marker()</script>")
            return httpx.Response(200, json={"jobs": [row], "meta": {"total": 1}})
        if request.url.host == "api.eu.lever.co":
            assert request.url.params["mode"] == "json" and request.url.params["skip"] == "0"
            return httpx.Response(200, json=[lever()])
        assert request.url.host == "api.ashbyhq.com"
        assert request.url.params["includeCompensation"] == "true"
        return httpx.Response(200, json={"apiVersion": "1", "jobs": [
            ashby(), ashby(isListed=False, title="Unlisted role"),
        ]})

    async def exercise():
        store = JobStore(tmp_path)
        manual = store.manual(ManualJob(posting_url="https://boards.greenhouse.io/fixture/jobs/1?utm_source=test#detail"))
        assert manual.status == "unknown" and manual.details.title is None
        assert not calls
        discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond))
        for source in (add(store), add(store, "lever", region="eu"), add(store, "ashby")):
            result = await discovery.refresh(source.id)
            assert result.source.status == "complete" and result.received == 1 and result.added == 0
        assert len(calls) == 3
        restarted = JobStore(tmp_path)
        assert len(restarted.browse(20, 0, "open")) == 1
        view = restarted.get(manual.id)
        assert view.details.description == DESCRIPTION
        assert view.details.posting_date.isoformat() == "2025-01-04T10:00:00+00:00"
        assert view.details.deadline is None and view.details.eligibility is None
        assert view.details.sponsorship == "not_offered"
        assert view.details.compensation.minimum == 100
        assert view.details.compensation.currency == "CAD"
        traces = {item.reference: item.provider for item in view.observations}
        assert traces[view.field_sources["sponsorship"]] == "greenhouse"
        assert traces[view.field_sources["compensation"]] == "ashby"
        assert set(traces.values()) == {"manual", "greenhouse", "lever", "ashby"}

    asyncio.run(exercise())


def test_incremental_http_and_authoritative_removal(tmp_path: Path, unpaced) -> None:
    replies = [
        (200, {"jobs": [greenhouse()], "meta": {"total": 1}}, {"etag": '"v1"'}),
        (304, None, {}),
        (200, {"jobs": [greenhouse()], "meta": {"total": 1}}, {"etag": '"v1"'}),
        (200, {"jobs": [], "meta": {"total": 1}}, {}),
        (503, None, {}),
        (200, {"jobs": [], "meta": {"total": 0}}, {}),
        (200, {"jobs": [greenhouse()], "meta": {"total": 1}}, {}),
    ]
    validators = []

    async def respond(request):
        validators.append(request.headers.get("if-none-match"))
        status, data, headers = replies.pop(0)
        return httpx.Response(status, json=data, headers=headers)

    async def exercise():
        store = JobStore(tmp_path)
        source = add(store)
        discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond))
        first = await discovery.refresh(source.id)
        assert first.added == 1
        item = store.browse(20, 0, None)[0]
        original = store.get(item.id).observations[0]
        unchanged = await discovery.refresh(source.id)
        assert unchanged.source.status == "unchanged"
        repeated = await discovery.refresh(source.id)
        assert repeated.updated == 0 and store.get(item.id).observations[0].last_changed == original.last_changed
        assert (await discovery.refresh(source.id)).source.status == "partial"
        assert (await discovery.refresh(source.id)).source.status == "unavailable"
        assert store.get(item.id).status == "open"
        removed = await discovery.refresh(source.id)
        assert removed.closed == 1 and store.get(item.id).status == "expired"
        assert not store.get(item.id).observations[0].active
        assert (await discovery.refresh(source.id)).updated == 1
        assert store.get(item.id).status == "open"

    asyncio.run(exercise())
    assert validators == [None, '"v1"', '"v1"', '"v1"', None, None, None]


def test_lever_paging_partial_rate_limit_preserves_other_jobs(tmp_path, monkeypatch, unpaced):
    monkeypatch.setattr("backend.job_sources.PAGE_SIZE", 2)
    offsets = []
    refresh = 0

    async def respond(request):
        skip = request.url.params["skip"]
        offsets.append(skip)
        if refresh and skip == "2":
            return httpx.Response(429, headers={"Retry-After": "80"})
        return httpx.Response(200, json=[lever("a"), lever("b")] if skip == "0" else [lever("c")])

    async def exercise():
        nonlocal refresh
        store = JobStore(tmp_path)
        source = add(store, "lever")
        second = add(store, "lever", "another")
        discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond))
        assert (await discovery.refresh(source.id)).added == 3
        refresh = 1
        limited = await discovery.refresh(source.id)
        assert limited.source.status == "rate_limited" and limited.received == 2 and limited.closed == 0
        assert limited.source.next_allowed.timestamp() - time.time() > 75
        assert store.catalogue()["open"] == 3
        with pytest.raises(JobError) as blocked:
            await discovery.refresh(second.id)
        assert blocked.value.status == 429

    asyncio.run(exercise())
    assert offsets == ["0", "2", "0", "2"]


@pytest.mark.parametrize(("status", "expected"), [(403, "restricted"), (302, "unavailable"), (503, "unavailable"), (0, "timeout")])
def test_source_errors_and_redirect_do_not_issue_more_requests(tmp_path, status, expected):
    calls = []

    async def respond(request):
        calls.append(request)
        if not status:
            raise httpx.ReadTimeout("Synthetic timeout", request=request)
        return httpx.Response(status, headers={"Location": "https://127.0.0.1/private"})

    async def exercise():
        store = JobStore(tmp_path)
        result = await JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond)).refresh(add(store).id)
        assert result.source.status == expected and result.closed == 0

    asyncio.run(exercise())
    assert len(calls) == 1


def test_deadline_and_shared_application_url_do_not_merge_distinct_jobs(tmp_path, unpaced):
    async def respond(request):
        one = lever("first", text="Engineer", applyUrl="https://example.com/apply")
        two = lever("second", text="Engineer", descriptionPlain="Separate engineering requisition.", applyUrl="https://example.com/apply")
        return httpx.Response(200, json=[one, two])

    async def exercise():
        store = JobStore(tmp_path)
        source = add(store, "lever")
        await JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond)).refresh(source.id)
        assert len(store.browse(10, 0, "open")) == 2
        past = store.manual(ManualJob(title="Past", deadline="2020-01-01"))
        assert past.status == "expired"
        manual = store.manual(ManualJob(description="Pasted description without a company"))
        assert manual.status == "unknown" and manual.details.company is None

    asyncio.run(exercise())


def test_protected_http_and_catalogue_agent(tmp_path, unpaced):
    calls = []

    async def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"jobs": [greenhouse()], "meta": {"total": 1}})

    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        app.state.job_discovery.transport = httpx.MockTransport(respond)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            assert (await client.get("/api/jobs")).status_code == 401
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            for url in ("javascript:alert(1)", "https://127.0.0.1/secret", "https://user:secret@example.com/path"):
                assert (await client.post("/api/jobs/manual", json={"posting_url": url})).status_code == 422
            for board in ("../other", "evil?parameter=1", "https://example.com"):
                assert (await client.post("/api/jobs/sources", json={
                    "provider": "greenhouse", "company": "Example", "board": board, "permission_confirmed": True,
                })).status_code == 422
            manual = await client.post("/api/jobs/manual", json={
                "posting_url": "https://example.com/careers/item", "description": "<script>inert()</script>",
            })
            assert manual.status_code == 201 and not calls
            source = (await client.post("/api/jobs/sources", json={
                "provider": "greenhouse", "board": "fixture", "company": "Example", "permission_confirmed": True,
            })).json()
            path = "/api/jobs/sources/" + source["id"] + "/refresh"
            assert (await client.post("/api/workflows/emergency", json={"engaged": True})).status_code == 204
            assert (await client.post(path)).status_code == 409 and not calls
            assert (await client.post("/api/workflows/emergency", json={"engaged": False})).status_code == 204
            assert (await client.post(path)).json()["added"] == 1
            listed = await client.get("/api/jobs?status=open&limit=1")
            assert listed.headers["cache-control"] == "no-store" and listed.json()[0]["title"] == "Engineer"
            started = await client.post("/api/workflows", json={"objective": "job_discovery"})
            workflow = "/api/workflows/" + started.json()["id"]
            async with asyncio.timeout(4):
                while (await client.get(workflow)).json()["status"] != "awaiting_approval":
                    await asyncio.sleep(0.02)
            preview = (await client.get("/api/workflows/approvals")).json()[0]
            assert "job_catalogue" in preview["preview"]["tools"]
            assert (await client.post(workflow + "/approval", json={"revision": 1, "decision": "approve"})).status_code == 200
            assert (await client.post(workflow + "/resume")).status_code == 202
            async with asyncio.timeout(4):
                while (result := (await client.get(workflow)).json())["status"] != "completed":
                    await asyncio.sleep(0.02)
            catalogue = result["specialist_reports"][0]["tools"][1]["result"]
            assert catalogue == {"kind": "job_catalogue", "open": 1, "expired": 0, "unknown": 1, "enabled_sources": 1}
            assert len(calls) == 1
            assert (await client.patch("/api/jobs/sources/" + source["id"], json={"enabled": False})).status_code == 200
            assert (await client.post(path)).status_code == 409

    asyncio.run(exercise())


def test_employer_controls_and_assisted_import(tmp_path, unpaced):
    async def exercise():
        app = create_app(profile_store=ProfileStore(tmp_path), local_auth_token=TOKEN)
        calls = []

        async def respond(request):
            calls.append(request)
            return httpx.Response(403)

        app.state.job_discovery.transport = httpx.MockTransport(respond)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/jobs/employers")).status_code == 401
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            directory = (await client.get("/api/jobs/employers")).json()
            assert {"USA", "India", "Switzerland"} <= {market for entry in directory for market in entry["markets"]}
            data = {"name": "Example employer", "career_url": "https://example.com/careers",
                    "industries": ["Agriculture"], "markets": ["Kenya"], "categories": ["non_tech"]}
            new = await client.post("/api/jobs/employers", json=data)
            assert new.status_code == 201
            path = "/api/jobs/employers/" + new.json()["id"]
            assert (await client.post("/api/jobs/employers", json=data)).status_code == 409
            source = add(app.state.job_discovery.store)
            refresh = f"/api/jobs/sources/{source.id}/refresh"
            await client.patch(path, json={"enabled": False})
            assert not next(entry for entry in JobStore(tmp_path).employers() if entry.id == new.json()["id"]).enabled
            assert (await client.post(refresh)).status_code == 409
            manual_url = "https://www.linkedin.com/jobs/view/123"
            imported = (await client.post("/api/jobs/manual", json={"posting_url": manual_url, "platform": "linkedin"})).json()
            assert imported["observations"][0]["source_id"] == "manual:linkedin" and not calls
            await client.patch(path, json={"enabled": True})
            health = (await client.post(refresh)).json()["source"]
            assert health["status"] == "restricted" and "manual import" in health["message"]
            assert health["last_complete"] is None and len(calls) == 1

    asyncio.run(exercise())


def test_internship_snapshot_deduplicates_and_respects_cooldown(tmp_path, unpaced):
    async def exercise():
        store = JobStore(tmp_path)
        internship = {
            "company_name": "Example employer", "title": "Engineer", "id": "one",
            "url": "https://jobs.lever.co/fixture/one?utm_source=repo",
            "active": True, "is_visible": True, "locations": ["Toronto"],
        }
        github = add(store, "github", "owner/repository/dev")
        lever_source = add(store, "lever")
        calls = []

        async def respond(request):
            calls.append(request)
            if request.url.host == "api.lever.co":
                return httpx.Response(200, json=[lever("one")])
            assert request.url.host == "api.github.com"
            assert request.url.path == "/repos/owner/repository/contents/.github/scripts/listings.json"
            assert request.url.params["ref"] == "dev"
            assert request.headers["accept"] == "application/vnd.github.raw+json"
            if "If-None-Match" in request.headers:
                return httpx.Response(304)
            return httpx.Response(200, headers={"etag": '"one"'}, json=[
                internship, {**internship, "id": "hidden", "is_visible": False},
                {**internship, "id": "closed", "active": False},
            ])

        discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond))
        assert (await discovery.refresh(github.id)).added == 1
        assert (await discovery.refresh(lever_source.id)).added == 0
        listing, = store.browse(10, 0, None)
        assert listing.observation_count == 2
        with pytest.raises(JobError, match="cooling down"):
            await discovery.refresh(github.id)
        with store._connection(write=True) as db:
            db.execute("UPDATE discovery_sources SET next_allowed = 0 WHERE id = ?", (github.id,))
        assert (await discovery.refresh(github.id)).source.status == "unchanged"
        assert len(calls) == 3

    asyncio.run(exercise())


def test_smartrecruiters_and_direct_feed_safety(tmp_path, unpaced):
    async def exercise():
        store = JobStore(tmp_path)
        smart = add(store, "smartrecruiters")
        rss = add(store, "career_rss", "duke-libraries")
        with pytest.raises(JobError, match="supported employer feed"):
            add(store, "career_rss", "example.com")
        with pytest.raises(ValueError):
            add(store, "github", "owner/../dev")
        existing = store.manual(ManualJob(posting_url="https://jobs.smartrecruiters.com/Fixture/123-test-role"))
        responses = iter([
            httpx.Response(200, json={"offset": 0, "totalFound": 1, "content": [
                {"id": "123", "name": "Engineer", "company": {"identifier": "fixture"},
                 "visibility": "PUBLIC", "ref": "https://169.254.169.254/"},
            ]}),
            httpx.Response(200, text='<rss><channel><title>Job Feed</title><link>https://library.duke.edu/</link>'
                           '<item><title>Analyst</title><link>https://library.duke.edu/job/1</link>'
                           '<description>&lt;p&gt;Research&lt;/p&gt;</description></item></channel></rss>'),
            httpx.Response(200, content=b'<!DOCTYPE rss [<!ENTITY injected SYSTEM "file:///local.xml">]><rss/>'),
            httpx.Response(302, headers={"Location": "http://127.0.0.1/"}),
        ])
        calls = []

        async def respond(request):
            calls.append((request.method, request.url.host))
            return next(responses)

        discovery = JobDiscovery(store, stopped=lambda: False, transport=httpx.MockTransport(respond))
        result = await discovery.refresh(smart.id)
        assert result.source.status == "complete" and result.received == 1 and result.added == 0
        assert len(store.get(existing.id).observations) == 2
        result = await discovery.refresh(rss.id)
        assert result.source.status == "complete" and result.added == 1
        assert [job.title for job in store.browse(20, 0, "unknown")] == ["Analyst"]
        invalid = await discovery.refresh(rss.id)
        assert invalid.source.status == "invalid" and invalid.source.last_complete == result.source.last_complete
        assert (await discovery.refresh(rss.id)).source.status == "unavailable"
        assert calls == [("GET", "api.smartrecruiters.com"), *[("GET", "library.duke.edu")] * 3]

    asyncio.run(exercise())
