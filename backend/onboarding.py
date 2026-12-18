from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Generator, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.documents import DocumentCandidate, DocumentStore, conflicts_with_confirmed_value
from backend.knowledge import KnowledgeBase, KnowledgeEntryInput
from backend.profile import (
    CareerPreferences, PersonalInformation, ProfileCreate, ProfilePatch, ProfileStore,
    ProfessionalEntryMetadata, SensitiveProfileUpdate, _is_present, _lookup_path,
)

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


class ExtractedChoice(BaseModel):
    candidate_id: str
    decision: Literal["approve", "reject"]
    skill_name: str | None = Field(default=None, min_length=1, max_length=180)


class EvidenceChoice(BaseModel):
    entry_id: str
    decision: Literal["approve", "reject"]
    data: dict[str, Any] | None = None


class ReviewSubmission(FinalConfirmation):
    full_name: str = Field(min_length=1, max_length=180)
    emails: list[str] = Field(min_length=1, max_length=15)
    country: str = Field(min_length=1, max_length=120)
    roles: list[str] = Field(min_length=1, max_length=30)
    employment: list[str] = Field(min_length=1, max_length=20)
    work_modes: list[Literal["remote", "hybrid", "on_site"]] = Field(min_length=1, max_length=3)
    candidates: list[ExtractedChoice] = Field(default_factory=list, max_length=500)
    evidence: list[EvidenceChoice] = Field(default_factory=list, max_length=500)
    additional_skill: str | None = Field(default=None, max_length=180)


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
        self._review_lock = Lock()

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

    def review_editor(
        self, resume_name: str | None = None, career_preferences: CareerPreferences | None = None,
    ) -> dict:
        profile = self.profile.get_profile()
        personal = self.profile.get_sensitive(authorized=True).personal if profile and profile.has_sensitive_information else PersonalInformation()
        preferences = profile.preferences if profile else CareerPreferences()
        fallback = career_preferences or CareerPreferences()
        entries = self.knowledge.retrieve()
        with self.documents.pending_candidates() as pending:
            extracted_emails = list(dict.fromkeys(
                item.value for item in pending if item.field == "personal.email_addresses" and isinstance(item.value, str)
            ))
            return {
                "fields": {"full_name": personal.full_name or resume_name or "",
                           "name_from_resume": bool(not personal.full_name and resume_name),
                           "emails": personal.email_addresses or (extracted_emails if len(extracted_emails) == 1 else []),
                           "country": personal.country_of_residence or "",
                           "roles": preferences.target_roles or fallback.target_roles,
                           "employment": preferences.employment_types or fallback.employment_types,
                           "work_modes": preferences.work_modes or fallback.work_modes},
                "candidates": [{"candidate_id": item.candidate_id, "field": item.field,
                                "value": item.value} for item in pending],
                "evidence": [{"entry_id": item.entry_id, "category": item.category, "data": item.data}
                             for item in entries if item.confirmation_status == "unconfirmed"],
                "has_confirmed_evidence": any(item.confirmation_status != "unconfirmed" for item in entries),
                "complete": self.get_state().onboarding_complete and not pending
                            and all(item.confirmation_status != "unconfirmed" for item in entries),
            }

    def submit_review(self, command: ReviewSubmission) -> OnboardingState:
        with self._review_lock:
            return self._submit_review(command)

    def _submit_review(self, command: ReviewSubmission) -> OnboardingState:
        if not all(item.strip() for item in [command.full_name, command.country, *command.roles, *command.employment]):
            raise OnboardingError("Complete all required fields.", 422)
        try:
            personal = PersonalInformation(full_name=command.full_name.strip(), email_addresses=command.emails,
                                           country_of_residence=command.country.strip())
        except ValidationError as error:
            raise OnboardingError("Enter valid email addresses before confirming.", 422) from error
        preferences = CareerPreferences(target_roles=command.roles, employment_types=command.employment,
                                        work_modes=command.work_modes)
        with self.documents.pending_candidates() as pending:
            candidates = {item.candidate_id: item for item in pending}
        existing = self.knowledge.retrieve()
        entries = {item.entry_id: item for item in existing if item.confirmation_status == "unconfirmed"}
        candidate_choices = {item.candidate_id: item for item in command.candidates}
        evidence_choices = {item.entry_id: item for item in command.evidence}
        if (len(candidate_choices) != len(command.candidates) or len(evidence_choices) != len(command.evidence)
                or set(candidate_choices) != set(candidates) or set(evidence_choices) != set(entries)):
            raise OnboardingError("Review every current item and refresh if the list changed.")
        if any(choice.skill_name is not None and (candidates[key].field != "professional.skills"
               or choice.decision != "approve" or not choice.skill_name.strip()) for key, choice in candidate_choices.items()):
            raise OnboardingError("Only confirmed skill names can be corrected here.", 422)
        profile = self.profile.get_profile()
        values = profile.model_dump(mode="json") if profile else {}
        confirmed_paths = profile.confirmed_fields if profile else []
        for key, choice in candidate_choices.items():
            item = candidates[key]
            if choice.decision == "reject":
                continue
            if item.field == "personal.email_addresses" and str(item.value).casefold() not in {
                email.casefold() for email in personal.email_addresses
            }:
                raise OnboardingError("Add the extracted email to the email field or mark it for removal.", 422)
            if conflicts_with_confirmed_value(item.field, item.value, _lookup_path(values, item.field), confirmed_paths):
                raise OnboardingError("An extracted detail conflicts with existing confirmed information. Remove the extracted detail to keep the confirmed value.")
        updates = {}
        for key, choice in evidence_choices.items():
            if choice.decision == "approve":
                item = entries[key]
                data = item.data if choice.data is None else choice.data
                self.knowledge._validated_record(item.category, data, ProfessionalEntryMetadata())
                updates[key] = KnowledgeEntryInput(category=item.category, data=data, confirmed=True)
        additional_skill = (command.additional_skill or "").strip()
        if not (updates or additional_skill or len(existing) > len(entries) or any(
            choice.decision == "approve" and candidates[key].field.startswith("professional.")
            for key, choice in candidate_choices.items()
        )):
            raise OnboardingError("Confirm or add at least one professional entry.", 422)
        if self.profile.get_profile() is None:
            self.profile.create_profile(ProfileCreate())
        self.profile.update_sensitive(SensitiveProfileUpdate(personal=personal, confirmed_fields=[
            "personal.full_name", "personal.country_of_residence",
            *(f"personal.email_addresses.{index}" for index in range(len(command.emails))),
        ]), authorized=True)
        self.profile.update_profile(ProfilePatch(preferences=preferences, confirmed_fields=list(_REQUIRED["preferences"])))
        for key, choice in evidence_choices.items():
            if choice.decision == "reject":
                self.knowledge.delete(key, confirmed=True)
            else:
                self.knowledge.update(key, updates[key])
        for key, choice in candidate_choices.items():
            self.documents.review_candidate(candidates[key].document_id, key, choice.decision, authorized=True,
                                            profile_store=self.profile,
                                            corrected_skill=choice.skill_name.strip() if choice.skill_name else None)
        if additional_skill and not any(
            item.category == "skill" and str(item.data.get("name")).casefold() == additional_skill.casefold()
            for item in self.knowledge.retrieve()
        ):
            self.knowledge.add(KnowledgeEntryInput(category="skill", data={"name": additional_skill}, confirmed=True))
        return self.finalize()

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
