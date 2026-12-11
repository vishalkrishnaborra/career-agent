import asyncio
import io
import sqlite3
import zipfile
from pathlib import Path

import httpx
import pytest
from docx import Document
from pypdf import PdfWriter

from backend.documents import DocumentStore, MAX_UPLOAD_BYTES
from backend.document_extraction import DocumentExtractionError, extract_document
from backend.main import create_app
from backend.profile import ProfileCreate, ProfileStore, VaultError


PROFILE_TOKEN = "test-profile-token-that-is-long-enough-123456"


@pytest.mark.parametrize("name, sentinel", [
    ("word/../unexpected.xml", b"<data/>"),
    ("WORD/DOCUMENT.XML", b"<data/>"),
    ("word/extra.xml", b"<!DOCTYPE data><data/>"),
])
def test_docx_rejects_ambiguous_entries_and_dtds(name, sentinel):
    clean, modified = io.BytesIO(), io.BytesIO()
    document = Document()
    document.add_paragraph("Synthetic resume evidence for secure extraction.")
    document.save(clean)
    with zipfile.ZipFile(clean) as source, zipfile.ZipFile(modified, "w") as target:
        for member in source.infolist():
            target.writestr(member.filename, source.read(member))
        target.writestr(name, sentinel)
    with pytest.raises(DocumentExtractionError):
        extract_document("synthetic.docx", modified.getvalue())


def _request(
    app,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict | None = None,
    content: bytes | None = None,
    filename: str | None = None,
    category: str = "other",
) -> httpx.Response:
    async def send_request() -> httpx.Response:
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if filename is not None:
            from urllib.parse import quote

            headers["X-Document-Filename"] = quote(filename, safe="")
            headers["X-Document-Category"] = category
            headers["Content-Type"] = "application/octet-stream"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            return await client.request(
                method,
                path,
                headers=headers,
                json=json_body,
                content=content,
            )

    return asyncio.run(send_request())


def _app(data_dir: Path):
    profile_store = ProfileStore(data_dir)
    return create_app(
        profile_store=profile_store,
        local_auth_token=PROFILE_TOKEN,
    )


def _pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)


def _docx(text: str) -> bytes:
    document = Document()
    document.add_heading("Skills", level=1)
    document.add_paragraph(text)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _upload(app, filename: str, content: bytes, category: str = "resume"):
    return _request(
        app,
        "POST",
        "/api/documents",
        token=PROFILE_TOKEN,
        filename=filename,
        category=category,
        content=content,
    )


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        (
            "synthetic.pdf",
            _pdf("Synthetic PDF extraction marker."),
            "Synthetic PDF extraction marker.",
        ),
        ("synthetic.docx", _docx("Python, SQL"), "Python, SQL"),
        (
            "synthetic.txt",
            b"Professional summary\nSynthetic plain text extraction marker.",
            "Synthetic plain text extraction marker.",
        ),
        (
            "synthetic.md",
            b"## Skills\n\nPython, SQL",
            "Python, SQL",
        ),
        (
            "synthetic.tex",
            b"\\section{Skills}\nPython, SQL % ignored comment",
            "Python, SQL",
        ),
    ],
)
def test_supported_document_formats_are_stored_and_previewed(
    tmp_path: Path, filename: str, content: bytes, expected: str
) -> None:
    app = _app(tmp_path / "data")
    uploaded = _upload(app, filename, content)

    assert uploaded.status_code == 201
    document = uploaded.json()
    preview = _request(
        app,
        "GET",
        f"/api/documents/{document['document_id']}/preview",
        token=PROFILE_TOKEN,
    )

    assert preview.status_code == 200
    assert expected in preview.json()["text"]
    assert document["original_filename"] == filename


def test_extracted_text_candidates_and_original_are_encrypted_at_rest(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    app = _app(data_dir)
    marker = "synthetic-contact@example.test"
    content = f"Email: {marker}\n\nSkills\nPython, SQL".encode()
    uploaded = _upload(app, "synthetic-resume.txt", content)
    document_id = uploaded.json()["document_id"]

    stored_bytes = b"".join(
        path.read_bytes() for path in data_dir.rglob("*") if path.is_file()
    )

    assert uploaded.status_code == 201
    assert marker.encode() not in stored_bytes
    assert b"Python, SQL" not in stored_bytes
    assert (data_dir / "documents" / f"{document_id}.enc").exists()
    with sqlite3.connect(data_dir / "documents.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1


def test_explicit_education_and_experience_labels_become_candidates(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")
    content = (
        "Education\n"
        "University: Synthetic University\n"
        "Degree: Bachelor of Science\n"
        "Field of Study: Physics\n"
        "GPA: 3.8/4.0\n\n"
        "Work Experience\n"
        "Company: Synthetic Labs\n"
        "Title: Analyst\n"
        "Start Date: 2020-01-01\n"
        "Currently Working: No"
    ).encode()

    uploaded = _upload(app, "labelled.txt", content)
    candidates = _request(
        app,
        "GET",
        f"/api/documents/{uploaded.json()['document_id']}/candidates",
        token=PROFILE_TOKEN,
    ).json()
    education = next(
        item for item in candidates if item["field"] == "professional.education"
    )
    experience = next(
        item for item in candidates if item["field"] == "professional.experience"
    )

    assert uploaded.status_code == 201
    assert education["value"]["university"] == "Synthetic University"
    assert education["value"]["gpa"] == 3.8
    assert education["value"]["grading_scale"] == "4.0"
    assert experience["value"]["organization"] == "Synthetic Labs"
    assert experience["value"]["currently_working"] is False


def test_scanned_pdf_and_empty_text_report_insufficient_extractable_text(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    scanned_pdf = io.BytesIO()
    writer.write(scanned_pdf)

    pdf_response = _upload(app, "scanned.pdf", scanned_pdf.getvalue())
    text_response = _upload(app, "empty.txt", b"")

    assert pdf_response.status_code == 201
    assert pdf_response.json()["extraction_status"] == "insufficient_text"
    assert text_response.status_code == 201
    assert text_response.json()["extraction_status"] == "insufficient_text"


def test_encrypted_pdf_is_stored_without_attempting_password_guessing(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.encrypt("synthetic-password")
    encrypted_pdf = io.BytesIO()
    writer.write(encrypted_pdf)

    uploaded = _upload(app, "encrypted.pdf", encrypted_pdf.getvalue())
    document_id = uploaded.json()["document_id"]
    preview = _request(
        app,
        "GET",
        f"/api/documents/{document_id}/preview",
        token=PROFILE_TOKEN,
    )

    assert uploaded.status_code == 201
    assert uploaded.json()["extraction_status"] == "encrypted"
    assert preview.status_code == 200
    assert preview.json()["text"] == ""


def test_unsupported_corrupt_and_path_traversal_uploads_are_rejected(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")

    unsupported = _upload(app, "synthetic.exe", b"not an executable")
    corrupt_pdf = _upload(app, "corrupt.pdf", b"%PDF-1.4 invalid")
    traversal = _upload(app, "..\\escape.txt", b"synthetic text")
    invalid_text = _upload(app, "invalid.txt", b"\xffsynthetic-private-marker")

    assert unsupported.status_code == 415
    assert corrupt_pdf.status_code == 422
    assert traversal.status_code == 422
    assert invalid_text.status_code == 422
    assert "synthetic-private-marker" not in invalid_text.text
    assert not (tmp_path / "escape.txt").exists()
    assert app.state.document_store.list_documents() == []


def test_duplicate_documents_are_detected_by_content_hash(tmp_path: Path) -> None:
    app = _app(tmp_path / "data")
    content = b"Synthetic duplicate detection text."

    first = _upload(app, "first.txt", content)
    second = _upload(app, "renamed.txt", content)

    assert first.status_code == 201
    assert second.status_code == 409
    assert len(app.state.document_store.list_documents()) == 1


def test_document_metadata_and_encrypted_content_persist_after_reopening_store(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    uploaded = DocumentStore(data_dir).upload(
        "persisted.txt", "other", b"Synthetic persistence content."
    )

    documents = DocumentStore(data_dir).list_documents()
    preview = DocumentStore(data_dir).preview(uploaded.document_id)

    assert len(documents) == 1
    assert documents[0].document_id == uploaded.document_id
    assert preview.text == "Synthetic persistence content."


def test_upload_size_limit_is_enforced_before_storage(tmp_path: Path) -> None:
    app = _app(tmp_path / "data")

    response = _upload(app, "large.txt", b"x" * (MAX_UPLOAD_BYTES + 1))

    assert response.status_code == 413
    assert app.state.document_store.list_documents() == []


def test_document_routes_require_the_local_authorization_token(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")
    unauthorized_upload = _request(
        app,
        "POST",
        "/api/documents",
        filename="unauthorized.txt",
        content=b"Synthetic unauthorized content.",
    )
    uploaded = _upload(app, "protected.txt", b"Synthetic protected document.")
    document_id = uploaded.json()["document_id"]

    list_response = _request(app, "GET", "/api/documents")
    preview_response = _request(
        app, "GET", f"/api/documents/{document_id}/preview"
    )
    candidates_response = _request(
        app, "GET", f"/api/documents/{document_id}/candidates"
    )
    delete_response = _request(
        app, "DELETE", f"/api/documents/{document_id}"
    )

    assert unauthorized_upload.status_code == 401
    assert list_response.status_code == 401
    assert preview_response.status_code == 401
    assert candidates_response.status_code == 401
    assert delete_response.status_code == 401


def test_candidate_review_updates_confirmed_profile_without_overwriting_existing_data(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    profile_store = ProfileStore(data_dir)
    profile_store.create_profile(
        ProfileCreate(
            professional={"summary": "Existing confirmed summary."},
            confirmed_fields=["professional.summary"],
        )
    )
    app = create_app(
        profile_store=profile_store,
        local_auth_token=PROFILE_TOKEN,
    )
    uploaded = _upload(
        app,
        "candidate.txt",
        b"Email: synthetic@example.test\n\nSkills\nPython, SQL",
    )
    document_id = uploaded.json()["document_id"]
    candidates_response = _request(
        app,
        "GET",
        f"/api/documents/{document_id}/candidates",
        token=PROFILE_TOKEN,
    )
    candidates = candidates_response.json()
    email_candidate = next(
        item for item in candidates if item["field"] == "personal.email_addresses"
    )
    python_candidate = next(
        item
        for item in candidates
        if item["field"] == "professional.skills" and item["value"] == "Python"
    )

    approved_email = _request(
        app,
        "PATCH",
        f"/api/documents/{document_id}/candidates/{email_candidate['candidate_id']}",
        token=PROFILE_TOKEN,
        json_body={"decision": "approve"},
    )
    approved_skill = _request(
        app,
        "PATCH",
        f"/api/documents/{document_id}/candidates/{python_candidate['candidate_id']}",
        token=PROFILE_TOKEN,
        json_body={"decision": "approve"},
    )
    profile_response = _request(app, "GET", "/api/profile", token=PROFILE_TOKEN)

    assert email_candidate["document_id"] == document_id
    assert approved_email.status_code == 200
    assert approved_email.json()["status"] == "approved"
    assert approved_skill.status_code == 200
    assert profile_response.json()["professional"]["summary"] == "Existing confirmed summary."
    assert "professional.summary" in profile_response.json()["confirmed_fields"]
    assert "synthetic@example.test" not in profile_response.text
    assert profile_store.get_sensitive(authorized=True).personal.email_addresses == [
        "synthetic@example.test"
    ]
    assert [
        skill.name for skill in profile_store.get_profile().professional.skills
    ] == ["Python"]


def test_candidate_approval_cannot_replace_a_confirmed_link(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    profile_store = ProfileStore(data_dir)
    profile_store.create_profile(
        ProfileCreate(
            professional={
                "links": {"linkedin": "https://linkedin.com/in/confirmed"}
            },
            confirmed_fields=["professional.links.linkedin"],
        )
    )
    app = create_app(
        profile_store=profile_store,
        local_auth_token=PROFILE_TOKEN,
    )
    uploaded = _upload(
        app,
        "links.txt",
        b"LinkedIn: https://linkedin.com/in/synthetic",
    )
    document_id = uploaded.json()["document_id"]
    candidate = _request(
        app,
        "GET",
        f"/api/documents/{document_id}/candidates",
        token=PROFILE_TOKEN,
    ).json()[0]

    response = _request(
        app,
        "PATCH",
        f"/api/documents/{document_id}/candidates/{candidate['candidate_id']}",
        token=PROFILE_TOKEN,
        json_body={"decision": "approve"},
    )

    assert response.status_code == 409
    assert (
        str(profile_store.get_profile().professional.links.linkedin)
        == "https://linkedin.com/in/confirmed"
    )


def test_rejected_candidate_does_not_change_the_profile(tmp_path: Path) -> None:
    profile_store = ProfileStore(tmp_path / "data")
    profile_store.create_profile(ProfileCreate())
    app = create_app(profile_store=profile_store, local_auth_token=PROFILE_TOKEN)
    uploaded = _upload(app, "reject.txt", b"Skills\nPython")
    document_id = uploaded.json()["document_id"]
    candidate = _request(
        app,
        "GET",
        f"/api/documents/{document_id}/candidates",
        token=PROFILE_TOKEN,
    ).json()[0]

    response = _request(
        app,
        "PATCH",
        f"/api/documents/{document_id}/candidates/{candidate['candidate_id']}",
        token=PROFILE_TOKEN,
        json_body={"decision": "reject"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert profile_store.get_profile().professional.skills == []


def test_document_deletion_removes_metadata_and_encrypted_original(
    tmp_path: Path,
) -> None:
    app = _app(tmp_path / "data")
    uploaded = _upload(app, "delete.txt", b"Synthetic deletion content.")
    document_id = uploaded.json()["document_id"]
    encrypted_file = (
        tmp_path / "data" / "documents" / f"{document_id}.enc"
    )

    response = _request(
        app,
        "DELETE",
        f"/api/documents/{document_id}",
        token=PROFILE_TOKEN,
    )

    assert response.status_code == 204
    assert not encrypted_file.exists()
    assert app.state.document_store.list_documents() == []


def test_missing_document_key_does_not_get_regenerated(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    store = DocumentStore(data_dir)
    store.upload("missing-key.txt", "other", b"Synthetic protected content.")
    key_path = data_dir / "private" / "documents.key"
    key_path.unlink()

    with pytest.raises(VaultError):
        DocumentStore(data_dir).list_documents()

    assert not key_path.exists()
