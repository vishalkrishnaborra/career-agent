from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"


class ConfigurationError(ValueError):
    """Raised when required application configuration is missing or invalid."""


def _read_mapping(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as config_file:
            value = yaml.safe_load(config_file)
    except FileNotFoundError as error:
        raise ConfigurationError(
            f"Required configuration file '{path.name}' is missing."
        ) from error
    except yaml.YAMLError as error:
        raise ConfigurationError(
            f"Configuration file '{path.name}' contains invalid YAML."
        ) from error
    except (OSError, UnicodeError) as error:
        raise ConfigurationError(
            f"Could not read configuration file '{path.name}'."
        ) from error

    if not isinstance(value, dict):
        raise ConfigurationError(
            f"Configuration file '{path.name}' must contain a YAML mapping."
        )
    return value


def _require_mapping(data: dict[str, Any], key: str, section: str) -> dict[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise ConfigurationError(f"'{section}.{key}' must be a mapping.")
    return value


def _require_boolean(data: dict[str, Any], key: str, section: str) -> None:
    if not isinstance(data.get(key), bool):
        raise ConfigurationError(f"'{section}.{key}' must be a boolean.")


def _require_text(data: dict[str, Any], key: str, section: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"'{section}.{key}' must be a non-empty string.")
    return value


def _validate_settings(settings: dict[str, Any]) -> None:
    agent = _require_mapping(settings, "agent", "settings")
    if _require_text(agent, "autonomy_mode", "settings.agent") not in {
        "manual",
        "assisted",
        "autonomous",
    }:
        raise ConfigurationError(
            "'settings.agent.autonomy_mode' must be manual, assisted, or autonomous."
        )
    _require_boolean(
        agent, "require_approval_for_consequential_actions", "settings.agent"
    )
    _require_boolean(agent, "automatic_application_submission", "settings.agent")

    models = _require_mapping(settings, "models", "settings")
    _require_boolean(models, "provider_abstraction", "settings.models")
    _require_text(models, "proposed_primary_provider", "settings.models")
    _require_boolean(models, "byok_required_for_cloud_providers", "settings.models")
    _require_boolean(models, "paid_model_usage", "settings.models")

    scheduler = _require_mapping(settings, "scheduler", "settings")
    _require_boolean(scheduler, "enabled", "settings.scheduler")
    _require_mapping(settings, "integrations", "settings")
    _require_mapping(settings, "security", "settings")


def load_public_branding(config_dir: Path = CONFIG_DIR) -> dict[str, str]:
    """Validate application configuration and return only public branding fields."""
    config_dir = Path(config_dir)
    branding = _read_mapping(config_dir / "branding.yaml")
    settings = _read_mapping(config_dir / "settings.yaml")

    display_name = _require_text(branding, "display_name", "branding")
    description = _require_text(branding, "description", "branding")
    _validate_settings(settings)

    return {"display_name": display_name, "description": description}


def load_job_matching_defaults() -> dict[str, Any]:
    return _read_mapping(CONFIG_DIR / "job-matching.yaml")
