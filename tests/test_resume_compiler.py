import asyncio
import io
import os
import subprocess
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, TextStringObject

from backend import resume_compiler, resume_tailoring
from backend.jobs import JobStore
from backend.resume_templates import Conversion, Presentation, Snapshot, TemplateError, _convert, compose_snapshot
from backend.template_latex import fixed_frame_ranges
from test_resume_templates import SYNTHETIC_MASTER
from test_resume_tailoring import TOKEN, create, make_app, review, seed, send


def sample_pdf(pages=1, *, active=False, text=""):
    stream = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    if text:
        page = writer.pages[0]
        font = DictionaryObject({NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        contents = DecodedStreamObject()
        safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        contents.set_data(f"BT /F1 10 Tf 30 700 Td ({safe_text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = contents
    if active:
        writer.root_object[NameObject("/Names")] = DictionaryObject({
            NameObject("/JavaScript"): DictionaryObject(),
        })
    writer.add_metadata({"/Title": "Synthetic render fixture"})
    writer.write(stream)
    return stream.getvalue()


def test_compiler_fails_closed_and_requires_offline_sandbox(monkeypatch):
    monkeypatch.setattr(resume_compiler.shutil, "which", lambda _: None)
    with pytest.raises(TemplateError, match="requires a local"):
        resume_compiler.compile_latex(b"synthetic")

    monkeypatch.setattr(resume_compiler.shutil, "which", lambda _: "docker")
    calls = []

    def run(args, **options):
        calls.append(args)
        assert options["timeout"] <= 25
        if "run" in args:
            assert {"--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                    "--user=65534:65534", "--security-opt=no-new-privileges",
                    "--pids-limit=16", "--memory=256m", "--log-driver=none"} <= set(args)
            assert not {"--privileged", "--mount", "-v"}.intersection(args)
            assert options["input"] == b"synthetic"
            raise subprocess.TimeoutExpired(args, options["timeout"])
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(resume_compiler.subprocess, "run", run)
    with pytest.raises(TemplateError, match="timed out"):
        resume_compiler.compile_latex(b"synthetic")
    assert calls[1][-3:] == ["rm", "-f", calls[0][calls[0].index("--name") + 1]]


def test_pdf_validation_rejects_invalid_and_active_documents():
    assert resume_compiler.validate_pdf(sample_pdf(3)) == 3
    with pytest.raises(TemplateError, match="could not be validated"):
        resume_compiler.validate_pdf(sample_pdf(active=True))
    with pytest.raises(TemplateError, match="invalid"):
        resume_compiler.validate_pdf(b"invalid")
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.root_object[NameObject("/OpenAction")] = TextStringObject("synthetic open action")
    data = io.BytesIO()
    writer.write(data)
    with pytest.raises(TemplateError, match="could not be validated"):
        resume_compiler.validate_pdf(data.getvalue())
    view = DictionaryObject({NameObject("/S"): NameObject("/GoTo"),
                             NameObject("/D"): ArrayObject([writer.pages[0].indirect_reference, NameObject("/Fit")])})
    writer.root_object[NameObject("/OpenAction")] = view
    data = io.BytesIO()
    writer.write(data)
    assert resume_compiler.validate_pdf(data.getvalue()) == 1
    view[NameObject("/Next")] = DictionaryObject({NameObject("/S"): NameObject("/Launch")})
    data = io.BytesIO()
    writer.write(data)
    with pytest.raises(TemplateError, match="could not be validated"):
        resume_compiler.validate_pdf(data.getvalue())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_real_auto_converted_master_keeps_fixed_frame_and_rejects_editable_overflow():
    conversion = _convert(Conversion(source=SYNTHETIC_MASTER, auto_content=True))
    snapshot = Snapshot(name="Synthetic source", source=conversion.source, values=conversion.values)
    composed = compose_snapshot(snapshot, Presentation(values=conversion.values))
    frames = fixed_frame_ranges(composed, SYNTHETIC_MASTER)
    assert composed == SYNTHETIC_MASTER and len(frames) == 1
    pdf = resume_compiler.compile_latex(composed.encode(), fixed_frames=frames)
    assert resume_compiler.validate_pdf(pdf) == 1
    assert "Fictional authorization banner" in resume_compiler.pdf_text(pdf)
    assert not fixed_frame_ranges(composed.replace("Fictional authorization banner", "Different frame"), SYNTHETIC_MASTER)
    overflow = composed.replace(r"Julia\par", r"\mbox{" + "Excess" * 200 + r"}\par")
    with pytest.raises(TemplateError, match="Text exceeds a LaTeX box"):
        resume_compiler.compile_latex(overflow.encode(), fixed_frames=fixed_frame_ranges(overflow, SYNTHETIC_MASTER))


def test_render_version_approval_encryption_and_page_limit(tmp_path, monkeypatch):
    async def exercise():
        app, template_store, template_id = make_app(tmp_path)
        rendered_pdf = sample_pdf(3)

        def compiler(source):
            assert b"\\usepackage[margin=1in]{geometry}" in source
            assert b"Synthetic Candidate" in source
            assert b"invent a" not in source
            return rendered_pdf

        monkeypatch.setattr(resume_tailoring, "compile_latex", compiler)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            unauthorized = await client.post(f"/api/tailoring/drafts/{uuid4()}/render", json={"expected_version": 1})
            assert unauthorized.status_code == 401 and unauthorized.headers["cache-control"] == "no-store"
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            job, career, _ = await seed(client, template_id)
            draft = await create(client, job, career)
            await review(client, draft)
            base = "/api/tailoring/drafts/" + draft["id"]

            async def compile_version(version=1):
                return (await send(client, base + "/render", {"expected_version": version}))["render"]

            async def approve(output, expected=None):
                return await send(client, base + "/render/approve",
                                  {"expected_version": 1, "render_id": output["id"]}, expected=expected)

            oversized = await compile_version()
            assert oversized["pages"] == 3 and oversized["page_limit"] == 2
            await approve(oversized, expected=409)
            rendered_pdf = sample_pdf()
            blank = await compile_version()
            assert not blank["checks"]["text_extractable"]
            await approve(blank, expected=409)
            rendered_pdf = sample_pdf(text=" ".join(item["after"] for item in draft["changes"]))
            valid = await compile_version()
            await approve(oversized, expected=409)
            assert (await approve(valid))["render"]["approved"]
            for kind in ("pdf", "tex"):
                response = await client.get(f"{base}/renders/{valid['id']}/{kind}?version=1")
                assert response.status_code == 200
                assert response.headers["cache-control"] == "no-store"
                assert response.headers["content-disposition"] == f'attachment; filename="resume-v1.{kind}"'
                assert response.content == rendered_pdf if kind == "pdf" else b"Synthetic Candidate" in response.content

            replacement = await compile_version()
            assert replacement["id"] != valid["id"] and not replacement["approved"]
            assert (await approve(replacement))["render"]["approved"]
            await review(client, draft, decision="reject")
            await approve(replacement, expected=409)
            await review(client, draft)
            assert not (await send(client, base, method="GET"))["render"]["approved"]
            await approve(replacement)
            template_path = "/api/templates/" + template_id
            template = await send(client, template_path + "/lock", {"locked": False, "expected_version": 1}, method="PUT")
            await send(client, template_path, {**template["snapshot"], "page_limit": 3, "expected_version": 1}, method="PUT")
            await approve(replacement, expected=409)
            assert not (await send(client, base, method="GET"))["render"]["current"]
            edited = await send(client, base, {"expected_version": 1, "values": {"summary": ""}}, method="PUT")
            assert edited["version"] == 2 and edited["render"] is None
            await send(client, base + "/render", {"expected_version": 1}, expected=409)
            assert (await send(client, base + "?version=1", method="GET"))["render"]["approved"] is False
            for file in (tmp_path / "data" / "tailoring").rglob("*"):
                if file.is_file():
                    assert b"%PDF-" not in file.read_bytes() and b"Synthetic Candidate" not in file.read_bytes()

    asyncio.run(exercise())


def formatting_source():
    source = Path("config/templates/synthetic-resume.tex").read_text(encoding="utf-8")
    values = {"name": "Synthetic Candidate", "focus": "Research and engineering",
              "project": "Measured 25% less noise.", "skill": "Python"}
    return source, compose_snapshot(Snapshot(name="Formatting fixture", source=source), Presentation(values=values))


def test_formatting_source_only_substitutes_escaped_slots():
    source, composed = formatting_source()
    source = "".join(line for line in source.splitlines(keepends=True) if not line.startswith("% FRIDAY:"))
    for slot, value in {"name": "Synthetic Candidate", "focus": "Research and engineering",
                        "project": r"Measured 25\% less noise.", "skill": "Python"}.items():
        source = source.replace(f"<<FRIDAY:{slot}>>", value)
    assert source == composed


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_real_compiler_preserves_synthetic_formatting():
    _, composed = formatting_source()
    output = resume_compiler.compile_latex(composed.encode())
    assert resume_compiler.validate_pdf(output) == 1
    page = PdfReader(io.BytesIO(output), strict=True).pages[0]
    assert "Synthetic Candidate" in page.extract_text() and "25% less noise" in page.extract_text()
    assert len(page["/Resources"]["/Font"]) >= 2
    assert b" rg" in page.get_contents().get_data()

    two_pages = composed.replace(r"\end{document}", r"\newpage Second page\end{document}")
    assert resume_compiler.validate_pdf(resume_compiler.compile_latex(two_pages.encode())) == 2

    overfull = composed.replace(r"\end{document}", r"\hbox to 1pt{Overfull text}\end{document}")
    with pytest.raises(TemplateError, match="Text exceeds a LaTeX box"):
        resume_compiler.compile_latex(overfull.encode())


@pytest.mark.skipif(os.getenv("FRIDAY_TEST_COMPILER") != "1", reason="requires the provisioned local Linux compiler image")
def test_real_resume_comparison_version_management_and_approval(tmp_path, monkeypatch):
    async def exercise():
        app, _, _ = make_app(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.headers["Authorization"] = f"Bearer {TOKEN}"
            source, _ = formatting_source()
            template = await send(client, "/api/templates", {
                "name": "Comparison fixture", "source": source, "page_limit": 1, "allow_reorder": True,
                "values": {"name": "Synthetic Candidate", "focus": "Research and engineering",
                           "project": "Measured 25% less noise."},
            })
            await send(client, f"/api/templates/{template['id']}/lock",
                       {"locked": True, "expected_version": 1}, method="PUT")
            job, career, _ = await seed(client, template["id"])
            draft = await create(client, job, career)
            base = "/api/tailoring/drafts/" + draft["id"]
            assert draft["scores"]["after"] > draft["scores"]["before"]
            assert {item["kind"] for item in draft["comparison"]} >= {"added", "modified"}
            original = await client.get(base + "/comparison-pdf?version=1&original=true")
            assert original.is_success and original.headers["cache-control"] == "no-store"
            assert "25% less noise" in resume_compiler.pdf_text(original.content)
            await send(client, base, {"expected_version": 1, "values": {}, "section_order": ["skills"]},
                       method="PUT", expected=422)
            edited = await send(client, base, {
                "expected_version": 1, "values": {"project": ""}, "section_order": ["skills", "projects"],
            }, method="PUT")
            assert edited["layout"]["before"] == ["projects", "skills"]
            assert edited["layout"]["after"] == ["skills", "projects"]
            comparison = await send(client, base + "?against=1", method="GET")
            assert any(item["kind"] == "removed" and item["slot"] == "project" for item in comparison["comparison"])
            await review(client, edited)
            duplicate = await send(client, base + "/duplicate", {"version": 2, "expected_version": 2})
            assert duplicate["id"] != draft["id"] and duplicate["status"] == "pending"
            await review(client, duplicate)
            scopes = []
            for item in (edited, duplicate):
                path = "/api/tailoring/drafts/" + item["id"]
                result = await send(client, path + "/render", {"expected_version": item["version"]})
                render = result["render"]
                assert render["pages"] == 1
                assert render["checks"] == {"text_extractable": True, "missing_text_slots": [],
                                             "page_limit_met": True, "keywords_found": ["Python"]}
                comparison_pdf = await client.get(path + f"/comparison-pdf?version={item['version']}")
                text = resume_compiler.pdf_text(comparison_pdf.content)
                assert text.index("Skills") < text.index("Projects") and "25% less noise" not in text
                scopes.append({"draft_id": item["id"], "version": item["version"], "render_id": render["id"]})
            wrong = {**scopes[1], "render_id": str(uuid4())}
            await send(client, "/api/tailoring/render-review", {"decision": "approve", "drafts": [scopes[0], wrong]}, expected=409)
            assert not (await send(client, base, method="GET"))["render"]["approved"]
            await send(client, "/api/tailoring/render-review", {"decision": "approve", "drafts": scopes})
            document_path = "/api/tailoring/approved-documents/{}/{}/{}/{}"
            scope = scopes[0]
            document = document_path.format(job["id"], scope["draft_id"], scope["version"], scope["render_id"])
            response = await client.get(document)
            assert response.is_success and response.headers["cache-control"] == "no-store"
            assert resume_compiler.validate_pdf(response.content) == 1
            wrong_job = document_path.format(uuid4(), scope["draft_id"], scope["version"], scope["render_id"])
            assert (await client.get(wrong_job)).status_code == 409
            get_job = JobStore.get

            def changed_job(store, job_id):
                current = get_job(store, job_id)
                if job_id == job["id"]:
                    return current.model_copy(update={"details": current.details.model_copy(update={"title": "Updated target"})})
                return current

            with monkeypatch.context() as patch:
                patch.setattr(JobStore, "get", changed_job)
                assert (await client.get(document)).status_code == 409
                assert not (await send(client, base, method="GET"))["render"]["approved"]
            await send(client, "/api/tailoring/render-review", {"decision": "reject", "drafts": [scopes[1]]})
            copied = await send(client, "/api/tailoring/drafts/" + duplicate["id"], method="GET")
            assert not copied["render"]["approved"]
            restored = await send(client, base + "/restore", {"version": 1, "expected_version": 2})
            assert restored["version"] == 3 and restored["render"] is None and restored["status"] == "pending"
            assert restored["layout"]["after"] == ["projects", "skills"]
            assert (await client.get(document)).status_code == 409
            await send(client, base + "/delete-version", {"version": 3, "expected_version": 3, "confirm": True}, expected=409)
            await send(client, base + "/delete-version", {"version": 2, "expected_version": 3, "confirm": False}, expected=422)
            await send(client, base + "/delete-version", {"version": 2, "expected_version": 3, "confirm": True})
            await send(client, base + "?version=2", method="GET", expected=404)
            assert (await client.get(base + "/comparison-pdf?version=1&original=true")).is_success

    asyncio.run(exercise())
