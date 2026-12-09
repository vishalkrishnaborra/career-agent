import asyncio
from pathlib import Path

import httpx

from backend.main import create_app
from backend.profile import ProfileCreate, ProfileStore, SensitiveProfileUpdate


PROFILE_TOKEN = "test-profile-token-that-is-long-enough-123456"


def _request(
    app,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict | None = None,
    params: dict[str, str] | None = None,
) -> httpx.Response:
    async def send_request() -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            return await client.request(
                method,
                path,
                headers=headers,
                json=json_body,
                params=params,
            )

    return asyncio.run(send_request())


def _knowledge_app(tmp_path: Path):
    profile_store = ProfileStore(tmp_path / "data")
    profile_store.create_profile(ProfileCreate())
    app = create_app(
        profile_store=profile_store,
        local_auth_token=PROFILE_TOKEN,
    )
    return app, profile_store


def test_knowledge_api_requires_authorization_and_excludes_sensitive_data(
    tmp_path: Path,
) -> None:
    app, profile_store = _knowledge_app(tmp_path)
    profile_store.update_sensitive(
        SensitiveProfileUpdate(
            personal={
                "full_name": "Synthetic Private Name",
                "email_addresses": ["private.synthetic@example.test"],
            }
        ),
        authorized=True,
    )

    unauthorized = _request(app, "GET", "/api/knowledge")
    unauthorized_retrieval = _request(
        app,
        "GET",
        "/api/knowledge/retrieve",
        params={"query": "synthetic"},
    )
    unauthorized_create = _request(
        app,
        "POST",
        "/api/knowledge",
        json_body={"category": "skill", "data": {"name": "UnauthorizedSkill"}},
    )
    authorized = _request(
        app, "GET", "/api/knowledge", token=PROFILE_TOKEN
    )

    assert unauthorized.status_code == 401
    assert unauthorized_retrieval.status_code == 401
    assert unauthorized_create.status_code == 401
    assert authorized.status_code == 200
    assert "Synthetic Private Name" not in authorized.text
    assert "private.synthetic@example.test" not in authorized.text


def test_profile_api_hides_evidence_excerpts_and_rejects_forged_provenance(
    tmp_path: Path,
) -> None:
    profile_store = ProfileStore(tmp_path / "data")
    marker = "synthetic evidence excerpt"
    profile_store.create_profile(
        ProfileCreate(
            professional={
                "skills": [
                    {
                        "name": "Python",
                        "provenance": {
                            "evidence": [
                                {"source_type": "manual", "excerpt": marker}
                            ]
                        },
                    }
                ]
            }
        )
    )
    app = create_app(
        profile_store=profile_store,
        local_auth_token=PROFILE_TOKEN,
    )
    ordinary_profile = _request(app, "GET", "/api/profile", token=PROFILE_TOKEN)
    protected_knowledge = _request(
        app, "GET", "/api/knowledge", token=PROFILE_TOKEN
    )
    forged_update = _request(
        app,
        "PATCH",
        "/api/profile",
        token=PROFILE_TOKEN,
        json_body={
            "professional": {
                "skills": [
                    {
                        "name": "Python",
                        "provenance": {
                            "evidence": [
                                {
                                    "source_type": "uploaded_document",
                                    "source_id": "unverified-document-id",
                                }
                            ]
                        },
                    }
                ]
            },
            "confirmed_fields": ["professional.skills.0"],
        },
    )

    assert ordinary_profile.status_code == 200
    assert marker not in ordinary_profile.text
    assert ordinary_profile.json()["professional"]["skills"][0]["provenance"][
        "evidence"
    ] == []
    assert marker in protected_knowledge.text
    assert forged_update.status_code == 422
    assert "unverified-document-id" not in forged_update.text


def test_profile_creation_rejects_untrusted_professional_confirmation(
    tmp_path: Path,
) -> None:
    app = create_app(
        profile_store=ProfileStore(tmp_path / "data"),
        local_auth_token=PROFILE_TOKEN,
    )

    response = _request(
        app,
        "POST",
        "/api/profile",
        token=PROFILE_TOKEN,
        json_body={
            "professional": {"summary": "Synthetic summary"},
            "confirmed_fields": ["professional.summary"],
        },
    )
    created = _request(app, "POST", "/api/profile", json_body={}, token=PROFILE_TOKEN)
    unconfirmed_patch = _request(
        app,
        "PATCH",
        "/api/profile",
        token=PROFILE_TOKEN,
        json_body={"professional": {"summary": "Unprotected overwrite"}},
    )
    profile = _request(app, "GET", "/api/profile", token=PROFILE_TOKEN)

    assert response.status_code == 422
    assert created.status_code == 201
    assert unconfirmed_patch.status_code == 422
    assert profile.json()["professional"]["summary"] is None


def test_knowledge_crud_proficiency_duplicate_conflict_and_retrieval(
    tmp_path: Path,
) -> None:
    app, profile_store = _knowledge_app(tmp_path)
    skill = {
        "category": "skill",
        "data": {
            "name": "Python",
            "category": "programming_language",
            "proficiency": "intermediate",
            "experience_level": "studied",
        },
        "evidence": [{"source_type": "manual"}],
        "confirmed": True,
    }

    created = _request(
        app, "POST", "/api/knowledge", token=PROFILE_TOKEN, json_body=skill
    )
    duplicate = _request(
        app, "POST", "/api/knowledge", token=PROFILE_TOKEN, json_body=skill
    )
    conflicting_add = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={
            **skill,
            "data": {**skill["data"], "proficiency": "expert"},
        },
    )
    filtered = _request(
        app,
        "GET",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        params={"category": "skill", "query": "python", "confirmed": "true"},
    )
    agent_results = _request(
        app,
        "GET",
        "/api/knowledge/retrieve",
        token=PROFILE_TOKEN,
        params={"query": "independent"},
    )

    assert created.status_code == 201
    assert created.json()["confirmation_status"] == "user_confirmed"
    assert created.json()["evidence_status"] == "self_reported"
    assert duplicate.status_code == 201
    assert duplicate.json()["entry_id"] == created.json()["entry_id"]
    assert conflicting_add.status_code == 409
    assert len(filtered.json()) == 1
    assert agent_results.json() == []

    updated_payload = {
        **skill,
        "data": {**skill["data"], "proficiency": "expert"},
        "evidence": [],
    }
    unapproved_update = _request(
        app,
        "PATCH",
        f"/api/knowledge/{created.json()['entry_id']}",
        token=PROFILE_TOKEN,
        json_body=updated_payload,
    )
    approved_update = _request(
        app,
        "PATCH",
        f"/api/knowledge/{created.json()['entry_id']}",
        token=PROFILE_TOKEN,
        json_body={**updated_payload, "confirm_overwrite": True},
    )
    invalid_proficiency = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={
            "category": "skill",
            "data": {"name": "SQL", "proficiency": "master"},
        },
    )

    assert unapproved_update.status_code == 409
    assert approved_update.status_code == 200
    assert approved_update.json()["data"]["proficiency"] == "expert"
    updated_profile = profile_store.get_profile()
    assert updated_profile is not None
    assert updated_profile.professional.skills[0].proficiency == "expert"
    persisted = ProfileStore(profile_store.data_dir).get_profile()
    assert persisted is not None
    assert persisted.professional.skills[0].proficiency == "expert"
    assert invalid_proficiency.status_code == 422

    unconfirmed_update = _request(
        app,
        "PATCH",
        f"/api/knowledge/{created.json()['entry_id']}",
        token=PROFILE_TOKEN,
        json_body={**updated_payload, "confirmed": False},
    )
    assert unconfirmed_update.status_code == 200
    assert unconfirmed_update.json()["confirmation_status"] == "unconfirmed"


def test_knowledge_entries_persist_and_require_explicit_delete_confirmation(
    tmp_path: Path,
) -> None:
    app, _ = _knowledge_app(tmp_path)
    education = {
        "category": "education",
        "data": {
            "university": "Synthetic University",
            "degree": "BSc",
            "field_of_study": "Computer Science",
        },
        "confirmed": False,
    }
    created = _request(
        app, "POST", "/api/knowledge", token=PROFILE_TOKEN, json_body=education
    )
    invalid_education = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={"category": "education", "data": {}},
    )
    query = _request(
        app,
        "GET",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        params={"category": "education", "query": "synthetic university"},
    )
    entry_id = created.json()["entry_id"]
    unconfirmed_delete = _request(
        app, "DELETE", f"/api/knowledge/{entry_id}", token=PROFILE_TOKEN
    )
    confirmed_delete = _request(
        app,
        "DELETE",
        f"/api/knowledge/{entry_id}?confirm=true",
        token=PROFILE_TOKEN,
    )
    persisted_entries = _request(
        app, "GET", "/api/knowledge", token=PROFILE_TOKEN
    )

    assert created.status_code == 201
    assert created.json()["confirmation_status"] == "unconfirmed"
    assert invalid_education.status_code == 422
    assert len(query.json()) == 1
    assert unconfirmed_delete.status_code == 409
    assert confirmed_delete.status_code == 204
    assert persisted_entries.json() == []


def test_summary_and_links_support_evidence_and_updates(tmp_path: Path) -> None:
    app, _ = _knowledge_app(tmp_path)
    summary = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={
            "category": "summary",
            "data": {"text": "Synthetic engineering background"},
            "confirmed": False,
        },
    )
    updated_summary = _request(
        app,
        "PATCH",
        f"/api/knowledge/{summary.json()['entry_id']}",
        token=PROFILE_TOKEN,
        json_body={
            "category": "summary",
            "data": {"text": "Updated synthetic engineering background"},
            "confirmed": True,
        },
    )
    link = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={
            "category": "links",
            "data": {"github": "https://github.com/example"},
            "evidence": [
                {
                    "source_type": "professional_link",
                    "source_url": "https://github.com/example",
                }
            ],
        },
    )

    assert summary.status_code == 201
    assert updated_summary.status_code == 200
    assert updated_summary.json()["data"]["text"] == (
        "Updated synthetic engineering background"
    )
    assert link.status_code == 201
    assert link.json()["evidence_status"] == "evidence_backed"


def test_document_approval_adds_evidence_and_deletion_cleans_reference(
    tmp_path: Path,
) -> None:
    app, profile_store = _knowledge_app(tmp_path)
    document = app.state.document_store.upload(
        "synthetic-resume.txt", "resume", b"Skills\nPython"
    )
    candidate = app.state.document_store.list_candidates(document.document_id)[0]

    approved = app.state.document_store.review_candidate(
        document.document_id,
        candidate.candidate_id,
        "approve",
        profile_store=profile_store,
        authorized=True,
    )
    entries = _request(app, "GET", "/api/knowledge", token=PROFILE_TOKEN).json()
    skill = next(entry for entry in entries if entry["category"] == "skill")
    source_id = skill["evidence"][0]["source_id"]
    deleted = _request(
        app,
        "DELETE",
        f"/api/documents/{document.document_id}",
        token=PROFILE_TOKEN,
    )
    after_delete = _request(
        app, "GET", "/api/knowledge", token=PROFILE_TOKEN
    ).json()
    retained_skill = next(entry for entry in after_delete if entry["category"] == "skill")

    assert approved.status == "approved"
    assert source_id == document.document_id
    assert skill["evidence_status"] == "evidence_backed"
    assert skill["confirmation_status"] == "user_confirmed"
    assert deleted.status_code == 204
    assert retained_skill["data"]["name"] == "Python"
    assert retained_skill["evidence"] == []
    assert retained_skill["confirmation_status"] == "user_confirmed"


def test_knowledge_rejects_missing_document_evidence_source(tmp_path: Path) -> None:
    app, _ = _knowledge_app(tmp_path)

    response = _request(
        app,
        "POST",
        "/api/knowledge",
        token=PROFILE_TOKEN,
        json_body={
            "category": "project",
            "data": {"name": "Synthetic Project"},
            "evidence": [
                {
                    "source_type": "uploaded_document",
                    "source_id": "missing-document-id",
                }
            ],
        },
    )

    assert response.status_code == 422
