from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterator, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field, NonNegativeInt, SecretStr, ValidationError

from backend.vault import Vault

ErrorCode = Literal[
    "authentication", "quota_exhausted", "rate_limited", "limit_unknown",
    "unavailable", "timeout", "invalid_model", "invalid_request", "invalid_response",
    "not_configured", "generation_disabled", "storage_unavailable",
    "routing_paused", "context_limit",
]

_ERRORS: dict[ErrorCode, tuple[int, str]] = {
    "authentication": (422, "The provider rejected the key or denied access."),
    "quota_exhausted": (429, "Provider quota or billing limits are exhausted."),
    "rate_limited": (429, "The provider is limiting request frequency."),
    "limit_unknown": (429, "The provider returned a limit without identifying its cause."),
    "unavailable": (503, "The provider is currently unavailable."),
    "timeout": (504, "The provider did not respond before the deadline."),
    "invalid_model": (422, "The selected model is unavailable or cannot generate content."),
    "invalid_request": (422, "The provider rejected the request. Check model and project settings."),
    "invalid_response": (502, "The provider returned an incomplete or invalid response."),
    "not_configured": (409, "Save a model and an API key first."),
    "generation_disabled": (403, "Model generation is disabled."),
    "storage_unavailable": (503, "AI settings storage is unavailable."),
    "routing_paused": (503, "Model execution is paused until an eligible route is available."),
    "context_limit": (422, "The request exceeds the configured context limit."),
}


class QuotaSnapshot(BaseModel):
    remaining_requests: NonNegativeInt | None = None
    remaining_tokens: NonNegativeInt | None = None
    retry_after_seconds: float | None = Field(default=None, ge=0, le=86400)


class ProviderError(RuntimeError):
    def __init__(self, code: ErrorCode, *, quota: QuotaSnapshot | None = None) -> None:
        self.code = code
        self.quota = quota
        self.status, message = _ERRORS[code]
        super().__init__(message)


class ModelInfo(BaseModel):
    structured: bool = False
    context_tokens: int | None = Field(default=None, gt=0)
    zero_cost_verified: bool = False
    quota: QuotaSnapshot | None = None


class ProviderReply(BaseModel):
    text: str
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    reported_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    quota: QuotaSnapshot | None = None


class ModelProvider(Protocol):
    id: str
    label: str

    def validate_model(self, model: str) -> None: ...

    async def check_connection(self, model: str, credential: SecretStr, timeout: float) -> ModelInfo | None: ...

    async def generate_json(
        self, model: str, credential: SecretStr, timeout: float,
        prompt: str, schema: dict[str, Any],
    ) -> ProviderReply | str: ...


class ProviderSettings(BaseModel):
    provider: str
    label: str
    model: str
    timeout_seconds: int
    has_api_key: bool


class CredentialStore:
    """Keep provider credentials independent of the career profile and its key."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "ai-settings.sqlite3"
        self.vault = Vault(data_dir / "private" / "ai-settings.key")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            connection.row_factory = sqlite3.Row
            try:
                with connection:
                    connection.execute("PRAGMA secure_delete = ON")
                    connection.execute("""
                        CREATE TABLE IF NOT EXISTS provider_settings (
                            provider TEXT PRIMARY KEY, model TEXT NOT NULL,
                            timeout_seconds INTEGER NOT NULL, credential BLOB
                        )
                    """)
                    connection.execute("""
                        CREATE TABLE IF NOT EXISTS gemini_free_tier (
                            id INTEGER PRIMARY KEY CHECK (id = 1), version TEXT NOT NULL
                        )
                    """)
                    yield connection
            finally:
                connection.close()
        except (OSError, sqlite3.Error):
            raise ProviderError("storage_unavailable") from None

    @staticmethod
    def _read(connection: sqlite3.Connection, provider: str) -> sqlite3.Row | None:
        return connection.execute(
            "SELECT model, timeout_seconds, credential FROM provider_settings WHERE provider = ?",
            (provider,),
        ).fetchone()

    def settings(self, provider: ModelProvider) -> ProviderSettings:
        with self._connection() as connection:
            row = self._read(connection, provider.id)
        return ProviderSettings(
            provider=provider.id, label=provider.label,
            model=row["model"] if row else "",
            timeout_seconds=row["timeout_seconds"] if row else 10,
            has_api_key=row is not None and row["credential"] is not None,
        )

    def save(self, provider: ModelProvider, model: str, timeout: int, key: SecretStr | None) -> None:
        provider.validate_model(model)
        if provider.id == "ollama" and key is not None:
            raise ProviderError("invalid_request")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._read(connection, provider.id)
            if provider.id == "gemini" and (current is None or key is not None or
                    current["model"] != model or current["timeout_seconds"] != timeout):
                connection.execute("DELETE FROM gemini_free_tier")
            ciphertext = current["credential"] if current else None
            if key is not None:
                ciphertext = self.vault.encrypt(
                    key.get_secret_value().encode("ascii"),
                    encrypted_data_exists=lambda: connection.execute(
                        "SELECT 1 FROM provider_settings WHERE credential IS NOT NULL LIMIT 1"
                    ).fetchone() is not None,
                    associated_data=self._scope(provider.id),
                )
            connection.execute("""
                INSERT INTO provider_settings (provider, model, timeout_seconds, credential)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET model = excluded.model,
                    timeout_seconds = excluded.timeout_seconds, credential = excluded.credential
                """, (provider.id, model, timeout, ciphertext))

    def remove_key(self, provider: str) -> None:
        with self._connection() as connection:
            if provider == "gemini":
                connection.execute("DELETE FROM gemini_free_tier")
            connection.execute(
                "UPDATE provider_settings SET credential = NULL WHERE provider = ?", (provider,)
            )

    @staticmethod
    def _scope(provider: str) -> bytes:
        return f"friday:ai-credential:v1:{provider}".encode("ascii")

    @staticmethod
    def _version(row: sqlite3.Row) -> str:
        metadata = f'{row["model"]}\0{row["timeout_seconds"]}\0'.encode()
        return sha256(metadata + (row["credential"] or b"")).hexdigest()

    def version(self, provider: str) -> str | None:
        with self._connection() as connection:
            row = self._read(connection, provider)
            return self._version(row) if row else None

    def configured_model(self, provider: str) -> tuple[str, str] | None:
        with self._connection() as connection:
            row = self._read(connection, provider)
            if row is None or (row["credential"] is None and provider != "ollama"):
                return None
            return row["model"], self._version(row)

    def snapshot(self, provider: str) -> tuple[str, int, SecretStr, str]:
        with self._connection() as connection:
            row = self._read(connection, provider)
            if row is None or (row["credential"] is None and provider != "ollama"):
                raise ProviderError("not_configured")
            key = b"" if provider == "ollama" else self.vault.decrypt(
                row["credential"], encrypted_data_exists=lambda: True,
                associated_data=self._scope(provider),
            )
        return row["model"], row["timeout_seconds"], SecretStr(key.decode("ascii")), self._version(row)

    def configured(self, provider: str) -> tuple[str, int, SecretStr]:
        model, timeout, key, _ = self.snapshot(provider)
        return model, timeout, key


_Output = TypeVar("_Output", bound=BaseModel)


def validate_reply(raw: ProviderReply | str, output: type[_Output]) -> _Output:
    try:
        return output.model_validate_json(raw.text if isinstance(raw, ProviderReply) else raw, strict=True)
    except ValidationError:
        raise ProviderError("invalid_response") from None


class ModelGateway:
    def __init__(self, provider: ModelProvider, store: CredentialStore, *, generation_enabled: bool = False) -> None:
        self.provider = provider
        self.store = store
        self.generation_enabled = generation_enabled

    async def generate(self, prompt: str, output: type[_Output]) -> _Output:
        """Validate provider JSON against the caller's schema. Use only caller-supplied context."""
        if not self.generation_enabled:
            raise ProviderError("generation_disabled")
        model, timeout, key = self.store.configured(self.provider.id)
        raw = await self.provider.generate_json(model, key, timeout, prompt, output.model_json_schema())
        return validate_reply(raw, output)
