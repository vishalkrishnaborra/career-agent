from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.profile import ProfileStore

TOKEN = "synthetic-local-authorization-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/onboarding"


def client(data_dir: Path, token: str = TOKEN) -> TestClient:
    return TestClient(create_app(profile_store=ProfileStore(data_dir), local_auth_token=token))


def create_profile(http: TestClient) -> None:
    assert http.post("/api/profile", headers=AUTH, json={"preferences": {
        "target_roles": ["Analyst"], "work_modes": ["remote"], "employment_types": ["Full-time"]
    }}).status_code == 201
    assert http.put("/api/profile/sensitive", headers=AUTH, json={"personal": {
        "full_name": "Synthetic Person",
        "email_addresses": ["marker@example.test"],
        "country_of_residence": "Canada",
    }}).status_code == 200


@pytest.mark.parametrize(("method", "route"), [
    ("GET", "state"), ("GET", "review"), ("POST", "step"),
    ("POST", "complete-step"), ("POST", "skip"), ("POST", "finalize"), ("POST", "reopen"),
    ("GET", "editor"), ("POST", "editor"),
])
def test_onboarding_routes_require_authorization(tmp_path: Path, method: str, route: str) -> None:
    response = client(tmp_path).request(method, f"{BASE}/{route}")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
    assert client(tmp_path, "").request(method, f"{BASE}/{route}", headers=AUTH).status_code == 503


def test_resume_optional_fields_and_validation(tmp_path: Path) -> None:
    http = client(tmp_path)
    assert http.get(f"{BASE}/state", headers=AUTH).json()["current_step"] == "personal"
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True}).status_code == 409
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": False}).status_code == 422
    assert http.post(f"{BASE}/complete-step", headers=AUTH, json="personal").status_code == 409
    assert http.post(f"{BASE}/complete-step", headers=AUTH, json="review").status_code == 409
    assert http.post(f"{BASE}/skip", headers=AUTH, json=["personal.full_name"]).status_code == 422
    assert http.post(f"{BASE}/skip", headers=AUTH, json=["unknown-user-supplied-value"]).status_code == 422
    create_profile(http)
    assert http.post(f"{BASE}/skip", headers=AUTH, json=["personal.phone_numbers"]).status_code == 200
    advanced = http.post(f"{BASE}/complete-step", headers=AUTH, json="personal")
    assert advanced.status_code == 200
    resumed = client(tmp_path)
    state = resumed.get(f"{BASE}/state", headers=AUTH).json()
    assert state == advanced.json()
    assert state["current_step"] == "professional"
    assert state["completed_steps"] == ["personal"]
    assert state["skipped_optional_fields"] == ["personal.phone_numbers"]
    review = resumed.get(f"{BASE}/review", headers=AUTH)
    assert review.json()["missing_required"] == ["professional"]
    assert "preferences.compensation" in review.json()["missing_optional"]
    assert "personal.phone_numbers" not in review.json()["missing_optional"]
    for private_value in ("Synthetic Person", "marker@example.test", "Canada"):
        assert private_value not in review.text
        assert private_value.encode() not in (tmp_path / "profile.sqlite3").read_bytes()


def test_editor_prefills_reviews_and_preserves_private_profile(tmp_path: Path) -> None:
    http = client(tmp_path)
    create_profile(http)
    assert http.put("/api/profile/sensitive", headers=AUTH, json={"personal": {
        "preferred_name": "Synthetic greeting", "citizenship": ["Canada"],
    }}).status_code == 200
    retained = http.post("/api/knowledge", headers=AUTH, json={
        "category": "project", "data": {"name": "Test fixture"}, "confirmed": False,
    }).json()
    removed = http.post("/api/knowledge", headers=AUTH, json={
        "category": "skill", "data": {"name": "Inaccurate skill"}, "confirmed": False,
    }).json()
    upload = http.post("/api/documents", headers={
        **AUTH, "X-Document-Filename": "synthetic.txt", "Content-Type": "application/octet-stream",
        "X-Document-Category": "resume",
    }, content=b"Skills\nData analysis, Python\n")
    assert upload.status_code == 201
    response = http.get(f"{BASE}/editor", headers=AUTH)
    assert response.headers["cache-control"] == "no-store"
    editor = response.json()
    assert editor["fields"]["full_name"] == "Synthetic Person"
    assert editor["fields"]["emails"] == ["marker@example.test"]
    assert editor["fields"]["roles"] == ["Analyst"]
    assert "citizenship" not in response.text
    assert "Synthetic greeting" not in response.text
    assert {item["value"] for item in editor["candidates"]} == {"Data analysis", "Python"}
    assert len(editor["evidence"]) == 2
    payload = {key: value for key, value in editor["fields"].items() if key != "name_from_resume"}
    payload.update(confirmed=True, candidates=[
        {"candidate_id": item["candidate_id"], "decision": "approve", "skill_name": "Python programming"}
        if item["value"] == "Python" else {"candidate_id": item["candidate_id"], "decision": "reject"}
        for item in editor["candidates"]
    ], evidence=[
        {"entry_id": retained["entry_id"], "decision": "approve", "data": {"name": "Corrected fixture"}},
        {"entry_id": removed["entry_id"], "decision": "reject"},
    ])
    incomplete = http.post(f"{BASE}/editor", headers=AUTH, json={**payload, "evidence": []})
    assert incomplete.status_code == 409
    assert http.get(f"{BASE}/editor", headers=AUTH).json() == editor
    saved = http.post(f"{BASE}/editor", headers=AUTH, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["onboarding_complete"]
    assert http.get(f"{BASE}/editor", headers=AUTH).json()["complete"]
    private = ProfileStore(tmp_path).get_sensitive(authorized=True).personal
    assert private.preferred_name == "Synthetic greeting" and private.citizenship == ["Canada"]
    knowledge = http.get("/api/knowledge", headers=AUTH).json()
    assert {item["data"]["name"] for item in knowledge} == {"Corrected fixture", "Python programming"}
    assert all(item["confirmation_status"] == "user_confirmed" for item in knowledge)
    corrected = next(item for item in knowledge if item["data"]["name"] == "Python programming")
    assert corrected["evidence"] == []


def test_profile_country_weights_can_replace_previous_regions(tmp_path: Path) -> None:
    http = client(tmp_path)
    create_profile(http)
    url = "/api/profile"
    assert http.patch(url, headers=AUTH, json={
        "preferences": {"preferred_country_weights": {"Canada": 1}},
        "confirmed_fields": ["preferences.preferred_country_weights.Canada"],
    }).status_code == 200
    weights = {"USA": 0.5, "India": 0.35, "Other": 0.15}
    response = http.patch(url, headers=AUTH, json={"preferences": {"preferred_country_weights": weights}})
    profile = response.json()
    assert profile["preferences"]["preferred_country_weights"] == weights
    assert profile["preferences"]["target_roles"] == ["Analyst"]
    assert "preferences.preferred_country_weights.Canada" not in profile["confirmed_fields"]


def test_review_document_conflicts_and_qualifications_before_confirming(tmp_path: Path) -> None:
    http = client(tmp_path)
    create_profile(http)
    confirmed_summary = {"category": "summary", "data": {"text": "Existing synthetic summary"}, "confirmed": True}
    assert http.post("/api/knowledge", headers=AUTH, json=confirmed_summary).status_code == 201
    skill = {"category": "skill", "data": {"name": "Data analysis"}, "confirmed": False}
    entry = http.post("/api/knowledge", headers=AUTH, json=skill)
    assert entry.status_code == 201
    entry_id = entry.json()["entry_id"]
    uploaded = http.post("/api/documents", headers={
        **AUTH, "X-Document-Filename": "synthetic.txt", "Content-Type": "application/octet-stream",
        "X-Document-Category": "resume",
    }, content=b"email-upload@example.test\n\nSummary\nDifferent synthetic summary\n")
    assert uploaded.status_code == 201
    document_id = uploaded.json()["document_id"]

    review = http.get(f"{BASE}/review", headers=AUTH)
    report = review.json()
    assert report["missing_required"] == []
    assert report["unconfirmed"] == [{"entry_id": entry_id, "category": "skill", "label": "Data analysis"}]
    pending = {item["field"]: item for item in report["pending_documents"]}
    assert pending["professional.summary"]["conflict"] is True
    assert pending["personal.email_addresses"]["conflict"] is False
    assert "email-upload@example.test" not in review.text
    assert "Different synthetic summary" not in review.text
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True}).status_code == 409

    for item in pending.values():
        path = f"/api/documents/{document_id}/candidates/{item['candidate_id']}"
        if item["conflict"]:
            assert http.patch(path, headers=AUTH, json={"decision": "approve"}).status_code == 409
        assert http.patch(path, headers=AUTH, json={"decision": "reject"}).status_code == 200
    assert http.get(f"{BASE}/review", headers=AUTH).json()["can_complete"] is False
    assert http.patch(f"/api/knowledge/{entry_id}", headers=AUTH, json={**skill, "confirmed": True}).status_code == 200
    assert http.get(f"{BASE}/review", headers=AUTH).json()["can_complete"] is True
    final = http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True})
    assert final.status_code == 200
    assert final.json()["onboarding_complete"] is True
    assert client(tmp_path).get(f"{BASE}/state", headers=AUTH).json() == final.json()
    assert http.post(f"{BASE}/reopen", headers=AUTH).json()["onboarding_complete"] is False
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True}).status_code == 200
    assert http.patch("/api/profile", headers=AUTH, json={"preferences": {"employment_types": []}}).status_code == 200
    assert http.get(f"{BASE}/state", headers=AUTH).json()["onboarding_complete"] is False
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True}).status_code == 409
    assert http.delete("/api/profile?confirm=true", headers=AUTH).status_code == 204
    assert http.get(f"{BASE}/state", headers=AUTH).json()["current_step"] == "personal"


def test_document_vault_failure_blocks_confirmation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.profile import VaultError

    http = client(tmp_path)
    create_profile(http)
    assert http.post("/api/knowledge", headers=AUTH, json={
        "category": "skill", "data": {"name": "Data analysis"}, "confirmed": True
    }).status_code == 201
    uploaded = http.post("/api/documents", headers={
        **AUTH, "X-Document-Filename": "synthetic.txt", "Content-Type": "application/octet-stream",
        "X-Document-Category": "resume",
    }, content=b"Skills\nPython\n")
    assert uploaded.status_code == 201

    def fail_decryption(*args):
        raise VaultError("Synthetic vault failure")

    monkeypatch.setattr(http.app.state.document_store, "_decode_candidates", fail_decryption)
    assert http.get(f"{BASE}/review", headers=AUTH).status_code == 503
    assert http.post(f"{BASE}/finalize", headers=AUTH, json={"confirmed": True}).status_code == 503
    assert http.get(f"{BASE}/state", headers=AUTH).json()["onboarding_complete"] is False
