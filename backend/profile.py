from __future__ import annotations

import json
import math
import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Generator, Literal
from uuid import uuid4

from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from backend.vault import Vault, VaultError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
SCHEMA_VERSION = 2
_ASSOCIATED_DATA = b"friday-profile-v1"
_SENSITIVE_SECTIONS = {"personal", "application"}
_PUBLIC_SECTIONS = {"professional", "preferences"}
_UNKNOWN = object()


class ProfileStorageError(RuntimeError):
    """Raised when profile storage cannot safely continue."""


class ProfileNotFoundError(LookupError):
    """Raised when no profile exists."""


class ProfileAlreadyExistsError(RuntimeError):
    """Raised when a second single-user profile is created."""


class ProfileDataError(ValueError):
    """Raised when a profile update is inconsistent with stored data."""


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _datetime_now() -> datetime:
    return datetime.now(UTC)


class EvidenceReference(StrictModel):
    source_type: Literal[
        "manual",
        "uploaded_document",
        "professional_link",
        "github",
        "ai_extraction",
    ]
    source_id: str | None = Field(default=None, max_length=200)
    source_url: AnyHttpUrl | None = None
    excerpt: str | None = Field(default=None, max_length=2000)
    recorded_at: datetime = Field(default_factory=_datetime_now)

    @model_validator(mode="after")
    def validate_source_reference(self) -> EvidenceReference:
        if self.source_type == "uploaded_document" and not self.source_id:
            raise ValueError("Uploaded document evidence requires a document ID.")
        if (
            self.source_type in {"professional_link", "github"}
            and self.source_id is None
            and self.source_url is None
        ):
            raise ValueError("Professional link evidence requires a source reference.")
        return self


class ProfessionalEntryMetadata(StrictModel):
    record_id: str = Field(default_factory=lambda: str(uuid4()))
    created_at: datetime = Field(default_factory=_datetime_now)
    updated_at: datetime = Field(default_factory=_datetime_now)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class ProfessionalRecord(StrictModel):
    provenance: ProfessionalEntryMetadata = Field(
        default_factory=ProfessionalEntryMetadata
    )


class Address(StrictModel):
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None


class WorkAuthorization(StrictModel):
    country: str
    authorized: bool | None = None
    sponsorship_required: bool | None = None
    visa_type: str | None = None
    expires_on: date | None = None


class PersonalInformation(StrictModel):
    full_name: str | None = None
    preferred_name: str | None = None
    email_addresses: list[str] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    residential_address: Address | None = None
    permanent_address: Address | None = None
    country_of_residence: str | None = None
    citizenship: list[str] = Field(default_factory=list)
    work_authorization: list[WorkAuthorization] = Field(default_factory=list)
    visa_sponsorship_requirements: dict[str, str] = Field(default_factory=dict)

    @field_validator("email_addresses")
    @classmethod
    def validate_email_addresses(cls, values: list[str]) -> list[str]:
        for value in values:
            if (
                not value.strip()
                or "@" not in value
                or any(character.isspace() for character in value)
            ):
                raise ValueError("Email address is invalid.")
        return values


class Skill(ProfessionalRecord):
    name: str
    category: Literal[
        "technical",
        "interpersonal",
        "programming_language",
        "framework",
        "development_tool",
        "hardware_tool",
        "engineering_tool",
        "other",
    ] = "technical"
    proficiency: Literal["beginner", "intermediate", "advanced", "expert"] | None = None
    experience_level: Literal[
        "studied", "used_with_assistance", "independent"
    ] | None = None
    years_experience: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class Education(ProfessionalRecord):
    university: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    graduation_date: date | None = None
    currently_enrolled: bool | None = None
    gpa: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    grading_scale: str | None = None
    relevant_coursework: list[str] = Field(default_factory=list)


class ProfessionalMetric(StrictModel):
    dimension: Literal["time", "speed", "scale", "volume", "accuracy", "efficiency", "reliability"]
    value: str = Field(strict=True, pattern=r"^[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?$", max_length=24)
    unit: str = Field(min_length=1, max_length=40)
    measurement: str = Field(min_length=1, max_length=120)
    outcome: str = Field(min_length=1, max_length=160)
    action: str = Field(min_length=1, max_length=160)

    @field_validator("unit", "measurement", "outcome", "action")
    @classmethod
    def clean_text(cls, text):
        text = " ".join(text.split())
        if not text or any(ord(char) < 32 or 0x7f <= ord(char) < 0xa0 or 0xd800 <= ord(char) <= 0xdfff for char in text):
            raise ValueError("Use readable metric wording.")
        return text

    def accomplishment(self):
        quantity = self.value + ("" if self.unit in ("%", "×") else " ") + self.unit
        return f"{self.outcome.rstrip('.')} as measured by {quantity} {self.measurement.rstrip('.')}, by {self.action.rstrip('.')}."


class Experience(ProfessionalRecord):
    kind: Literal["work", "internship", "research"]
    organization: str
    title: str | None = None
    location: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    currently_working: bool | None = None
    summary: str | None = None
    accomplishments: list[str] = Field(default_factory=list)
    metrics: list[ProfessionalMetric] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def validate_date_range(self) -> Experience:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Experience end date cannot be before its start date.")
        return self


class Project(ProfessionalRecord):
    name: str
    summary: str | None = None
    technologies: list[str] = Field(default_factory=list)
    url: AnyHttpUrl | None = None
    start_date: date | None = None
    end_date: date | None = None
    metrics: list[ProfessionalMetric] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)


class Certification(ProfessionalRecord):
    name: str
    issuer: str | None = None
    issued_on: date | None = None
    expires_on: date | None = None


class Award(ProfessionalRecord):
    name: str
    issuer: str | None = None
    awarded_on: date | None = None
    details: str | None = None


class Language(ProfessionalRecord):
    name: str
    proficiency: str | None = None


class ProfessionalLinks(ProfessionalRecord):
    linkedin: AnyHttpUrl | None = None
    github: AnyHttpUrl | None = None
    portfolio: AnyHttpUrl | None = None


class LeadershipActivity(ProfessionalRecord):
    name: str
    kind: Literal["leadership", "extracurricular"]
    organization: str | None = None
    title: str | None = None
    summary: str | None = None
    start_date: date | None = None
    end_date: date | None = None


class ProfessionalAchievement(ProfessionalRecord):
    name: str
    issuer: str | None = None
    achieved_on: date | None = None
    details: str | None = None
    metrics: list[ProfessionalMetric] = Field(default_factory=list, max_length=8, exclude_if=lambda value: not value)


class ProfessionalProfile(StrictModel):
    summary: str | None = None
    summary_provenance: ProfessionalEntryMetadata = Field(
        default_factory=ProfessionalEntryMetadata
    )
    education: list[Education] = Field(default_factory=list)
    skills: list[Skill] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    awards: list[Award] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    leadership: list[LeadershipActivity] = Field(default_factory=list)
    achievements: list[ProfessionalAchievement] = Field(default_factory=list)
    links: ProfessionalLinks = Field(default_factory=ProfessionalLinks)


class CompensationExpectation(StrictModel):
    minimum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    maximum: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: str | None = None
    interval: Literal["hour", "month", "year"] | None = None

    @model_validator(mode="after")
    def validate_range(self) -> CompensationExpectation:
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("Minimum compensation cannot exceed maximum compensation.")
        return self


class CareerPreferences(StrictModel):
    target_roles: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    preferred_country_weights: dict[str, float] = Field(default_factory=dict)
    preferred_locations: list[str] = Field(default_factory=list)
    work_modes: list[Literal["remote", "hybrid", "on_site"]] = Field(
        default_factory=list
    )
    compensation: CompensationExpectation = Field(
        default_factory=CompensationExpectation
    )
    preferred_companies: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    availability_date: date | None = None
    relocation_preference: Literal["yes", "no", "open_to_relocation"] | None = None
    minimum_experience_years: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    maximum_experience_years: float | None = Field(
        default=None, ge=0, allow_inf_nan=False
    )
    seniority_preferences: list[str] = Field(default_factory=list)

    @field_validator("preferred_country_weights")
    @classmethod
    def validate_country_weights(cls, weights: dict[str, float]) -> dict[str, float]:
        normalized: dict[str, float] = {}
        for country, weight in weights.items():
            name = country.strip()
            if not name or not math.isfinite(weight) or not 0 <= weight <= 1:
                raise ValueError("Country weights must use a country name and a value from 0 to 1.")
            if name in normalized:
                raise ValueError("Country names must be unique after trimming.")
            normalized[name] = weight
        return normalized

    @model_validator(mode="after")
    def validate_experience_range(self) -> CareerPreferences:
        if (
            self.minimum_experience_years is not None
            and self.maximum_experience_years is not None
            and self.minimum_experience_years > self.maximum_experience_years
        ):
            raise ValueError("Minimum experience cannot exceed maximum experience.")
        return self


class ApprovedAnswer(StrictModel):
    value: str
    approved: bool = False


class ApplicationInformation(StrictModel):
    reusable_answers: dict[str, str] = Field(default_factory=dict)
    approved_screening_answers: dict[str, ApprovedAnswer] = Field(
        default_factory=dict
    )
    confirmed_personal_information: dict[str, str] = Field(default_factory=dict)


class ProfilePublicData(StrictModel):
    professional: ProfessionalProfile = Field(default_factory=ProfessionalProfile)
    preferences: CareerPreferences = Field(default_factory=CareerPreferences)


class ProfileCreate(ProfilePublicData):
    confirmed_fields: list[str] = Field(default_factory=list)


class ProfilePatch(StrictModel):
    professional: ProfessionalProfile | None = None
    preferences: CareerPreferences | None = None
    confirmed_fields: list[str] = Field(default_factory=list)


class SensitiveProfileData(StrictModel):
    personal: PersonalInformation = Field(default_factory=PersonalInformation)
    application: ApplicationInformation = Field(
        default_factory=ApplicationInformation
    )


class SensitiveProfileUpdate(StrictModel):
    personal: PersonalInformation | None = None
    application: ApplicationInformation | None = None
    confirmed_fields: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_sensitive_section(self) -> SensitiveProfileUpdate:
        if not ({"personal", "application"} & self.model_fields_set):
            raise ValueError("Provide personal or application information to update.")
        return self


class ProfileView(StrictModel):
    professional: ProfessionalProfile
    preferences: CareerPreferences
    confirmed_fields: list[str]
    has_sensitive_information: bool
    created_at: datetime
    updated_at: datetime


class RetrievedField(StrictModel):
    path: str
    status: Literal["known", "unknown"]
    confirmed: bool
    value: Any | None = None


def _is_present(value: Any) -> bool:
    if value is _UNKNOWN or value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list)):
        return bool(value)
    return True


def _merge_dicts(original: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    merged = dict(original)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def _leaf_paths(value: Any, prefix: str = "") -> set[str]:
    if isinstance(value, dict):
        return {
            path
            for key, item in value.items()
            for path in _leaf_paths(item, f"{prefix}.{key}".strip("."))
        }
    return {prefix} if prefix else set()


def _paths_overlap(first: str, second: str) -> bool:
    return (
        first == second
        or first.startswith(second + ".")
        or second.startswith(first + ".")
    )


def _lookup_path(data: dict[str, Any], path: str) -> Any:
    parts = path.split(".")
    if len(parts) < 2:
        raise ProfileDataError("Request a specific profile field.")
    value: Any = data
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdecimal():
            index = int(part)
            if index >= len(value):
                return _UNKNOWN
            value = value[index]
        else:
            return _UNKNOWN
    return value


def _has_values(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_has_values(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_values(item) for item in value)
    return value is not None and value != ""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class ProfileStore:
    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self.data_dir = Path(data_dir)
        self.database_path = self.data_dir / "profile.sqlite3"
        self.vault = Vault(self.data_dir / "private" / "vault.key")

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.database_path, timeout=5)
        except (OSError, sqlite3.Error) as error:
            raise ProfileStorageError("Profile storage is unavailable.") from error
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA secure_delete = ON")
            self._ensure_schema(connection)
            yield connection
            connection.commit()
        except sqlite3.Error as error:
            connection.rollback()
            raise ProfileStorageError("Profile storage is unavailable.") from error
        finally:
            connection.close()

    @staticmethod
    def _ensure_schema(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise ProfileStorageError("Profile database version is not supported.")
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
            ("table", "profile"),
        ).fetchone()
        if version == 0:
            if table_exists:
                raise ProfileStorageError("Profile database schema is not recognized.")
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
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version == 1:
            if not table_exists:
                raise ProfileStorageError("Profile database schema is incomplete.")
            ProfileStore._migrate_schema_v1(connection)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif not table_exists:
            raise ProfileStorageError("Profile database schema is incomplete.")

    @staticmethod
    def _migrate_schema_v1(connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT id, public_json, created_at, updated_at FROM profile"
        ).fetchall()
        try:
            for row in rows:
                public = json.loads(row["public_json"])
                professional = public.get("professional")
                if not isinstance(professional, dict):
                    raise ValueError
                legacy_provenance = {
                    "record_id": str(uuid4()),
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "evidence": [],
                }
                for collection in (
                    "education",
                    "skills",
                    "experience",
                    "projects",
                    "certifications",
                    "awards",
                    "languages",
                    "leadership",
                    "achievements",
                ):
                    entries = professional.setdefault(collection, [])
                    if not isinstance(entries, list):
                        raise ValueError
                    for entry in entries:
                        if not isinstance(entry, dict):
                            raise ValueError
                        entry.setdefault(
                            "provenance", dict(legacy_provenance, record_id=str(uuid4()))
                        )
                professional.setdefault(
                    "summary_provenance", dict(legacy_provenance)
                )
                links = professional.setdefault("links", {})
                if not isinstance(links, dict):
                    raise ValueError
                links.setdefault("provenance", dict(legacy_provenance))
                connection.execute(
                    "UPDATE profile SET public_json = ? WHERE id = ?",
                    (
                        json.dumps(public, separators=(",", ":"), sort_keys=True),
                        row["id"],
                    ),
                )
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
            raise ProfileStorageError(
                "Existing profile data could not be migrated safely."
            ) from error

    def _read_row(self, connection: sqlite3.Connection) -> sqlite3.Row | None:
        return connection.execute(
            "SELECT public_json, sensitive_ciphertext, confirmed_fields, "
            "created_at, updated_at FROM profile WHERE id = ?",
            (1,),
        ).fetchone()

    @staticmethod
    def _public_data(row: sqlite3.Row) -> dict[str, Any]:
        try:
            value = json.loads(row["public_json"])
            return ProfilePublicData.model_validate(value).model_dump(mode="json")
        except (json.JSONDecodeError, ValidationError, TypeError) as error:
            raise ProfileStorageError("Stored profile data is invalid.") from error

    @staticmethod
    def _confirmed_fields(row: sqlite3.Row) -> set[str]:
        try:
            fields = json.loads(row["confirmed_fields"])
            if not isinstance(fields, list) or not all(
                isinstance(field, str) for field in fields
            ):
                raise ValueError
            return set(fields)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise ProfileStorageError("Stored profile metadata is invalid.") from error

    def _validated_confirmations(
        self, data: dict[str, Any], paths: list[str], allowed_sections: set[str]
    ) -> set[str]:
        confirmed: set[str] = set()
        for path in paths:
            section = path.partition(".")[0]
            if section not in allowed_sections:
                raise ProfileDataError("A confirmed field is not available in this update.")
            if not _is_present(_lookup_path(data, path)):
                raise ProfileDataError("Only provided fields can be confirmed.")
            confirmed.add(path)
        return confirmed

    @staticmethod
    def _apply_confirmations(
        existing: set[str],
        changed_paths: set[str],
        requested: set[str],
    ) -> list[str]:
        remaining = {
            field
            for field in existing
            if not any(_paths_overlap(field, changed) for changed in changed_paths)
        }
        return sorted(remaining | requested)

    def create_profile(self, payload: ProfileCreate) -> ProfileView:
        public = ProfilePublicData(
            professional=payload.professional,
            preferences=payload.preferences,
        )
        public_data = public.model_dump(mode="json")
        confirmed = self._validated_confirmations(
            public_data, payload.confirmed_fields, _PUBLIC_SECTIONS
        )
        now = _now()
        try:
            with self._connection() as connection:
                if self._read_row(connection) is not None:
                    raise ProfileAlreadyExistsError("A profile already exists.")
                connection.execute(
                    "INSERT INTO profile "
                    "(id, public_json, sensitive_ciphertext, confirmed_fields, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        1,
                        json.dumps(public_data, separators=(",", ":"), sort_keys=True),
                        None,
                        json.dumps(sorted(confirmed)),
                        now,
                        now,
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise ProfileAlreadyExistsError("A profile already exists.") from error
        profile = self.get_profile()
        if profile is None:
            raise ProfileStorageError("Profile could not be retrieved after creation.")
        return profile

    @staticmethod
    def _hide_evidence(public: dict[str, Any]) -> None:
        professional = public["professional"]
        provenance_items = [
            professional["summary_provenance"],
            professional["links"]["provenance"],
        ]
        for collection in (
            "education",
            "skills",
            "experience",
            "projects",
            "certifications",
            "awards",
            "languages",
            "leadership",
            "achievements",
        ):
            provenance_items.extend(
                record["provenance"] for record in professional[collection]
            )
        for provenance in provenance_items:
            provenance["evidence"] = []

    def get_profile(
        self, *, include_evidence: bool = False
    ) -> ProfileView | None:
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None:
                return None
            public = self._public_data(row)
            if not include_evidence:
                self._hide_evidence(public)
            confirmed = sorted(
                field
                for field in self._confirmed_fields(row)
                if field.partition(".")[0] in _PUBLIC_SECTIONS
            )
            return ProfileView(
                professional=public["professional"],
                preferences=public["preferences"],
                confirmed_fields=confirmed,
                has_sensitive_information=row["sensitive_ciphertext"] is not None,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def get_confirmed_fields(self, *, authorized: bool = False) -> list[str]:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None:
                raise ProfileNotFoundError("Profile has not been created.")
            return sorted(self._confirmed_fields(row))

    def update_profile(self, payload: ProfilePatch) -> ProfileView:
        patch = payload.model_dump(
            mode="json", exclude_unset=True, exclude={"confirmed_fields"}
        )
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None:
                raise ProfileNotFoundError("Profile has not been created.")
            current = self._public_data(row)
            changed_paths = _leaf_paths(patch)
            preferences = patch.get("preferences", {})
            if "preferred_country_weights" in preferences:
                current["preferences"]["preferred_country_weights"] = {}
                changed_paths.add("preferences.preferred_country_weights")
            try:
                updated = ProfilePublicData.model_validate(
                    _merge_dicts(current, patch)
                ).model_dump(mode="json")
            except ValidationError as error:
                raise ProfileDataError("Profile fields are inconsistent.") from error
            requested = self._validated_confirmations(
                updated, payload.confirmed_fields, _PUBLIC_SECTIONS
            )
            confirmed = self._apply_confirmations(
                self._confirmed_fields(row),
                changed_paths,
                requested,
            )
            connection.execute(
                "UPDATE profile SET public_json = ?, confirmed_fields = ?, "
                "updated_at = ? WHERE id = ?",
                (
                    json.dumps(updated, separators=(",", ":"), sort_keys=True),
                    json.dumps(confirmed),
                    _now(),
                    1,
                ),
            )
        profile = self.get_profile()
        if profile is None:
            raise ProfileStorageError("Profile could not be retrieved after update.")
        return profile

    def _has_encrypted_profile(self) -> bool:
        if not self.database_path.exists():
            return False
        with self._connection() as connection:
            row = self._read_row(connection)
            return row is not None and row["sensitive_ciphertext"] is not None

    def _encrypt_sensitive(self, data: dict[str, Any]) -> bytes:
        plaintext = json.dumps(
            data, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        return self.vault.encrypt(
            plaintext,
            encrypted_data_exists=self._has_encrypted_profile,
            associated_data=_ASSOCIATED_DATA,
        )

    def _decrypt_sensitive(self, ciphertext: bytes) -> dict[str, Any]:
        try:
            plaintext = self.vault.decrypt(
                ciphertext,
                encrypted_data_exists=self._has_encrypted_profile,
                associated_data=_ASSOCIATED_DATA,
            )
            data = json.loads(plaintext)
            return SensitiveProfileData.model_validate(data).model_dump(mode="json")
        except (json.JSONDecodeError, ValidationError, TypeError) as error:
            raise VaultError(
                "Sensitive profile data could not be decrypted; restore its original key."
            ) from error

    def get_sensitive(self, *, authorized: bool = False) -> SensitiveProfileData:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None:
                raise ProfileNotFoundError("Profile has not been created.")
            ciphertext = row["sensitive_ciphertext"]
            if ciphertext is None:
                return SensitiveProfileData()
            return SensitiveProfileData.model_validate(
                self._decrypt_sensitive(ciphertext)
            )

    def confirmed_work_authorizations(self, *, authorized: bool = False) -> list[WorkAuthorization]:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        path = "personal.work_authorization"
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None or row["sensitive_ciphertext"] is None:
                return []
            fields = self._confirmed_fields(row)
            if not any(field == path or field.startswith(f"{path}.") for field in fields):
                return []
            private = self._decrypt_sensitive(row["sensitive_ciphertext"])
            entries = _lookup_path(private, path)
            if not isinstance(entries, list):
                return []
            records = []
            for index, entry in enumerate(entries):
                prefix = f"{path}.{index}"
                def confirmed(key: str) -> bool:
                    return bool(fields & {path, prefix, f"{prefix}.{key}"})
                if not isinstance(entry, dict) or not entry.get("country") or not confirmed("country"):
                    continue
                values = {key: entry[key] for key in ("country", "authorized", "sponsorship_required", "expires_on")
                          if key in entry and confirmed(key)}
                if entry.get("expires_on") and not confirmed("expires_on"):
                    values.pop("authorized", None)
                    values.pop("sponsorship_required", None)
                records.append(WorkAuthorization.model_validate(values))
            return records

    def confirmed_application_values(self, paths: tuple[str, ...], *, authorized: bool = False) -> dict[str, Any]:
        """Read confirmed personal fields and their values from the same vault snapshot."""
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None or row["sensitive_ciphertext"] is None:
                return {}
            confirmed = self._confirmed_fields(row)
            data = self._decrypt_sensitive(row["sensitive_ciphertext"])
            values = {}
            for path in paths:
                if not path.startswith("personal."):
                    raise ProfileDataError("Request a confirmed personal field.")
                value = _lookup_path(data, path)
                if not _is_present(value):
                    continue
                if isinstance(value, list):
                    whole = path in confirmed
                    items = [item for index, item in enumerate(value)
                             if (whole or f"{path}.{index}" in confirmed) and _is_present(item)]
                    if items:
                        values[path] = items
                elif path in confirmed or any(path.startswith(field + ".") for field in confirmed):
                    values[path] = value
            return values

    def save_work_authorization(self, record: WorkAuthorization, country_key, *, authorized: bool = False) -> None:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        path = "personal.work_authorization"
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._read_row(connection)
            if row is None:
                raise ProfileNotFoundError("Create a profile before saving work authorization.")
            data = self._decrypt_sensitive(row["sensitive_ciphertext"]) if row["sensitive_ciphertext"] else {}
            personal = data.setdefault("personal", {})
            records = personal.setdefault("work_authorization", [])
            index = next((i for i, item in enumerate(records) if country_key(item["country"]) == country_key(record.country)), len(records))
            confirmed = self._confirmed_fields(row)
            if path in confirmed:
                confirmed.remove(path)
                confirmed.update(f"{path}.{i}" for i in range(len(records)))
            entry = record.model_dump(mode="json", exclude={"visa_type"})
            prefix = f"{path}.{index}"
            if index < len(records):
                if prefix in confirmed and records[index].get("visa_type"):
                    confirmed.add(f"{prefix}.visa_type")
                records[index].update(entry)
            else:
                records.append(entry)
            confirmed = self._apply_confirmations(
                confirmed, {f"{prefix}.{key}" for key in entry},
                {f"{prefix}.{key}" for key, value in entry.items() if value is not None},
            )
            ciphertext = self._encrypt_sensitive(SensitiveProfileData.model_validate(data).model_dump(mode="json"))
            connection.execute(
                "UPDATE profile SET sensitive_ciphertext = ?, confirmed_fields = ?, updated_at = ? WHERE id = 1",
                (ciphertext, json.dumps(confirmed), _now()),
            )

    def update_sensitive(
        self,
        payload: SensitiveProfileUpdate,
        *,
        authorized: bool = False,
    ) -> ProfileView:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        patch = payload.model_dump(
            mode="json", exclude_unset=True, exclude={"confirmed_fields"}
        )
        with self._connection() as connection:
            row = self._read_row(connection)
            if row is None:
                raise ProfileNotFoundError("Profile has not been created.")
            current = (
                self._decrypt_sensitive(row["sensitive_ciphertext"])
                if row["sensitive_ciphertext"] is not None
                else SensitiveProfileData().model_dump(mode="json")
            )
            try:
                updated = SensitiveProfileData.model_validate(
                    _merge_dicts(current, patch)
                ).model_dump(mode="json")
            except ValidationError as error:
                raise ProfileDataError("Sensitive profile fields are inconsistent.") from error
            requested = self._validated_confirmations(
                updated, payload.confirmed_fields, _SENSITIVE_SECTIONS
            )
            confirmed = self._apply_confirmations(
                self._confirmed_fields(row),
                _leaf_paths(patch),
                requested,
            )
            ciphertext = (
                self._encrypt_sensitive(updated) if _has_values(updated) else None
            )
            connection.execute(
                "UPDATE profile SET sensitive_ciphertext = ?, confirmed_fields = ?, "
                "updated_at = ? WHERE id = ?",
                (
                    ciphertext,
                    json.dumps(confirmed),
                    _now(),
                    1,
                ),
            )
        profile = self.get_profile()
        if profile is None:
            raise ProfileStorageError("Profile could not be retrieved after update.")
        return profile

    def retrieve_field(
        self, path: str, *, authorized_sensitive: bool = False
    ) -> RetrievedField:
        section = path.partition(".")[0]
        if section not in _PUBLIC_SECTIONS | _SENSITIVE_SECTIONS:
            raise ProfileDataError("Unknown profile field.")
        if section in _SENSITIVE_SECTIONS and not authorized_sensitive:
            raise PermissionError("Sensitive profile access is not authorized.")

        profile = self.get_profile()
        if profile is None:
            raise ProfileNotFoundError("Profile has not been created.")
        if section in _SENSITIVE_SECTIONS:
            section_data = self.get_sensitive(authorized=True).model_dump(mode="json")
            all_data = section_data
            confirmed_fields: set[str]
            with self._connection() as connection:
                row = self._read_row(connection)
                if row is None:
                    raise ProfileNotFoundError("Profile has not been created.")
                confirmed_fields = self._confirmed_fields(row)
        else:
            public = {
                "professional": profile.professional.model_dump(mode="json"),
                "preferences": profile.preferences.model_dump(mode="json"),
            }
            all_data = public
            confirmed_fields = set(profile.confirmed_fields)

        value = _lookup_path(all_data, path)
        if section == "application":
            parts = path.split(".")
            if len(parts) >= 3 and parts[1] == "approved_screening_answers":
                answer = all_data.get("application", {}).get(
                    "approved_screening_answers", {}
                ).get(parts[2], {})
                if not answer.get("approved", False):
                    return RetrievedField(
                        path=path, status="unknown", confirmed=False
                    )

        present = _is_present(value)
        return RetrievedField(
            path=path,
            status="known" if present else "unknown",
            confirmed=present and path in confirmed_fields,
            value=value if present else None,
        )

    def delete_profile(
        self, *, authorized: bool = False, confirmed: bool = False
    ) -> bool:
        if not authorized:
            raise PermissionError("Sensitive profile access is not authorized.")
        if not confirmed:
            raise ValueError("Explicit confirmation is required to delete the profile.")
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM profile WHERE id = ?", (1,))
            return cursor.rowcount == 1
