import asyncio
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from backend.briefings import Preferences, periods
from backend.job_models import SourceInput
from test_gmail import TOKEN
from test_outreach import application, seed

BASE = "/api/briefings"


def ts(value):
    return datetime.fromisoformat(value).timestamp()


def test_report_periods_local_day_dst_and_missed_delivery():
    zone = ZoneInfo("America/New_York")
    prefs = Preferences(daily_minute=480, weekly_day=0, weekly_minute=480)
    at = ts("2027-03-15T12:15:00+00:00")
    daily, weekly = list(periods(at, prefs, zone))
    assert daily[1] == weekly[1] == "2027-03-15"
    assert daily[3] - daily[2] == 23 * 3600
    assert weekly[3] - weekly[2] == 167 * 3600
    before = list(periods(at - 1800, prefs, zone))
    assert before[0][1] == "2027-03-14" and before[1][1] == "2027-03-08"
    assert list(periods(at, Preferences(daily_minute=None, weekly_minute=None), zone)) == []


async def discover(app):
    discovery = app.state.job_discovery
    source = discovery.store.add_source(SourceInput(provider="greenhouse", board="synthetic", company="Synthetic Employer",
                                                    permission_confirmed=True))
    discovery.transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"jobs": [
        {"id": 100, "internal_job_id": 100, "title": "Python role", "absolute_url": "https://example.org/jobs/100",
         "location": {"name": "India"}},
        {"id": 200, "internal_job_id": 200, "title": "Older Python role", "absolute_url": "https://example.org/jobs/200",
         "location": {"name": "India"}},
    ]}))
    assert (await discovery.refresh(source.id)).added == 2
    with discovery.store._connection(write=True) as db:
        for id_, date in [("100", "2027-03-14T13:00:00+00:00"), ("200", "2027-02-20T13:00:00+00:00")]:
            db.execute("UPDATE job_observations SET first_seen=? WHERE external_id=?", (ts(date), id_))


def test_opening_briefing_persists_cursor_and_uses_confirmed_local_name(tmp_path):
    async def exercise():
        app = seed(tmp_path)
        await discover(app)
        at = [ts("2027-03-15T12:15:00+00:00")]
        app.state.scheduler.now = lambda: at[0]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            assert (await client.get(BASE)).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            assert (await client.put("/api/profile/sensitive", json={
                "personal": {"preferred_name": "Synthetic Name"}, "confirmed_fields": ["personal.preferred_name"],
            })).is_success
            prefs = (await client.get(BASE)).json()
            assert (await client.put(BASE + "/preferences", json={**prefs["preferences"], "revision": 0, "minimum_fit": 0})).is_success
            first = {"id": str(uuid4()), "timezone": "Asia/Kolkata"}
            reply = await client.post(BASE + "/open", json=first)
            assert reply.headers["cache-control"] == "no-store"
            opening = reply.json()
            assert opening["greeting"] == "Good afternoon, Synthetic Name"
            assert opening["since"] is None and opening["total"] == 1 and opening["jobs"][0]["title"] == "Python role"
            at[0] += 3600
            assert (await client.post(BASE + "/open", json=first)).json()["total"] == 1
            next_visit = (await client.post(BASE + "/open", json={**first, "id": str(uuid4())})).json()
            assert next_visit["total"] == 0 and next_visit["since"] == opening["through"]
            assert next_visit["greeting"] == "Good evening, Synthetic Name"
            assert b"Synthetic Name" not in app.state.scheduler.path.read_bytes()
    asyncio.run(exercise())


def test_home_briefing_is_protected_and_does_not_advance_visit(tmp_path):
    async def exercise():
        app = seed(tmp_path)
        await discover(app)
        app.state.scheduler.now = lambda: ts("2027-03-14T23:00:00+00:00")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            assert (await client.get(BASE + "/home")).status_code == 401
            client.headers["Authorization"] = "Bearer " + TOKEN
            reply = await client.get(BASE + "/home", params={"timezone": "America/New_York"})
            assert reply.headers["cache-control"] == "no-store"
            assert reply.json()["discovered"] == 1
            assert reply.json()["greeting"] == "Good evening"
            tomorrow = await client.get(BASE + "/home", params={"timezone": "Asia/Kolkata"})
            assert tomorrow.json()["discovered"] == 0
            alias = await client.get(BASE + "/home", params={"timezone": "Asia/Calcutta"})
            assert alias.json() == tomorrow.json()
            opening = await client.post(BASE + "/open", json={"id": str(uuid4()), "timezone": "Asia/Kolkata"})
            assert opening.json()["since"] is None
    asyncio.run(exercise())


def test_notifications_reports_dedup_and_persistence(tmp_path):
    async def exercise():
        app = seed(tmp_path)
        await discover(app)
        at = [ts("2027-03-15T12:15:00+00:00")]
        worker = app.state.scheduler
        worker.now = lambda: at[0]
        application_id = application(app)
        apps = app.state.interviews.apps
        with apps._db(write=True) as db:
            db.execute("UPDATE applications SET created='2027-03-14T12:00:00+00:00' WHERE id=?", (application_id,))
            db.execute("""INSERT INTO application_executions(application_id,status,updated)
                VALUES (?,'uncertain','2027-03-14T14:00:00+00:00')""", (application_id,))
        app.state.communications._record("synthetic-inbox-message", {
            "kind": "offer", "subject": "Private synthetic offer title", "received": "2027-03-14T10:00:00+00:00",
            "candidates": [application_id], "application_id": application_id, "dates": [], "action": None, "decision": "confirmed",
        })
        with apps._db(write=True) as db:
            db.execute("INSERT INTO recruitment_replies VALUES (?,?,?)",
                       ("synthetic-inbox-message", application_id, "2027-03-14T10:00:00+00:00"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local",
                                     headers={"Authorization": "Bearer " + TOKEN}) as client:
            assert (await client.post("/api/communications/interviews", json={
                "application_id": application_id, "kind": "interview", "title": "Confidential synthetic interview",
                "start": "2027-03-16T11:00", "end": "2027-03-16T12:00", "timezone": "Asia/Kolkata",
            })).status_code == 201
            original = (await client.get(BASE)).json()
            prefs = {**original["preferences"], "revision": original["revision"], "timezone": "America/New_York",
                     "minimum_fit": 0, "quiet_start": 0, "quiet_end": 9 * 60}
            assert (await client.put(BASE + "/preferences", json=prefs)).is_success
            assert not (await client.post(BASE + "/refresh")).json()["items"]  # 08:15 local
            at[0] += 3600
            view = (await client.post(BASE + "/refresh")).json()
            items = {item["kind"]: item for item in view["items"]}
            assert set(items) == {"intervention", "daily", "weekly", "reply", "strong_match", "interview"}
            assert len(view["items"]) == len(items)
            assert items["intervention"]["detail"]["count"] == 1 and items["reply"]["priority"] == 3
            report = items["daily"]["detail"]
            assert report["discovered"] == report["applications_created"] == report["interventions"] == 1
            assert report["recorded_submissions"] == 0 and report["outcomes"] == {"offer": 1}
            assert report["upcoming_by_kind"] == {"interview": 1}
            assert any(row["link"] == "#applications" for row in report["recommendations"])
            assert items["weekly"]["detail"]["applications_created"] == 1
            analytics = items["weekly"]["detail"]["analytics"]
            assert analytics["funnel"]["offered"] == 1 and analytics["metrics"]["submitted"] == 0
            assert "Private synthetic offer title" not in str(analytics)
            assert items["weekly"]["detail"]["guidance"] == {"profiles_reviewed": 0, "profiles_with_priority_gaps": 0}
            assert items["weekly"]["detail"]["career_reviews"] == {"reviews": 0}
            alert = BASE + "/notifications/" + items["reply"]["id"]
            assert (await client.post(alert, json={"action": "read"})).is_success
            assert (await client.post(alert, json={"action": "unread"})).is_success
            assert (await client.post(alert, json={"action": "dismiss"})).is_success
            assert (await client.post(BASE + "/refresh")).json()["unread"] == 5
            storage = worker.path.read_bytes()
            assert b"Private synthetic offer title" not in storage and b"Confidential synthetic interview" not in storage
            assert (await client.put(BASE + "/preferences", json=prefs)).status_code == 409

        from backend.main import create_app
        replacement = create_app(profile_store=app.state.profile_store, local_auth_token=TOKEN)
        replacement.state.scheduler.now = lambda: at[0] + 2 * 86400
        await replacement.state.briefings.refresh(lambda: None, replacement.state.scheduler)
        inbox = replacement.state.briefings.inbox()
        daily = [item for item in inbox["items"] if item["kind"] == "daily"]
        assert len(daily) == 2 and inbox["unread"] == 6  # One catch-up report rather than two backfilled deliveries.
        assert all(item["kind"] != "reply" for item in inbox["items"])
    asyncio.run(exercise())
