import asyncio
import os
import shutil

import httpx
import pytest

from backend import live_applications
import test_live_applications as fixture
from test_live_applications import HOST, LETTER, PDF, portal
from test_resume_tailoring import TOKEN, make_app, send


@pytest.mark.skipif(not shutil.which("chromium") or not os.environ.get("DISPLAY"), reason="Requires visible Chromium")
def test_batch_dispatch_isolates_outcomes_and_recovers_pending_work(tmp_path, monkeypatch, portal):
    records, receipt = portal

    async def exercise():
        app, _, _ = make_app(tmp_path)
        live = app.state.live_applications
        live.origins = {f"https://{HOST}"}
        live.daily_limit = 2
        stale_approvals = set()
        monkeypatch.setattr(live.applications, "browser_document", lambda application, version, kind:
                            ("outdated", None) if str(application) in stale_approvals
                            else ("approved", PDF if kind == "resume" else LETTER))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.get("/api/applications/batches")).status_code == 401
                client.headers["Authorization"] = "Bearer " + TOKEN
                await send(client, "/api/profile", {})
                await send(client, "/api/profile/sensitive", {
                    "personal": {"full_name": "Synthetic Batched Applicant"}, "confirmed_fields": ["personal.full_name"],
                }, method="PUT")
                batch = await send(client, "/api/applications/batches", expected=201)
                path = "/api/applications/batches/" + batch["id"]
                identifiers = {}

                async def register(suffix, url):
                    job = await send(client, "/api/jobs/manual", {"title": "Synthetic " + suffix, "application_url": url})
                    application = await send(client, "/api/applications", {"job_id": job["id"]})
                    identifiers[suffix] = application["id"]
                    return application

                async def review(app_id, url, version):
                    browser = f"/api/applications/{app_id}/browser"
                    cmd = {"expected_version": version, "expected_link": url, "permitted": True}
                    active = await send(client, browser, cmd, expected=202)
                    for _ in range(180):
                        view = await send(client, browser, method="GET")
                        if view["status"] not in ("starting", "inspecting"):
                            break
                        await asyncio.sleep(.1)
                    assert view["status"] == "preview", view
                    await send(client, browser + f"/{active['id']}/fill",
                               {key: value for key, value in cmd.items() if key != "permitted"})
                    result = await send(client, f"/api/applications/{app_id}/execution/review", cmd)
                    assert result["can_submit"]
                    await send(client, path + "/items", {"application_id": app_id, "review_id": result["review_id"]})
                    await send(client, browser + f"/{active['id']}", method="DELETE")

                for suffix in ("confirmed", "uncertain", "failed", "stale"):
                    url = f"https://{HOST}/jobs/{suffix}"
                    application = await register(suffix, url)
                    await review(application["id"], url, application["version"])
                manual_url = "https://jobs.lever.co/synthetic/manual"
                manual = await register("manual", manual_url)
                await send(client, path + "/items", {"application_id": manual["id"]})
                unused = await register("cancelled", "https://jobs.lever.co/synthetic/cancelled")
                await send(client, path + "/items", {"application_id": unused["id"]})
                await send(client, path + "/items/" + unused["id"], method="DELETE")
                manual_details = await send(client, path + "/items/" + manual["id"], method="GET")
                assert manual_details["application_link"] == manual_url
                assert manual_details["platform"] == "lever" and manual_details["coverage"] == "assisted"
                assert any(question["value"] == "Synthetic Batched Applicant" for question in manual_details["questions"])
                saved = await send(client, path, method="GET")
                selections = [{key: item[key] for key in ("application_id", "revision")}
                              for item in saved["items"] if item["status"] == "pending_review"]
                queue = await send(client, "/api/applications/batches", method="GET")
                assert queue["pending_reviews"] == [{"id": batch["id"], "count": 4}]
                await send(client, path + "/authorize", {"items": selections, "authorize": False}, expected=403)
                invalid = [*selections[:-1], {**selections[-1], "revision": 999}]
                await send(client, path + "/authorize", {"items": invalid, "authorize": True}, expected=409)
                unchanged = await send(client, path, method="GET")
                assert sum(item["status"] == "pending_review" for item in unchanged["items"]) == 4
                await send(client, path + "/authorize", {"items": selections[:1], "authorize": True})
                await send(client, path + "/authorize", {"items": selections[1:], "authorize": True})
                queue = await send(client, "/api/applications/batches", method="GET")
                assert queue["pending_reviews"] == []
                stale_approvals.add(identifiers["stale"])
                await send(client, "/api/workflows/emergency", {"engaged": True}, expected=204)
                await send(client, path + "/start", expected=403)
                assert records == []
                await send(client, "/api/workflows/emergency", {"engaged": False}, expected=204)
                await send(client, path + "/start")
                await app.state.application_batches.tasks[batch["id"]]
                first = await send(client, path, method="GET")
                assert first["status"] == "paused" and len(records) == 2
                queued = next(item for item in first["items"] if item["status"] == "queued")
                with live.applications._db(write=True) as db:
                    db.execute("UPDATE application_batches SET status='running' WHERE id=?", (batch["id"],))
                    db.execute("UPDATE application_batch_items SET status='running' WHERE batch_id=? AND application_id=?",
                               (batch["id"], queued["application_id"]))
                app.state.application_batches.recover()
                recovered = await send(client, path, method="GET")
                assert recovered["status"] == "paused" and len(records) == 2
                live.daily_limit = 5
                await send(client, path + "/start")
                await app.state.application_batches.tasks[batch["id"]]
                final = await send(client, path, method="GET")
                results = {item["application_id"]: item for item in final["items"]}
                assert {key: results[value]["status"] for key, value in identifiers.items()} == {
                    "confirmed": "submitted", "uncertain": "uncertain", "failed": "failed",
                    "stale": "manual_intervention", "manual": "manual_intervention", "cancelled": "cancelled",
                }
                assert results[identifiers["confirmed"]]["receipt"] == receipt
                assert {item[0] for item in records} == {"/jobs/confirmed", "/jobs/uncertain", "/jobs/failed"}
                await send(client, path + "/start", expected=409)
                await send(client, path + "/items", {"application_id": identifiers["uncertain"]}, expected=409)
                manual_endpoint = path + "/items/" + manual["id"] + "/manual-submission"
                confirmation = {"expected_version": manual["version"], "expected_link": manual_url}
                await send(client, manual_endpoint, {**confirmation, "confirmed": False}, expected=403)
                recorded = await send(client, manual_endpoint, {**confirmation, "confirmed": True})
                item = next(item for item in recorded["items"] if item["application_id"] == manual["id"])
                assert item["status"] == "submitted" and item["reason"] == "user_confirmed" and item["receipt"] is None
                assert len(records) == 3
                await send(client, path + "/items", {"application_id": manual["id"]}, expected=409)
                stale_approvals.clear()
                await review(identifiers["stale"], f"https://{HOST}/jobs/stale", 1)
                reopened = await send(client, path, method="GET")
                refreshed = next(item for item in reopened["items"] if item["application_id"] == identifiers["stale"])
                await send(client, path + "/authorize", {"authorize": True, "items": [
                    {"application_id": refreshed["application_id"], "revision": refreshed["revision"]},
                ]})
                await send(client, path + "/start")
                await app.state.application_batches.tasks[batch["id"]]
                assert [item[0] for item in records].count("/jobs/uncertain") == 1
                assert [item[0] for item in records].count("/jobs/stale") == 1
                assert len(records) == 4

                live.daily_limit = 10
                live.concurrency = 1
                emergency_batch = await send(client, "/api/applications/batches", expected=201)
                path = "/api/applications/batches/" + emergency_batch["id"]
                for suffix in ("stop-first", "stop-next"):
                    url = f"https://{HOST}/jobs/{suffix}"
                    application = await register(suffix, url)
                    await review(application["id"], url, application["version"])
                saved = await send(client, path, method="GET")
                await send(client, path + "/authorize", {"authorize": True, "items": [
                    {key: item[key] for key in ("application_id", "revision")} for item in saved["items"]
                ]})
                original_post = live_applications.post_portal

                def engage_after_first(url, *args):
                    result = original_post(url, *args)
                    if url.endswith("/stop-first"):
                        live.browser.supervisor.emergency(True)
                    return result

                monkeypatch.setattr(live_applications, "post_portal", engage_after_first)
                await send(client, path + "/start")
                await app.state.application_batches.tasks[emergency_batch["id"]]
                paused = await send(client, path, method="GET")
                assert paused["status"] == "paused"
                assert [item["status"] for item in paused["items"]] == ["submitted", "queued"]
                assert len(records) == 5 and records[-1][0] == "/jobs/stop-first"
                await send(client, "/api/workflows/emergency", {"engaged": False}, expected=204)
                await send(client, path + "/start")
                await app.state.application_batches.tasks[emergency_batch["id"]]
                assert len(records) == 6 and records[-1][0] == "/jobs/stop-next"
                assert b"Synthetic Batched Applicant" not in live.applications.path.read_bytes()

    asyncio.run(exercise())


@pytest.mark.skipif(not shutil.which("chromium") or not os.environ.get("DISPLAY"), reason="Requires visible Chromium")
def test_worker_fifth_job_captcha_does_not_block_remaining_nine(tmp_path, monkeypatch, portal):
    records, _ = portal
    monkeypatch.setenv("FRIDAY_WORKER_AUTOMATION", "1")
    monkeypatch.setattr("backend.main.machine_busy", lambda: False)

    async def exercise():
        app, _, _ = make_app(tmp_path)
        live = app.state.live_applications
        live.origins = {f"https://{HOST}"}
        live.daily_limit = 12
        monkeypatch.setattr(live.applications, "browser_document", lambda _, __, kind:
                            ("approved", PDF if kind == "resume" else LETTER))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 48100)), base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + TOKEN},
        ) as client:
            await send(client, "/api/profile", {})
            await send(client, "/api/profile/sensitive", {
                "personal": {"full_name": "Synthetic Worker Applicant"}, "confirmed_fields": ["personal.full_name"],
            }, method="PUT")
            batch = await send(client, "/api/applications/batches", expected=201)
            path = "/api/applications/batches/" + batch["id"]
            worker_paths = []
            for index in range(1, 11):
                url = f"https://{HOST}/jobs/worker-{index}"
                job = await send(client, "/api/jobs/manual", {"title": f"Synthetic job {index}", "application_url": url})
                application = await send(client, "/api/applications", {"job_id": job["id"]})
                worker_paths.append(f"/api/workflows/local-worker/browser/{job['id']}/{application['id']}")
                browser = f"/api/applications/{application['id']}/browser"
                target = {"expected_version": application["version"], "expected_link": url}
                command = {**target, "permitted": True}
                opened = await send(client, browser, command, expected=202)
                async with asyncio.timeout(20):
                    while (status := (await send(client, browser, method="GET"))["status"]) in ("starting", "inspecting"):
                        await asyncio.sleep(.05)
                assert status == "preview"
                await send(client, browser + f"/{opened['id']}/fill", target)
                reviewed = await send(client, f"/api/applications/{application['id']}/execution/review", command)
                await send(client, path + "/items", {"application_id": application["id"], "review_id": reviewed["review_id"]})
                if index != 10:
                    await send(client, browser + f"/{opened['id']}", method="DELETE")

            assert (await client.post(worker_paths[0], headers={"Origin": "https://remote.example"})).status_code == 403
            assert (await send(client, worker_paths[0]))["status"] == "needs_review"
            assert not records
            saved = await send(client, path, method="GET")
            await send(client, path + "/authorize", {"authorize": True, "items": [
                {key: item[key] for key in ("application_id", "revision")} for item in saved["items"]
            ]})
            monkeypatch.setattr(fixture, "get_form", lambda resource:
                                b'<main><div id="challenge-form">Verify that you are human</div></main>'
                                if resource == "/jobs/worker-5" else fixture.FORM)
            expected = ["succeeded"] * 10
            expected[4] = "captcha"
            for route, outcome in zip(worker_paths, expected):
                assert (await send(client, route))["status"] == "running"
                await app.state.application_batches.tasks[batch["id"]]
                assert (await send(client, route))["status"] == outcome
                assert (await send(client, route))["status"] == outcome
            assert [item[0] for item in records] == [f"/jobs/worker-{index}" for index in range(1, 11) if index != 5]
            assert live.browser.preview and not live.browser.preview[3].is_closed()
            assert (await send(client, path, method="GET"))["items"][4]["reason"] == "captcha"

    asyncio.run(exercise())
