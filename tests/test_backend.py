import asyncio
import shutil
from pathlib import Path

import httpx
import pytest
import yaml

from backend.config import CONFIG_DIR, ConfigurationError, load_public_branding
from backend.main import create_app


def _get(app, path: str) -> httpx.Response:
    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            return await client.get(path)

    return asyncio.run(request())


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
