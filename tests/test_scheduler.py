import asyncio
from datetime import UTC, datetime

import httpx

from backend.execution import ExecutionPolicy
from backend.gmail import Connection, GoogleCooldown
from backend.job_models import JobData, SourceInput
from backend.scheduled_tasks import next_discovery
from backend.scheduler import Change, Result, Schedule, Scheduler, Settings, quiet_end
from test_gmail import TOKEN
from test_outreach import application, seed
from test_resume_tailoring import TOKEN as TAILORING_TOKEN, make_app, seed as seed_tailoring


def instant(value):
    return datetime.fromisoformat(value).timestamp()


def config(scheduler, **updates):
    view = scheduler.view()
    return scheduler.save(Change(revision=view["revision"], **{**view["settings"].model_dump(), **updates}))


def test_quiet_hours_timezone_changes_and_posting_peaks(tmp_path):
    at = instant("2027-03-14T06:30:00+00:00")
    settings = Settings(timezone="America/New_York", quiet_start=22 * 60, quiet_end=3 * 60)
    assert quiet_end(at, settings) == instant("2027-03-14T07:00:00+00:00")
    at = instant("2027-01-15T14:45:00+00:00")
    postings = [JobData(posting_date=datetime(2027, 1, day, hour, minute, tzinfo=UTC), locations=[country])
                for country, hour in [("United States", 15), ("India", 4)]
                for day in (12, 13, 14) for minute in (15, 35)]
    assert next_discovery(at, 1800, postings) == instant("2027-01-15T15:00:00+00:00")
    assert next_discovery(at, 1800, postings[:2]) == at + 1800
    at = instant("2027-01-16T03:45:00+00:00")
    assert next_discovery(at, 1800, postings) == instant("2027-01-16T04:00:00+00:00")
    scheduler = Scheduler(tmp_path, lambda: (ExecutionPolicy(mode="autonomous"), False), {}, now=lambda: at, busy=lambda: False)
    tasks = scheduler.settings().tasks
    tasks["alerts"] = Schedule(enabled=True)
    config(scheduler, paused=False, timezone="UTC", quiet_start=0, quiet_end=360, tasks=tasks)
    assert scheduler.claim() is None
    config(scheduler, timezone="Asia/Kolkata")
    assert scheduler.claim()[0] == "alerts"


def test_durable_concurrency_budget_resource_pressure_and_recovery(tmp_path):
    current = [instant("2027-01-01T12:00:00+00:00")]
    load = [True]
    stopped = [False]
    policy = lambda: (ExecutionPolicy(mode="autonomous"), stopped[0])
    build = lambda: Scheduler(tmp_path, policy, {}, now=lambda: current[0], busy=lambda: load[0])
    first, resumed = build(), build()
    tasks = first.settings().tasks
    tasks["discovery"] = Schedule(enabled=True, daily_limit=1, priority=2)
    tasks["gmail"] = Schedule(enabled=True, priority=3)
    tasks["preparation"] = Schedule(enabled=True, priority=5)
    config(first, paused=False, tasks=tasks)
    gmail, discovery = first.claim(), resumed.claim()
    assert gmail[0] == "gmail" and discovery[0] == "discovery" and first.claim() is None
    first.finish(*discovery, "complete", Result(count=1))
    current[0] += 181
    first.finish(*gmail, "complete", Result(count=90))  # Expired even before another executor claims it.
    # A new worker reclaims the missed claim once it expires.
    retry = resumed.claim()
    assert retry[0] == gmail[0] and retry[1] != gmail[1]
    first.finish(*gmail, "complete", Result(count=90))  # Stale worker cannot commit.
    resumed.finish(*retry, "cooldown", Result(status="cooldown", retry_at=current[0] + 7200))
    current[0] += 3600
    assert first.claim() is None
    assert any(row["status"] == "interrupted" for row in first.view()["history"])
    assert not any(row["count"] == 90 for row in first.view()["history"])
    assert first.view()["tasks"]["discovery"]["used"] == 1
    load[0] = False
    stopped[0] = True
    assert first.claim() is None
    stopped[0] = False
    selected = first.claim()
    assert selected[0] == "preparation"
    first.finish(*selected, "complete", Result())
    current[0] = instant("2027-01-02T00:01:00+00:00")
    assert first.view()["tasks"]["discovery"]["used"] == 0


def test_scheduler_gmail_cooldown_and_graceful_interruption(tmp_path):
    async def example():
        at = [instant("2027-01-01T12:00:00+00:00")]
        started = asyncio.Event()

        async def cooldown(guard, scheduler):
            raise GoogleCooldown("1800")

        async def slow(guard, scheduler):
            started.set()
            await asyncio.Event().wait()

        scheduler = Scheduler(tmp_path, lambda: (ExecutionPolicy(mode="autonomous"), False),
                              {"gmail": cooldown, "alerts": slow}, now=lambda: at[0], busy=lambda: False)
        tasks = scheduler.settings().tasks
        tasks["gmail"] = Schedule(enabled=True, priority=5)
        tasks["alerts"] = Schedule(enabled=True)
        config(scheduler, paused=False, tasks=tasks)
        await scheduler._execute(*scheduler.claim())
        assert scheduler.view()["tasks"]["gmail"]["next"].startswith("2027-01-01T12:30")
        scheduler.start()
        await asyncio.wait_for(started.wait(), 2)
        await scheduler.close()
        assert scheduler.view()["history"][0]["status"] == "interrupted"
    asyncio.run(example())


def test_shortlist_prepares_text_once_without_approval_or_rendering(tmp_path):
    async def example():
        app, _, template_id = make_app(tmp_path)
        scheduler = app.state.scheduler
        scheduler.busy = lambda: False
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TAILORING_TOKEN}) as http:
            await seed_tailoring(http, template_id)
            tasks = scheduler.settings().tasks
            tasks["preparation"] = Schedule(enabled=True)
            config(scheduler, paused=False, minimum_fit=0, tasks=tasks)
            app.state.workflows.store.set_policy(ExecutionPolicy(mode="autonomous"))
            await scheduler._execute(*scheduler.claim())
            view = (await http.get("/api/tailoring")).json()
            [draft] = view["drafts"]
            detail = (await http.get("/api/tailoring/drafts/" + draft["id"])).json()
            assert detail["status"] == "pending" and not detail["render"]
            letter = (await http.get("/api/tailoring/drafts/" + draft["id"] + "/letter")).json()
            assert letter["status"] == "pending"
            again = await scheduler.handlers["preparation"](lambda: None, scheduler)
            assert again.count == 0
            assert (await http.get("/api/workflows/approvals")).json() == []
    asyncio.run(example())


def test_scheduler_protected_discovery_and_persistent_alerts(tmp_path):
    async def example():
        app = seed(tmp_path)
        scheduler = app.state.scheduler
        scheduler.now = lambda: instant("2027-01-21T04:00:00+00:00")
        scheduler.busy = lambda: False
        jobs = app.state.job_discovery.store
        jobs.add_source(SourceInput(provider="greenhouse", board="synthetic", company="Synthetic Employer", permission_confirmed=True))
        calls = []
        def board(request):
            assert request.method == "GET" and request.url.host == "boards-api.greenhouse.io"
            calls.append(request)
            return httpx.Response(200, json={"jobs": [{"id": 1, "internal_job_id": 2, "title": "Python Intern",
                "absolute_url": "https://example.org/jobs/1", "location": {"name": "India"}}]})
        app.state.job_discovery.transport = httpx.MockTransport(board)
        gmail_calls = []
        app.state.communications._save(Connection(client_id="synthetic.apps.googleusercontent.com", client_secret="synthetic-client-secret",
                                                 refresh_token="synthetic-refresh", account="synthetic-mailbox"))
        def gmail(request):
            gmail_calls.append((request.method, request.url.host, request.url.path))
            if request.url.host == "oauth2.googleapis.com":
                assert request.method == "POST"
                return httpx.Response(200, json={"access_token": "synthetic-access", "token_type": "Bearer"})
            assert request.method == "GET" and request.url.host == "gmail.googleapis.com"
            if request.url.path.endswith("/profile"):
                return httpx.Response(200, json={"historyId": "91"})
            assert request.url.path.endswith("/messages")
            return httpx.Response(200, json={"messages": []})
        app.state.communications.transport = httpx.MockTransport(gmail)
        app_id = application(app)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            endpoint = "/api/scheduler"
            assert (await http.get(endpoint)).status_code == 401
            http.headers["Authorization"] = "Bearer " + TOKEN
            await http.post("/api/communications/interviews", json={
                "application_id": app_id, "kind": "interview", "title": "Synthetic interview",
                "start": "2027-01-21T10:00", "end": "2027-01-21T11:00", "timezone": "Asia/Kolkata",
            })
            settings = scheduler.settings()
            settings.paused = False
            settings.tasks["discovery"] = Schedule(enabled=True, priority=5)
            settings.tasks["gmail"] = Schedule(enabled=True, priority=4)
            settings.tasks["alerts"] = Schedule(enabled=True)
            response = await http.put(endpoint, json={"revision": 0, **settings.model_dump()})
            assert response.is_success and response.headers["cache-control"] == "no-store"
            assert scheduler.claim() is None  # Assisted mode remains in force.
            app.state.workflows.store.set_policy(ExecutionPolicy(mode="autonomous"))
            await scheduler._execute(*scheduler.claim())
            await scheduler._execute(*scheduler.claim())
            await scheduler._execute(*scheduler.claim())
            assert len(calls) == 1
            assert len(gmail_calls) == 3 and app.state.communications.connection().history_id == "91"
            view = (await http.get(endpoint)).json()
            assert view["ranked"][0]["title"] == "Python Intern"
            [alert] = view["alerts"]
            assert alert["kind"] == "interview" and alert["target"] == app_id
            assert all(value not in scheduler.path.read_bytes() for value in (b"Synthetic interview", b"synthetic-refresh"))
            await http.post(endpoint + f"/alerts/{alert['id']}/read")
            guard = lambda: None
            await scheduler.handlers["alerts"](guard, scheduler)
            assert not scheduler.view()["alerts"]
            assert (await http.put(endpoint, json={"revision": 0, **settings.model_dump()})).status_code == 409
    asyncio.run(example())


def test_scheduled_discovery_skips_only_cloud_owned_boards(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_CLOUD_MANAGED_BOARDS", "greenhouse:remote-board")
    app = seed(tmp_path)
    discovery = app.state.job_discovery
    for board in ("remote-board", "local-board"):
        discovery.store.add_source(SourceInput(provider="greenhouse", board=board, company="Synthetic Employer",
                                               permission_confirmed=True))
    calls = []

    def fetch(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"jobs": [], "meta": {"total": 0}})

    discovery.transport = httpx.MockTransport(fetch)
    scheduler = app.state.scheduler
    asyncio.run(scheduler.handlers["discovery"](lambda: None, scheduler))
    assert calls == ["/v1/boards/local-board/jobs"]


def test_discovery_outcomes_require_approved_strategy(tmp_path, monkeypatch):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        scheduler = app.state.scheduler
        discovery = app.state.job_discovery
        monkeypatch.setattr("backend.jobs._REFRESH_INTERVAL", 0)
        monkeypatch.setattr("backend.jobs._HOST_INTERVAL", 0)
        calls, reports = [], []

        def fetch(request):
            calls.append(request.url.host)
            return httpx.Response(200, json=[] if request.url.host == "api.lever.co"
                                  else {"jobs": [], "meta": {"total": 0}})

        discovery.transport = httpx.MockTransport(fetch)
        for board in ("one", "two", "three"):
            discovery.store.add_source(SourceInput(provider="greenhouse", board=board, company="Synthetic Employer",
                                                   permission_confirmed=True))
        discovery.store.add_source(SourceInput(provider="lever", board="four", company="Synthetic Employer",
                                               permission_confirmed=True))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TAILORING_TOKEN}) as client:
            _, career, _ = await seed_tailoring(client, template_id)

            def analytics(*args, **kwargs):
                reports.append(True)
                return {"strategy_evidence": [{"career_id": career["id"], "dimension": "source", "value": "lever"}]}

            monkeypatch.setattr(app.state.analytics, "report", analytics)
            assert (await client.put("/api/learning/settings", json={"revision": 0, "enabled": True})).is_success
            scope = {"career_id": career["id"], "setting": "discovery_strategy", "task": "discovery", "value": "outcome_assisted"}
            proposal = (await client.post("/api/learning/feedback", json=scope)).json()
            await scheduler.handlers["discovery"](lambda: None, scheduler)
            assert not reports
            with scheduler._db(write=True) as db:
                db.execute("DELETE FROM source_runs")
            with discovery.store._connection(write=True) as db:
                db.execute("UPDATE discovery_sources SET next_allowed=NULL")
            accepted = await client.post("/api/learning/approve", json={
                **scope, "token": proposal["choices"][0]["token"], "confirmed": True})
            assert accepted.is_success
            calls.clear()
            await scheduler.handlers["discovery"](lambda: None, scheduler)
            assert reports == [True] and calls[0] == "api.lever.co"

    asyncio.run(exercise())


def test_approved_deadline_strategy_prioritizes_preparation_without_rendering(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        scheduler = app.state.scheduler
        scheduler.now = lambda: instant("2027-01-21T04:00:00+00:00")
        config(scheduler, minimum_fit=0)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": "Bearer " + TAILORING_TOKEN}) as client:
            _, career, _ = await seed_tailoring(client, template_id)
            response = await client.post("/api/jobs/manual", json={
                "title": "Analyst", "company": "Synthetic deadline employer", "deadline": "2027-01-22T00:00:00Z",
            })
            assert response.is_success
            job = response.json()
            await client.post("/api/jobs/opportunities/bulk", json={"action": "shortlisted", "ids": [job["id"]]})
            assert (await client.put("/api/learning/settings", json={"revision": 0, "enabled": True})).is_success
            scope = {"career_id": career["id"], "setting": "preparation_strategy", "task": "preparation", "value": "deadline_first"}
            proposal = (await client.post("/api/learning/feedback", json=scope)).json()
            assert (await client.post("/api/learning/approve", json={
                **scope, "token": proposal["choices"][0]["token"], "confirmed": True,
            })).is_success
            order = []
            service = app.state.workflows.preparation
            original = service.prepare_text

            def record(target, guard):
                order.append(str(target.job_id))
                return original(target, guard)

            service.prepare_text = record
            result = await scheduler.handlers["preparation"](lambda: None, scheduler)
            assert result.count == 2 and order[0] == job["id"]
            drafts = (await client.get("/api/tailoring")).json()["drafts"]
            assert len(drafts) == 2
            for draft in drafts:
                detail = (await client.get(f"/api/tailoring/drafts/{draft['id']}")).json()
                assert detail["status"] == "pending" and detail["render"] is None

    asyncio.run(exercise())
