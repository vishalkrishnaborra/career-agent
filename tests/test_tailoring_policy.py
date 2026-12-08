import asyncio
import io
import os

import httpx
import pytest
from pypdf import PdfReader

from backend.resume_compiler import pdf_text
from backend.tailoring_policy import starter_policy
from test_resume_tailoring import TOKEN, create, make_app, review, seed, send


MASTER = r"""\documentclass[10pt,letterpaper]{article}
\usepackage[T1]{fontenc}
\usepackage[default]{sourcesanspro}
\usepackage[letterpaper,margin=0.65in]{geometry}
\usepackage{xcolor}
\definecolor{ResumeInk}{HTML}{28425A}
\newcommand{\ResumeHeading}[1]{\par\vspace{2pt}\textcolor{ResumeInk}{\textsc{#1}}\par}
\newcommand{\InlineText}[1]{\textbf{#1}}
\setlength{\parindent}{0pt}
\setlength{\parskip}{2pt}
\pagestyle{empty}
\begin{document}
{\Large\InlineText{Synthetic Candidate}}\par
\textcolor{ResumeInk}{Work authorization: synthetic layout banner}\par
% FRIDAY:sections
% FRIDAY:section summary
Original summary for layout review.\par
% FRIDAY:section project
\ResumeHeading{Projects}
Analyzed synthetic samples with Python.\par
% FRIDAY:section skill
\ResumeHeading{Skills}
Python | Bash\par
% FRIDAY:end-sections
\end{document}
"""


def settings(**overrides):
    return starter_policy().model_dump() | overrides


async def save_policy(client, scope="global", expected=0, **overrides):
    return await send(client, "/api/tailoring/policies/" + scope, {
        "expected_version": expected, "config": settings(**overrides), "confirm": True,
    }, method="PUT")


async def import_master(client):
    master = await send(client, "/api/templates/masters", {"name": "Synthetic Source Sans master", "source": MASTER})
    selections = [
        {"key": key, "start": MASTER.index(value), "end": MASTER.index(value) + len(value)}
        for key, value in {
            "name": "Synthetic Candidate", "summary": "Original summary for layout review.",
            "project": "Analyzed synthetic samples with Python.", "skill": "Python | Bash",
        }.items()
    ]
    converted = await send(client, "/api/templates/convert", {"source": MASTER, "selections": selections})
    assert converted["inspection"]["status"] == "ready"
    snapshot = {"name": "Anonymized working layout", "page_limit": 2,
                "source": converted["source"], "values": converted["values"], "allow_reorder": True,
                "optional_sections": ["summary"], "master": {"id": master["id"], "version": 1}}
    await send(client, "/api/templates", {**snapshot, "source": snapshot["source"].replace("0.65in", "0.7in")}, expected=422)
    template = await send(client, "/api/templates", snapshot)
    await send(client, f"/api/templates/{template['id']}/lock", {"expected_version": 1, "locked": True}, method="PUT")
    return master, template


async def metric_entry(client, *, confirmed=True):
    return await send(client, "/api/knowledge", {
        "category": "project", "confirmed": confirmed, "data": {
            "name": "Synthetic analysis study", "summary": "Analyzed synthetic samples with Python.",
            "metrics": [{"dimension": "accuracy", "outcome": "Improved Python sample analysis",
                         "value": "12.50", "unit": "%", "measurement": "fewer classification errors",
                         "action": "checking synthetic inputs"}],
        },
    })


def test_policy_feedback_conflicts_and_independent_history(tmp_path):
    async def exercise():
        app, _, template_id = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            unauthorized = await client.get("/api/tailoring/policies/global")
            assert unauthorized.status_code == 401 and unauthorized.headers["cache-control"] == "no-store"
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            await send(client, "/api/templates/masters", {"name": "Blocked fixture",
                       "source": MASTER.replace("Synthetic Candidate", r"\input{/etc/passwd}")}, expected=422)
            _, career, _ = await seed(client, template_id)
            global_path = "/api/tailoring/policies/global"
            baseline = await send(client, global_path, method="GET")
            assert baseline["version"] == 0 and baseline["effective"] is None
            proposal = await send(client, global_path + "/feedback", {"action": "prefer_term", "term": "Synthetic policy note"})
            assert proposal["config"]["instructions"] == "prefer: Synthetic policy note"
            assert (await send(client, global_path, method="GET"))["version"] == 0
            await send(client, global_path, {"expected_version": 0, "config": settings(), "confirm": False}, method="PUT", expected=422)
            await send(client, global_path, {
                "expected_version": 0, "config": settings(instructions="prefer: Python\navoid: PYTHON"), "confirm": True,
            }, method="PUT", expected=422)
            first = await save_policy(client, instructions="note: Synthetic policy note")
            second = await save_policy(client, expected=1, summary="keep")
            assert first["version"] == 1 and second["version"] == 2
            await send(client, global_path, {"expected_version": 1, "config": settings(), "confirm": True}, method="PUT", expected=409)
            override = await save_policy(client, career["id"], max_pages=2)
            restored = await send(client, global_path + "/restore", {"expected_version": 2, "version": 1, "confirm": True})
            assert restored["version"] == 3 and restored["config"] == first["config"]
            career_policy = await send(client, "/api/tailoring/policies/" + career["id"], method="GET")
            assert career_policy["config"] == override["config"] and career_policy["effective"]["max_pages"] == 2
            assert b"Synthetic policy note" not in (tmp_path / "data/tailoring/tailoring.sqlite3").read_bytes()

    asyncio.run(exercise())


def test_policy_keeps_optimal_skills_and_varies_by_job(tmp_path):
    async def exercise():
        app, _, _ = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            _, template = await import_master(client)
            _, career, _ = await seed(client, template["id"])
            await send(client, "/api/knowledge", {"category": "skill", "data": {"name": "Bash"}, "confirmed": True})
            await save_policy(client)
            requirements = [{"required_skills": ["Python"], "preferred_skills": ["Bash"]},
                            {"required_skills": ["Bash"], "preferred_skills": ["Python"]}]
            after = []
            for index, requirement in enumerate(requirements):
                job = await send(client, "/api/jobs/manual", {"title": f"Synthetic listing {index}", "company": "Synthetic Employer",
                                                             "requirements": requirement})
                await send(client, "/api/jobs/opportunities/bulk", {"action": "shortlisted", "ids": [job["id"]]})
                result = await create(client, job, career)
                skill = next(item for item in result["changes"] if item["slot"] == "skill")
                after.append(skill["after"])
                assert len(skill["evidence"]) == 2 and not skill["unsupported"]
            assert after == ["Python | Bash", "Bash | Python"]

    asyncio.run(exercise())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_adaptive_master_pdf_and_application_staleness(tmp_path):
    async def exercise():
        app, template_store, _ = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            master, template = await import_master(client)
            job, career, _ = await seed(client, template["id"])
            await send(client, "/api/knowledge", {"category": "skill", "data": {"name": "Bash"}, "confirmed": True})
            await metric_entry(client, confirmed=False)
            await save_policy(client)
            draft = await create(client, job, career)
            base = "/api/tailoring/drafts/" + draft["id"]
            plain = {item["slot"]: item for item in draft["changes"]}
            assert "12.50" not in plain["project"]["after"]
            assert any(len(row["questions"]) == 7 for row in draft["metric_questions"])
            metric = next(item for item in await send(client, "/api/knowledge", method="GET")
                          if item["data"].get("name") == "Synthetic analysis study")
            await send(client, "/api/knowledge/" + metric["entry_id"], {
                "category": "project", "data": metric["data"], "confirmed": True,
            }, method="PATCH")
            regenerated = await send(client, base + "/regenerate", {"expected_version": 1})
            changes = {item["slot"]: item for item in regenerated["changes"]}
            assert regenerated["layout"]["after"] == ["skill", "project"]
            assert not regenerated["unsupported_slots"]
            assert changes["project"]["evidence"][0]["field"] == "metric:accuracy"
            assert "12.50%" in changes["project"]["after"] and "classification errors" in changes["project"]["after"]
            assert len(changes["project"]["after"].split()) <= 25
            assert "SQL" not in " ".join(row["after"] for row in changes.values())
            await review(client, regenerated)
            output = await send(client, base + "/render", {"expected_version": 2})
            assert output["render"]["page_limit"] == output["render"]["pages"] == 1
            assert not output["policy_issues"]
            render_id = output["render"]["id"]
            original = await client.get(base + "/comparison-pdf?version=2&original=true")
            result = await client.get(base + "/comparison-pdf?version=2")
            assert original.is_success and result.is_success, (original.text if not original.is_success else result.text)
            first, after = (PdfReader(io.BytesIO(response.content)).pages[0] for response in (original, result))
            for page in (first, after):
                assert (page.mediabox.width, page.mediabox.height) == (612, 792)
                assert b" rg" in page.get_contents().get_data()
                assert all("SourceSansPro" in str(font.get_object()["/BaseFont"])
                           for font in page["/Resources"]["/Font"].values())
                assert not page.images
            assert "Python | Bash" in pdf_text(original.content)
            assert "Work authorization: synthetic layout banner" in pdf_text(result.content)
            assert "12.50%" in pdf_text(result.content) and "Original summary" not in pdf_text(result.content)
            assert "0.65in" in (await send(client, base + "/preview?version=2", method="GET"))["source"]
            await send(client, base + "/render/approve", {"expected_version": 2, "render_id": render_id})
            application = await send(client, "/api/applications", {"job_id": job["id"], "career_id": career["id"]})
            path = "/api/applications/" + application["id"]
            linked = await send(client, path + "/documents", {"expected_version": 1, "resume": {
                "draft_id": draft["id"], "version": 2, "render_id": render_id,
            }}, method="PUT")
            assert linked["documents"]["resume"]["status"] == "approved"
            await save_policy(client, expected=1, entry_words=20)
            flagged = await send(client, path, method="GET")
            assert flagged["documents"]["resume"]["scope"] == linked["documents"]["resume"]["scope"]
            assert flagged["documents"]["resume"]["status"] == "outdated" and "resume_outdated" in flagged["concerns"]
            exact = f"/api/tailoring/approved-documents/{job['id']}/{draft['id']}/2/{render_id}"
            assert (await client.get(exact)).status_code == 409
            await send(client, "/api/templates/masters/" + master["id"], {
                "expected_version": 1, "name": master["name"], "source": MASTER.replace("0.65in", "0.7in"),
            }, method="PUT")
            assert "The selected template or master resume changed." in (await send(client, base, method="GET"))["stale_reasons"]
            assert template_store.master(master["id"], 1)["source"] == MASTER
            assert b"synthetic layout banner" not in template_store.path.read_bytes()

    asyncio.run(exercise())
