import asyncio
import json
import os
import shutil

import httpx
import pytest
from lxml import html

from backend import live_applications as live
from backend.browser_compatibility import normalize_controls, require_native_policy
from backend.browser_inspection import InspectionBlocked
from test_resume_tailoring import TOKEN, make_app, seed, send
import test_live_applications as fixture
from test_live_applications import HOST, PDF, portal

ORIGIN = f"https://{HOST}"
PAGE = f"{ORIGIN}/ordinary"
ACTION = f"{ORIGIN}/submit-ordinary"
CONFIRMATION = "Your application was received."
NATIVE = """<form action="/submit-ordinary" method="post" enctype="multipart/form-data">
  <div role="tablist"><button type="button" role="tab" aria-controls="identity">Details</button>
  <button type="button" role="tab" aria-controls="documents">Attachments</button></div>
  <section id="identity" role="tabpanel">
    <label>Full name<input name="applicant" required></label>
    <label>Degree<select name="education" required><option value="bsc">Bachelor</option></select></label>
  </section>
  <section id="documents" role="tabpanel" hidden>
    <label>Resume/CV<input type="file" name="resume" required></label>
    <button type="submit">Send application</button>
  </section>
</form>"""
DYNAMIC = ("<main id='content'></main><script>document.getElementById('content').innerHTML=" + json.dumps(NATIVE)
           + ";fetch('/browser-beacon',{method:'POST',body:'test'}).catch(()=>{})</script>").encode()
CUSTOM = NATIVE.replace('<label>Degree<select name="education" required><option value="bsc">Bachelor</option></select></label>',
                        '<div role="combobox" aria-label="Degree" aria-controls="degrees" aria-required="true"></div>'
                        '<div role="listbox" id="degrees" hidden><div role="option">Bachelor</div></div>').encode()


@pytest.mark.skipif(not shutil.which("chromium") or not os.environ.get("DISPLAY"), reason="Requires visible Chromium")
def test_dynamic_native_batch_uses_exact_multipart_and_separate_authorization(tmp_path, monkeypatch, portal):
    records, _ = portal
    monkeypatch.setenv("FRIDAY_BROWSER_DISCOVERY_ORIGINS", ORIGIN)
    monkeypatch.setenv("FRIDAY_NATIVE_APPLICATIONS", json.dumps({
        PAGE: {"action": ACTION, "confirmation_id": "confirmation", "confirmation_text": CONFIRMATION},
    }))
    monkeypatch.setattr(fixture, "get_form", lambda path: CUSTOM if path == "/custom" else DYNAMIC)
    monkeypatch.setattr(fixture, "native_response", lambda path: (
        200, "text/html", f'<h1 id="confirmation">{CONFIRMATION}</h1>'.encode()) if path == "/submit-ordinary" else None)

    async def exercise():
        app, _, template_id = make_app(tmp_path)
        service = app.state.live_applications
        monkeypatch.setattr(service.applications, "browser_document", lambda *args: ("approved", PDF))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                         headers={"Authorization": "Bearer " + TOKEN}) as client:
                await seed(client, template_id)
                await send(client, "/api/profile/sensitive", {"personal": {"full_name": "Synthetic Browser Applicant"},
                           "confirmed_fields": ["personal.full_name"]}, method="PUT")
                job = await send(client, "/api/jobs/manual", {"title": "Synthetic ordinary portal", "application_url": PAGE})
                record = await send(client, "/api/applications", {"job_id": job["id"]})
                path = f"/api/applications/{record['id']}"
                command = {"expected_version": record["version"], "expected_link": PAGE}
                run = await send(client, path + "/browser", {**command, "permitted": True, "dynamic": True}, expected=202)
                for _ in range(180):
                    view = await send(client, path + "/browser", method="GET")
                    if view["status"] not in ("starting", "inspecting"):
                        break
                    await asyncio.sleep(.1)
                assert view["status"] == "preview", view
                filled = await send(client, path + f"/browser/{run['id']}/fill", command)
                assert filled["report"]["step_count"] == 2 and filled["report"]["completion"]["filled"] == 3
                review = await send(client, path + "/execution/review", {**command, "permitted": True})
                assert review["can_submit"] and review["requires_transfer"] and review["destination"] == ACTION
                assert records == []
                await send(client, path + "/execution", {**command, "review_id": review["review_id"], "authorize": True},
                           expected=403)
                batch = await send(client, "/api/applications/batches")
                batch_path = f"/api/applications/batches/{batch['id']}"
                saved = await send(client, batch_path + "/items", {"application_id": record["id"], "review_id": review["review_id"]})
                revision = saved["items"][0]["revision"]
                approve = {"items": [{"application_id": record["id"], "revision": revision}], "authorize": True}
                await send(client, batch_path + "/authorize", approve, expected=403)
                await send(client, batch_path + "/authorize", {**approve, "transfer": True})
                await send(client, path + f"/browser/{run['id']}", method="DELETE")
                await send(client, batch_path + "/start")
                await app.state.application_batches.tasks[batch["id"]]
                finished = await send(client, batch_path, method="GET")
                assert finished["items"][0]["status"] == "submitted", finished
                assert len(records) == 1 and records[0][0] == "/submit-ordinary"
                received = {part.get_param("name", header="Content-Disposition"): part.get_payload(decode=True)
                            for part in records[0][2].iter_parts()}
                assert received == {"applicant": b"Synthetic Browser Applicant", "education": b"bsc", "resume": PDF}
                assert b"Synthetic Browser Applicant" not in service.applications.path.read_bytes()
                await send(client, batch_path + "/start", expected=409)
                custom_url = ORIGIN + "/custom"
                custom_job = await send(client, "/api/jobs/manual", {"title": "Synthetic widget", "application_url": custom_url})
                custom_app = await send(client, "/api/applications", {"job_id": custom_job["id"]})
                custom_path = f"/api/applications/{custom_app['id']}"
                custom_command = {"expected_version": custom_app["version"], "expected_link": custom_url}
                new_run = await send(client, custom_path + "/browser", {**custom_command, "permitted": True}, expected=202)
                for _ in range(180):
                    view = await send(client, custom_path + "/browser", method="GET")
                    if view["status"] not in ("starting", "inspecting"):
                        break
                    await asyncio.sleep(.1)
                assert view["status"] == "preview", view
                filled_custom = await send(client, custom_path + f"/browser/{new_run['id']}/fill", custom_command)
                assert next(field for field in filled_custom["report"]["fields"] if field["label"] == "Degree")["fill_status"] == "filled"
                assert (await send(client, custom_path + "/execution/review",
                                   {**custom_command, "permitted": True}))["status"] == "manual_intervention"
                assert len(records) == 1

    asyncio.run(exercise())


def test_native_guards_and_custom_control_snapshot():
    source = b"""<form><div role="combobox" aria-label="Degree" aria-controls="choices"></div>
    <div role="listbox" id="choices" hidden><div role="option">Bachelor</div>
    <div role="option" aria-disabled="true">Unknown</div></div></form>"""
    root = html.document_fromstring(source)
    normalize_controls(root)
    assert root.xpath("//select[@aria-label='Degree']/option/text()") == ["Bachelor"]
    assert len(root.xpath("//select")) == 1
    rule = live.NativeRule(action=ACTION, confirmation_id="confirmation", confirmation_text=CONFIRMATION)
    assert live.native_outcome((200, "text/html", b"<h1>Thank you</h1>"), rule) == ("uncertain", None)
    assert live.native_outcome((200, "text/html", f'<section hidden><p id="confirmation">{CONFIRMATION}</p></section>'.encode()),
                               rule) == ("uncertain", None)
    with pytest.raises(InspectionBlocked):
        require_native_policy(NATIVE.encode(), ["form-action 'none'"], PAGE, ACTION)
    with pytest.raises(InspectionBlocked):
        live.portal_fields(NATIVE.replace("/submit-ordinary", "https://elsewhere.example/").encode(), PAGE, rule)
    with pytest.raises(InspectionBlocked):
        live.portal_fields(NATIVE.replace("</form>", '<input type="hidden" name="csrf" value="test"></form>').encode(), PAGE, rule)
