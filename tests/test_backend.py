import asyncio
import json
import shutil
import sqlite3
from pathlib import Path

import httpx
import pytest
import yaml

from backend.config import CONFIG_DIR, ConfigurationError, load_public_branding
from backend.main import create_app
from backend.profile import (
    CareerPreferences,
    ProfileCreate,
    ProfilePatch,
    ProfileStore,
    SensitiveProfileUpdate,
    VaultError,
)
from backend.vault import Vault


PROFILE_TOKEN = "test-profile-token-that-is-long-enough-123456"


def _request(
    app,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    token: str | None = None,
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
                json=json_body,
                headers=headers,
                params=params,
            )

    return asyncio.run(send_request())


def _get(app, path: str) -> httpx.Response:
    return _request(app, "GET", path)


def _profile_app(data_dir: Path, token: str | None = PROFILE_TOKEN):
    return create_app(
        profile_store=ProfileStore(data_dir),
        local_auth_token=token,
    )


def test_health_endpoint_returns_expected_status() -> None:
    response = _get(create_app(), "/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_branding_endpoint_reads_public_fields_from_configuration(
    tmp_path: Path,
) -> None:
    shutil.copy(CONFIG_DIR / "settings.yaml", tmp_path / "settings.yaml")
    (tmp_path / "branding.yaml").write_text(
        "display_name: Test Workspace\ndescription: Loaded from test config\n",
        encoding="utf-8",
    )

    response = _get(create_app(tmp_path), "/api/branding")

    assert response.status_code == 200
    assert response.json() == {
        "display_name": "Test Workspace",
        "description": "Loaded from test config",
    }


def test_private_settings_are_not_exposed(tmp_path: Path) -> None:
    settings = yaml.safe_load((CONFIG_DIR / "settings.yaml").read_text("utf-8"))
    settings["private_test_marker"] = "not-for-public-response"
    (tmp_path / "settings.yaml").write_text(
        yaml.safe_dump(settings), encoding="utf-8"
    )
    shutil.copy(CONFIG_DIR / "branding.yaml", tmp_path / "branding.yaml")

    response = _get(create_app(tmp_path), "/api/branding")

    assert response.json() == {
        "display_name": "FRIDAY",
        "description": "Agentic Career Intelligence System",
    }
    assert "private_test_marker" not in response.text
    assert "not-for-public-response" not in response.text


def test_missing_configuration_has_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="branding.yaml.*missing"):
        load_public_branding(tmp_path)


def test_missing_settings_has_clear_error(tmp_path: Path) -> None:
    shutil.copy(CONFIG_DIR / "branding.yaml", tmp_path / "branding.yaml")

    with pytest.raises(ConfigurationError, match="settings.yaml.*missing"):
        load_public_branding(tmp_path)


def test_invalid_yaml_has_clear_error(tmp_path: Path) -> None:
    (tmp_path / "branding.yaml").write_text("display_name: [", encoding="utf-8")
    shutil.copy(CONFIG_DIR / "settings.yaml", tmp_path / "settings.yaml")

    with pytest.raises(ConfigurationError, match="branding.yaml.*invalid YAML"):
        load_public_branding(tmp_path)


def test_missing_essential_configuration_field_is_rejected(
    tmp_path: Path,
) -> None:
    shutil.copy(CONFIG_DIR / "branding.yaml", tmp_path / "branding.yaml")
    settings = yaml.safe_load((CONFIG_DIR / "settings.yaml").read_text("utf-8"))
    del settings["agent"]["autonomy_mode"]
    (tmp_path / "settings.yaml").write_text(
        yaml.safe_dump(settings), encoding="utf-8"
    )

    with pytest.raises(ConfigurationError, match="settings.agent.autonomy_mode"):
        load_public_branding(tmp_path)


def test_both_repository_yaml_files_parse_and_validate() -> None:
    branding = yaml.safe_load((CONFIG_DIR / "branding.yaml").read_text("utf-8"))
    settings = yaml.safe_load((CONFIG_DIR / "settings.yaml").read_text("utf-8"))

    assert isinstance(branding, dict)
    assert isinstance(settings, dict)
    assert load_public_branding() == {
        "display_name": branding["display_name"],
        "description": branding["description"],
    }


def test_default_configuration_path_is_independent_of_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert load_public_branding()["display_name"] == "FRIDAY"


def test_profile_creation_partial_update_and_persistence(tmp_path: Path) -> None:
    store = ProfileStore(tmp_path / "data")
    created = store.create_profile(
        ProfileCreate(
            professional={"summary": "Synthetic summary"},
            preferences={"target_roles": ["Analyst"]},
        )
    )

    updated = store.update_profile(
        ProfilePatch(
            preferences={"target_roles": ["Research analyst"]},
        )
    )
    retrieved = ProfileStore(tmp_path / "data").get_profile()

    assert created.professional.summary == "Synthetic summary"
    assert updated.professional.summary == "Synthetic summary"
    assert updated.preferences.target_roles == ["Research analyst"]
    assert retrieved == updated
    with sqlite3.connect(tmp_path / "data" / "profile.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_version_one_profile_migrates_with_stable_provenance(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database_path = data_dir / "profile.sqlite3"
    public = {
        "professional": {
            "summary": "Legacy synthetic summary",
            "education": [],
            "skills": [{"name": "Python"}],
            "experience": [],
            "projects": [],
            "certifications": [],
            "awards": [],
            "languages": [],
            "links": {},
        },
        "preferences": {},
    }
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                public_json TEXT NOT NULL,
                sensitive_ciphertext BLOB,
                confirmed_fields TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO profile VALUES (?, ?, ?, ?, ?, ?)",
            (
                1,
                json.dumps(public),
                None,
                json.dumps(["professional.skills.0.name"]),
                "2025-01-01T00:00:00+00:00",
                "2025-01-02T00:00:00+00:00",
            ),
        )
        connection.execute("PRAGMA user_version = 1")

    store = ProfileStore(data_dir)
    migrated = store.get_profile()
    repeated = store.get_profile()

    assert migrated is not None
    assert repeated is not None
    assert migrated.professional.summary == "Legacy synthetic summary"
    assert migrated.professional.skills[0].name == "Python"
    assert (
        migrated.professional.skills[0].provenance.record_id
        == repeated.professional.skills[0].provenance.record_id
    )
    assert migrated.professional.skills[0].provenance.evidence == []
    assert "professional.skills.0.name" in migrated.confirmed_fields
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_profile_patch_can_confirm_an_existing_unmodified_field(
    tmp_path: Path,
) -> None:
    store = ProfileStore(tmp_path / "data")
    store.create_profile(
        ProfileCreate(
            professional={"summary": "Synthetic summary"},
            confirmed_fields=["professional.summary"],
        )
    )

    updated = store.update_profile(
        ProfilePatch(
            preferences={"target_roles": ["Analyst"]},
            confirmed_fields=["professional.summary"],
        )
    )

    assert "professional.summary" in updated.confirmed_fields


def test_country_preference_weights_are_validated(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        CareerPreferences(preferred_country_weights={"Example": 1.1})
    with pytest.raises(ValueError):
        CareerPreferences(preferred_country_weights={"Example": float("nan")})
    with pytest.raises(ValueError):
        CareerPreferences(preferred_country_weights={"Example": 0.5, " Example ": 0.7})

    store = ProfileStore(tmp_path / "data")
    profile = store.create_profile(
        ProfileCreate(
            preferences={"preferred_country_weights": {"Example": 0.6}}
        )
    )
    assert profile.preferences.preferred_country_weights == {"Example": 0.6}


def test_field_retrieval_reports_missing_and_unconfirmed_values(
    tmp_path: Path,
) -> None:
    store = ProfileStore(tmp_path / "data")
    store.create_profile(
        ProfileCreate(professional={"summary": "Synthetic summary"})
    )

    missing = store.retrieve_field("professional.education.0.degree")
    unconfirmed = store.retrieve_field("professional.summary")

    assert missing.status == "unknown"
    assert missing.value is None
    assert not missing.confirmed
    assert unconfirmed.status == "known"
    assert unconfirmed.value == "Synthetic summary"
    assert not unconfirmed.confirmed


def test_sensitive_profile_is_encrypted_and_requires_authorization(
    tmp_path: Path,
) -> None:
    store = ProfileStore(tmp_path / "data")
    store.create_profile(ProfileCreate())

    with pytest.raises(PermissionError):
        store.update_sensitive(
            SensitiveProfileUpdate(personal={"full_name": "Synthetic Person"})
        )
    with pytest.raises(PermissionError):
        store.get_sensitive()
    profile = store.update_sensitive(
        SensitiveProfileUpdate(
            personal={"full_name": "Synthetic Person"},
            confirmed_fields=["personal.full_name"],
        ),
        authorized=True,
    )
    sensitive = store.get_sensitive(authorized=True)
    with pytest.raises(PermissionError):
        store.retrieve_field("personal.full_name")
    retrieved = store.retrieve_field(
        "personal.full_name",
        authorized_sensitive=True,
    )
    with sqlite3.connect(store.database_path) as connection:
        stored = connection.execute(
            "SELECT sensitive_ciphertext FROM profile WHERE id = ?", (1,)
        ).fetchone()[0]

    assert profile.has_sensitive_information
    assert sensitive.personal.full_name == "Synthetic Person"
    assert retrieved.value == "Synthetic Person"
    assert retrieved.confirmed
    assert b"Synthetic Person" not in stored


def test_unapproved_screening_answers_are_returned_as_unknown(
    tmp_path: Path,
) -> None:
    store = ProfileStore(tmp_path / "data")
    store.create_profile(ProfileCreate())
    store.update_sensitive(
        SensitiveProfileUpdate(
            application={
                "approved_screening_answers": {
                    "synthetic_question": {
                        "value": "Synthetic answer",
                        "approved": False,
                    }
                }
            }
        ),
        authorized=True,
    )

    pending = store.retrieve_field(
        "application.approved_screening_answers.synthetic_question.value",
        authorized_sensitive=True,
    )
    store.update_sensitive(
        SensitiveProfileUpdate(
            application={
                "approved_screening_answers": {
                    "synthetic_question": {
                        "value": "Synthetic answer",
                        "approved": True,
                    }
                }
            },
            confirmed_fields=[
                "application.approved_screening_answers.synthetic_question.value"
            ],
        ),
        authorized=True,
    )
    approved = store.retrieve_field(
        "application.approved_screening_answers.synthetic_question.value",
        authorized_sensitive=True,
    )

    assert pending.status == "unknown"
    assert pending.value is None
    assert approved.status == "known"
    assert approved.value == "Synthetic answer"
    assert approved.confirmed


def test_sensitive_api_requires_auth_and_never_returns_private_values(
    tmp_path: Path,
) -> None:
    app = _profile_app(tmp_path / "data")
    assert _request(app, "POST", "/api/profile", json_body={}, token=PROFILE_TOKEN).status_code == 201

    unauthorized = _request(
        app,
        "PUT",
        "/api/profile/sensitive",
        json_body={"personal": {"full_name": "Synthetic Person"}},
    )
    response = _request(
        app,
        "PUT",
        "/api/profile/sensitive",
        json_body={"personal": {"full_name": "Synthetic Person"}},
        token=PROFILE_TOKEN,
    )
    ordinary_profile = _request(app, "GET", "/api/profile", token=PROFILE_TOKEN)

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.json()["has_sensitive_information"] is True
    assert "Synthetic Person" not in response.text
    assert ordinary_profile.status_code == 200
    assert "Synthetic Person" not in ordinary_profile.text


def test_unconfigured_sensitive_authorization_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FRIDAY_PROFILE_TOKEN", raising=False)
    app = _profile_app(tmp_path / "data", token=None)
    assert _request(app, "POST", "/api/profile", json_body={}).status_code == 401

    response = _request(
        app,
        "PUT",
        "/api/profile/sensitive",
        json_body={"personal": {"full_name": "Synthetic Person"}},
    )

    assert response.status_code == 401


def test_invalid_geographic_weights_are_rejected_by_api(tmp_path: Path) -> None:
    response = _request(
        _profile_app(tmp_path / "data"),
        "POST",
        "/api/profile",
        token=PROFILE_TOKEN,
        json_body={
            "preferences": {"preferred_country_weights": {"Example": 1.5}}
        },
    )

    assert response.status_code == 422


def test_invalid_sensitive_input_is_not_echoed_in_validation_error(
    tmp_path: Path,
) -> None:
    private_marker = "not-an-email-private-marker"
    app = _profile_app(tmp_path / "data")
    response = _request(
        app,
        "POST",
        "/api/profile",
        token=PROFILE_TOKEN,
        json_body={},
    )
    assert response.status_code == 201

    invalid = _request(
        app,
        "PUT",
        "/api/profile/sensitive",
        json_body={"personal": {"email_addresses": [private_marker]}},
        token=PROFILE_TOKEN,
    )

    assert invalid.status_code == 422
    assert private_marker not in invalid.text


def test_profile_deletion_requires_authorized_explicit_confirmation(
    tmp_path: Path,
) -> None:
    app = _profile_app(tmp_path / "data")
    assert _request(app, "POST", "/api/profile", json_body={}, token=PROFILE_TOKEN).status_code == 201

    unauthorized_delete = _request(app, "DELETE", "/api/profile")
    missing_confirmation = _request(
        app,
        "DELETE",
        "/api/profile",
        token=PROFILE_TOKEN,
    )
    deleted = _request(
        app,
        "DELETE",
        "/api/profile",
        token=PROFILE_TOKEN,
        params={"confirm": "true"},
    )

    assert unauthorized_delete.status_code == 401
    assert missing_confirmation.status_code == 400
    assert deleted.status_code == 204
    assert _request(app, "GET", "/api/profile", token=PROFILE_TOKEN).status_code == 404


def test_vault_encrypts_and_decrypts_with_authenticated_encryption(
    tmp_path: Path,
) -> None:
    key_path = tmp_path / "private" / "vault.key"
    vault = Vault(key_path)
    plaintext = b"synthetic private value"
    ciphertext = vault.encrypt(
        plaintext,
        encrypted_data_exists=lambda: False,
        associated_data=b"test-profile-v1",
    )

    assert plaintext not in ciphertext
    assert (
        vault.decrypt(
            ciphertext,
            encrypted_data_exists=lambda: False,
            associated_data=b"test-profile-v1",
        )
        == plaintext
    )


def test_vault_rejects_an_incorrect_key_and_does_not_regenerate_missing_key(
    tmp_path: Path,
) -> None:
    ciphertext = Vault(tmp_path / "first" / "vault.key").encrypt(
        b"synthetic private value",
        encrypted_data_exists=lambda: False,
        associated_data=b"test-profile-v1",
    )
    wrong_vault = Vault(tmp_path / "second" / "vault.key")
    wrong_vault.encrypt(
        b"other value",
        encrypted_data_exists=lambda: False,
        associated_data=b"test-profile-v1",
    )
    with pytest.raises(VaultError):
        wrong_vault.decrypt(
            ciphertext,
            encrypted_data_exists=lambda: False,
            associated_data=b"test-profile-v1",
        )

    store = ProfileStore(tmp_path / "profile")
    store.create_profile(ProfileCreate())
    store.update_sensitive(
        SensitiveProfileUpdate(personal={"full_name": "Synthetic Person"}),
        authorized=True,
    )
    key_path = store.vault.key_path
    key_path.unlink()
    with pytest.raises(VaultError):
        store.get_sensitive(authorized=True)
    assert not key_path.exists()
