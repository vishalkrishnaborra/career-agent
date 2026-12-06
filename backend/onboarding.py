from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Generator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.documents import DocumentCandidate, DocumentStore, conflicts_with_confirmed_value
from backend.knowledge import KnowledgeBase
from backend.profile import ProfileStore, _is_present, _lookup_path

OnboardingStep = Literal["personal", "professional", "preferences", "documents", "review"]
_STEPS: tuple[OnboardingStep, ...] = ("personal", "professional", "preferences", "documents", "review")
_REQUIRED = {
    "personal": ("personal.full_name", "personal.email_addresses", "personal.country_of_residence"),
    "preferences": ("preferences.target_roles", "preferences.employment_types", "preferences.work_modes"),
}
_OPTIONAL = (
    "personal.preferred_name", "personal.phone_numbers", "personal.residential_address",
    "personal.permanent_address", "personal.citizenship", "personal.work_authorization",
    "preferences.industries", "preferences.preferred_country_weights",
    "preferences.preferred_locations", "preferences.compensation",
    "preferences.preferred_companies", "preferences.excluded_companies",
    "preferences.availability_date", "preferences.relocation_preference",
    "preferences.minimum_experience_years", "preferences.maximum_experience_years",
    "preferences.seniority_preferences",
)


class OnboardingError(RuntimeError):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


class OnboardingState(BaseModel):
    current_step: OnboardingStep = "personal"
    completed_steps: list[OnboardingStep] = Field(default_factory=list)
    skipped_optional_fields: list[str] = Field(default_factory=list)
    onboarding_complete: bool = False


class _StoredState(OnboardingState):
    confirmed_profile_revision: str | None = None


class DocumentReviewItem(BaseModel):
    document_id: str
    candidate_id: str
    field: str
    conflict: bool


class QualificationReviewItem(BaseModel):
    entry_id: str
    category: str
    label: str


class ReviewReport(BaseModel):
    missing_required: list[str]
    missing_optional: list[str]
    pending_documents: list[DocumentReviewItem]
    unconfirmed: list[QualificationReviewItem]
    can_complete: bool


class FinalConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]


def _has_value(value: object) -> bool:
    if isinstance(value, dict):
        return any(_has_value(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_value(item) for item in value)
    return _is_present(value)


class OnboardingStore:
    """Store progress and validate the profile using the existing local stores."""

    def __init__(self, profile: ProfileStore, documents: DocumentStore, knowledge: KnowledgeBase) -> None:
        self.profile = profile
        self.documents = documents
        self.knowledge = knowledge

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        try:
            with self.profile._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS onboarding (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        state_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS clear_onboarding_on_profile_delete
                    AFTER DELETE ON profile BEGIN
                        DELETE FROM onboarding WHERE id = OLD.id;
                    END
                    """
                )
                yield connection
        except sqlite3.Error as error:
            raise OnboardingError("Onboarding storage is unavailable.", 503) from error

    @staticmethod
    def _read_state(connection: sqlite3.Connection) -> _StoredState:
        row = connection.execute("SELECT state_json FROM onboarding WHERE id = 1").fetchone()
        try:
            state = _StoredState.model_validate_json(row["state_json"]) if row else _StoredState()
        except ValidationError as error:
            raise OnboardingError("Stored onboarding progress is invalid.", 503) from error
        if state.onboarding_complete:
            profile = connection.execute("SELECT updated_at FROM profile WHERE id = 1").fetchone()
            state.onboarding_complete = (
                profile is not None and state.confirmed_profile_revision == profile["updated_at"]
            )
        return state

    @staticmethod
    def _write_state(connection: sqlite3.Connection, state: _StoredState) -> OnboardingState:
        connection.execute(
            """
            INSERT INTO onboarding (id, state_json, updated_at) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state_json = excluded.state_json,
                updated_at = excluded.updated_at
            """,
            (state.model_dump_json(), datetime.now(UTC).isoformat()),
        )
        return OnboardingState.model_validate(state.model_dump())

    def get_state(self) -> OnboardingState:
        with self._connection() as connection:
            return OnboardingState.model_validate(self._read_state(connection).model_dump())

    def update_step(self, step: OnboardingStep) -> OnboardingState:
        with self._connection() as connection:
            state = self._read_state(connection)
            state.current_step = step
            return self._write_state(connection, state)

    def complete_step(self, step: OnboardingStep) -> OnboardingState:
        if step == "review":
            raise OnboardingError("Use final confirmation to complete onboarding.")
        with self.documents.pending_candidates() as pending, self._connection() as connection:
            state = self._read_state(connection)
            report = self._review(state, pending)
            missing = {
                "personal": any(path.startswith("personal.") for path in report.missing_required),
                "preferences": any(path.startswith("preferences.") for path in report.missing_required),
                "professional": "professional" in report.missing_required,
                "documents": bool(report.pending_documents),
            }
            if missing[step]:
                raise OnboardingError("Review the outstanding items before continuing.")
            if step not in state.completed_steps:
                state.completed_steps.append(step)
            state.current_step = _STEPS[_STEPS.index(step) + 1]
            return self._write_state(connection, state)

    def skip_fields(self, fields: list[str]) -> OnboardingState:
        if set(fields).difference(_OPTIONAL):
            raise OnboardingError("Only recognized optional fields can be skipped.", 422)
        with self._connection() as connection:
            state = self._read_state(connection)
            state.skipped_optional_fields = sorted(set(state.skipped_optional_fields).union(fields))
            return self._write_state(connection, state)

    def finalize(self) -> OnboardingState:
        with self.documents.pending_candidates() as pending, self._connection() as connection:
            state = self._read_state(connection)
            if not self._review(state, pending).can_complete:
                raise OnboardingError("Resolve the outstanding review items before confirming.")
            profile = connection.execute("SELECT updated_at FROM profile WHERE id = 1").fetchone()
            state.confirmed_profile_revision = profile["updated_at"]
            state.onboarding_complete = True
            state.current_step = "review"
            state.completed_steps = list(_STEPS[:-1])
            return self._write_state(connection, state)

    def reopen(self) -> OnboardingState:
        with self._connection() as connection:
            state = self._read_state(connection)
            state.onboarding_complete = False
            state.confirmed_profile_revision = None
            state.current_step = "review"
            return self._write_state(connection, state)

    def get_review(self) -> ReviewReport:
        with self.documents.pending_candidates() as pending, self._connection() as connection:
            return self._review(self._read_state(connection), pending)

    def _review(self, state: OnboardingState, pending: list[DocumentCandidate]) -> ReviewReport:
        profile = self.profile.get_profile()
        values = profile.model_dump(mode="json") if profile else {}
        if profile and profile.has_sensitive_information:
            private = self.profile.get_sensitive(authorized=True)
            values["personal"] = private.personal.model_dump(mode="json")

        missing_required = [
            path for paths in _REQUIRED.values() for path in paths
            if not _has_value(_lookup_path(values, path))
        ]
        missing_optional = [
            path for path in _OPTIONAL
            if path not in state.skipped_optional_fields and not _has_value(_lookup_path(values, path))
        ]
        entries = self.knowledge.retrieve() if profile else []
        if not entries:
            missing_required.append("professional")
        unconfirmed = [
            QualificationReviewItem(
                entry_id=entry.entry_id,
                category=entry.category,
                label=next(
                    (str(entry.data[key]) for key in ("name", "title", "role", "institution")
                     if entry.data.get(key)),
                    entry.category.capitalize(),
                ),
            )
            for entry in entries if entry.confirmation_status == "unconfirmed"
        ]
        pending_documents = [
            DocumentReviewItem(
                document_id=candidate.document_id,
                candidate_id=candidate.candidate_id,
                field=candidate.field,
                conflict=conflicts_with_confirmed_value(
                    candidate.field, candidate.value, _lookup_path(values, candidate.field),
                    profile.confirmed_fields if profile else [],
                ),
            )
            for candidate in pending
        ]
        return ReviewReport(
            missing_required=missing_required,
            missing_optional=missing_optional,
            pending_documents=pending_documents,
            unconfirmed=unconfirmed,
            can_complete=not (missing_required or pending_documents or unconfirmed),
        )
