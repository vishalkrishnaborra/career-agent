import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx

from backend.application_analytics import Listing, recommendations, strategy_evidence
from test_resume_tailoring import TOKEN, make_app, seed, send


def test_analytics_cohort_activity_deduplication_and_scope(tmp_path):
    async def exercise():
        app, _, template = make_app(tmp_path)
        apps = app.state.workflows.applications
        transport = httpx.ASGITransport(app=app)
        query = {"start": "2026-01-01", "end": "2026-01-31", "group": "region"}
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/analytics", json=query)
            assert response.status_code == 401 and response.headers["cache-control"] == "no-store"
            client.headers["Authorization"] = "Bearer " + TOKEN
            first, career, _ = await seed(client, template)
            other = await send(client, "/api/tailoring/careers", {"name": "Other profile"})
            for index, profile in enumerate([career, career, other, career]):
                job = first if index == 0 else await send(client, "/api/jobs/manual", {
                    "title": f"Synthetic Role {index}", "company": "Synthetic Employer", "locations": ["London"]})
                record = await send(client, "/api/applications", {"job_id": job["id"], "career_id": profile["id"]})
                with apps._db(write=True) as db:
                    db.execute("UPDATE applications SET prepared=? WHERE id=?",
                               ("2026-01-02T00:00:00+00:00", record["id"]))
                    db.execute("INSERT INTO application_executions(application_id,status,updated) VALUES (?,?,?)",
                               (record["id"], "uncertain" if index == 3 else "submitted", "2026-01-03T00:00:00+00:00"))
                    for key, kind, decision, when in [
                        ("ack", "acknowledged", "automatic", "2026-01-04"),
                        ("pre", "recruiter", "confirmed", "2026-01-01"),
                        ("interview", "interview", "confirmed" if index in {0, 3} else "pending", "2026-02-03"),
                        ("repeat", "interview", "automatic" if index == 0 else "pending", "2026-02-04"),
                        ("reject", "rejected", "confirmed" if index == 1 else "pending", "2026-01-05"),
                    ]:
                        db.execute("INSERT INTO recruitment_mail(id,received,application_id,kind,decision) VALUES (?,?,?,?,?)",
                                   (f"{index}-{key}", when + "T00:00:00+00:00", record["id"], kind, decision))
                if index == 0:
                    await send(client, f"/api/applications/{record['id']}", {"expected_version": record["version"],
                               "career_id": career["id"]}, method="PUT")
            report = await send(client, "/api/analytics", query)
            assert report["funnel"]["prepared"] == 4 and report["funnel"]["submitted"] == 3
            assert report["funnel"]["acknowledged"] == 4 and report["funnel"]["interviewed"] == 0
            assert report["outcomes_without_submission_timing"] == 1
            metrics = report["metrics"]
            assert metrics["responded"] == 2 and metrics["interviewed"] == 1 and metrics["pending"] == 2
            assert metrics["median_response_days"] == 16.5 and metrics["rejected_without_offer"] == 1
            assert metrics["response_rate"] == 2 / 3 and metrics["interview_rate"] == 1 / 3
            assert metrics["offered"] == 0
            assert sum(week["submitted"] for week in report["trend"]) == 3
            scoped = await send(client, "/api/analytics", {**query, "career_id": other["id"]})
            assert scoped["metrics"]["submitted"] == scoped["metrics"]["pending"] == 1
            assert scoped["metrics"]["responded"] == 0
            assert scoped["groups"][0]["label"] == "London"
            assert scoped["options"]["career"] == {other["id"]: "Other profile"}
            february = await send(client, "/api/analytics", {"start": "2026-02-01", "end": "2026-02-28"})
            assert february["funnel"]["interviewed"] == 2 and february["metrics"]["submitted"] == 0
            unknown = await send(client, "/api/analytics", {**query, "filters": {"resume": ""}})
            assert unknown["metrics"]["submitted"] == 3
            await send(client, "/api/analytics", {**query, "career_id": str(uuid4())}, expected=404)
            invalid = await send(client, "/api/analytics", {**query, "filters": {"region": "private" * 1000}}, expected=422)
            assert "private" not in invalid["detail"]
    asyncio.run(exercise())


def test_recommendations_need_mature_samples_and_separation():
    totals = {"submitted": 0, "no_response": 0}

    def group(key, count, interviews):
        return {"key": key, "label": key, "mature": count, "interview_within_30_days": interviews}

    assert not recommendations(totals, [group("A", 9, 9), group("B", 20, 0)], 0)
    assert not recommendations(totals, [group("A", 10, 6), group("B", 10, 3)], 0)
    assert not recommendations(totals, [group("", 20, 20), group("B", 20, 0)], 0)
    findings = recommendations(totals, [group("A", 20, 20), group("B", 20, 0)], 0)
    assert len(findings) == 2 and all("association" in item["evidence"] for item in findings)
    assert all(item["link"] == "#adaptive-learning" for item in findings)


def test_strategy_cohorts_require_maturity_observation_and_same_profile():
    now = datetime(2026, 12, 12, tzinfo=UTC)
    start = now - timedelta(days=90)

    def cohort(career, source, strategy, *, count=20, wins=0, coverage=True, age=40):
        submitted = now - timedelta(days=age)
        return [
            Listing(dimensions={"career": career, "source": source, "strategy": strategy,
                                "resume": f"{strategy or source} / v1"},
                    events={"submitted": submitted}, submission_events=(
                        {"interviewed": submitted + timedelta(days=4)} if index < wins else
                        {"rejected": submitted + timedelta(days=4)} if coverage else {}
                    ))
            for index in range(count)
        ]

    stronger = cohort("A", "lever", "local review", wins=20)
    weaker = cohort("A", "greenhouse", "deterministic")
    untracked = cohort("A", "ashby", "unknown", coverage=False)
    short = cohort("A", "github", None, count=9)
    recent = cohort("A", "smartrecruiters", None, age=5, wins=20)
    other = cohort("B", "greenhouse", "deterministic", wins=20)
    assert not strategy_evidence(stronger + untracked + short + recent + other, start, now, now)
    result = strategy_evidence(stronger + weaker + untracked + short + recent + other, start, now, now)
    assert {(item["dimension"], item["value"]) for item in result} == {
        ("source", "lever"), ("strategy", "local review"),
    }
    assert all(item["career_id"] == "A" and item["sample"] == item["peer_sample"] == 20 for item in result)
    assert all(item["interviews"] == 20 and item["peer_interviews"] == 0 for item in result)
    assert all(item["resume_versions"] == ["local review / v1"] for item in result)
