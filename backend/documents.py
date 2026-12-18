from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Generator, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from backend.document_extraction import (
    DocumentExtractionError,
    extract_document,
)
from backend.profile import (
    Education,
    EvidenceReference,
    Experience,
    ProfileDataError,
    ProfileNotFoundError,
    ProfilePatch,
    ProfileStore,
    ProfessionalEntryMetadata,
    Skill,
    SensitiveProfileUpdate,
)
from backend.vault import Vault, VaultError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
SCHEMA_VERSION = 1
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".txt",
    ".md",
    ".markdown",
    ".tex",
    ".latex",
}
DOCUMENT_CATEGORIES = {
    "resume",
    "certificate",
    "transcript",
    "project_report",
    "experience_letter",
    "other",
}
DocumentCategory = Literal[
    "resume",
    "certificate",
    "transcript",
    "project_report",
    "experience_letter",
    "other",
]
ExtractionStatus = Literal[
    "extracted", "insufficient_text", "encrypted", "truncated"
]
CandidateStatus = Literal["pending", "approved", "rejected"]
CandidateField = Literal[
    "personal.email_addresses",
    "personal.phone_numbers",
    "professional.links.linkedin",
    "professional.links.github",
    "professional.links.portfolio",
    "professional.summary",
    "professional.skills",
    "professional.education",
    "professional.experience",
]
ReviewDecision = Literal["approve", "reject"]
_ASSOCIATED_DATA_PREFIX = b"friday-document-v1"
_PUBLIC_SECTIONS = {"professional", "preferences"}
_SENSITIVE_SECTIONS = {"personal", "application"}


class DocumentError(RuntimeError):
    status_code = 400
    public_message = "The document request could not be completed."


class UnsupportedDocumentError(DocumentError):
    status_code = 415
    public_message = "This document type is not supported."


class InvalidDocumentError(DocumentError):
    status_code = 422
    public_message = "The document is invalid or could not be extracted."


class DocumentTooLargeError(DocumentError):
    status_code = 413
    public_message = "The document exceeds the 10 MiB upload limit."


class DuplicateDocumentError(DocumentError):
    status_code = 409
    public_message = "This document has already been uploaded."


class DocumentNotFoundError(DocumentError):
    status_code = 404
    public_message = "The document or candidate was not found."


class DocumentConflictError(DocumentError):
    status_code = 409
    public_message = "This candidate conflicts with confirmed profile information."


class DocumentStorageError(DocumentError):
    status_code = 500
    public_message = "Document storage is unavailable."


class DocumentModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentCandidate(DocumentModel):
    candidate_id: str
    document_id: str
    field: CandidateField
    value: Any
    evidence: str
    status: CandidateStatus = "pending"


class DocumentSummary(DocumentModel):
    document_id: str
    original_filename: str
    category: DocumentCategory
    uploaded_at: datetime
    file_size: int
    extraction_status: ExtractionStatus
    section_headings: list[str]
    pending_candidates: int


class DocumentPreview(DocumentModel):
    document_id: str
    extraction_status: ExtractionStatus
    text: str
    section_headings: list[str]


class DocumentReviewRequest(DocumentModel):
    decision: ReviewDecision


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _paths_overlap(first: str, second: str) -> bool:
    return (
        first == second
        or first.startswith(second + ".")
        or second.startswith(first + ".")
    )


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")


def conflicts_with_confirmed_value(
    path: str, proposed: Any, current: Any, confirmed: list[str]
) -> bool:
    return (
        (path == "professional.summary" or path.startswith("professional.links."))
        and current is not None
        and str(current) != proposed
        and any(_paths_overlap(existing, path) for existing in confirmed)
    )


def _matching_index(values: list[dict[str, Any]], candidate: dict[str, Any]) -> int | None:
    candidate_data = {key: value for key, value in candidate.items() if key != "provenance"}
    serialized = _json_bytes(candidate_data)
    for index, value in enumerate(values):
        value_data = {key: value for key, value in value.items() if key != "provenance"}
        if _json_bytes(value_data) == serialized:
            return index
    return None


def _with_document_evidence(
    provenance: ProfessionalEntryMetadata, document_id: str
) -> ProfessionalEntryMetadata:
    if any(
        reference.source_type == "uploaded_document"
        and reference.source_id == document_id
        for reference in provenance.evidence
    ):
        return provenance
    reference = EvidenceReference(
        source_type="uploaded_document", source_id=document_id
    )
    return provenance.model_copy(
        update={
            "evidence": [*provenance.evidence, reference],
            "updated_at": datetime.now(UTC),
        }
    )


def _approve_candidate(
    profile_store: ProfileStore, candidate: DocumentCandidate, *, corrected_skill: str | None = None
) -> None:
    profile = profile_store.get_profile(include_evidence=True)
    if profile is None:
        raise ProfileNotFoundError("Profile has not been created.")
    all_confirmed = profile_store.get_confirmed_fields(authorized=True)
    public_confirmed = [
        path for path in all_confirmed if path.partition(".")[0] in _PUBLIC_SECTIONS
    ]
    sensitive_confirmed = [
        path for path in all_confirmed if path.partition(".")[0] in _SENSITIVE_SECTIONS
    ]
    path = candidate.field
    value = candidate.value

    try:
        if path in {"personal.email_addresses", "personal.phone_numbers"}:
            if not isinstance(value, str):
                raise DocumentConflictError()
            sensitive = profile_store.get_sensitive(authorized=True)
            field_name = path.partition(".")[2]
            values = list(getattr(sensitive.personal, field_name))
            if field_name == "email_addresses":
                index = next(
                    (i for i, current in enumerate(values) if current.casefold() == value.casefold()),
                    None,
                )
            else:
                digits = "".join(character for character in value if character.isdigit())
                index = next(
                    (
                        i
                        for i, current in enumerate(values)
                        if "".join(character for character in current if character.isdigit())
                        == digits
                    ),
                    None,
                )
            if index is None:
                values.append(value)
                index = len(values) - 1
            confirmed = sorted(
                set(sensitive_confirmed) | {f"{path}.{index}"}
            )
            profile_store.update_sensitive(
                SensitiveProfileUpdate(
                    personal={field_name: values},
                    confirmed_fields=confirmed,
                ),
                authorized=True,
            )
            return

        if path.startswith("professional.links."):
            if not isinstance(value, str):
                raise DocumentConflictError()
            link_name = path.rpartition(".")[2]
            links = profile.professional.links
            current_value = getattr(links, link_name)
            if conflicts_with_confirmed_value(path, value, current_value, public_confirmed):
                raise DocumentConflictError()
            updated_links = links.model_copy(
                update={
                    link_name: value,
                    "provenance": _with_document_evidence(
                        links.provenance, candidate.document_id
                    ),
                }
            )
            confirmed = sorted(set(public_confirmed) | {path})
            profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": {
                            "links": updated_links.model_dump(mode="json")
                        },
                        "confirmed_fields": confirmed,
                    }
                )
            )
            return

        if path == "professional.summary":
            if not isinstance(value, str):
                raise DocumentConflictError()
            current = profile.professional.summary
            if conflicts_with_confirmed_value(path, value, current, public_confirmed):
                raise DocumentConflictError()
            provenance = _with_document_evidence(
                profile.professional.summary_provenance, candidate.document_id
            )
            confirmed = sorted(set(public_confirmed) | {path})
            profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": {
                            "summary": value,
                            "summary_provenance": provenance.model_dump(mode="json"),
                        },
                        "confirmed_fields": confirmed,
                    }
                )
            )
            return

        if path == "professional.skills":
            skill = Skill.model_validate({"name": corrected_skill or value})
            skills = list(profile.professional.skills)
            index = next(
                (
                    i
                    for i, current in enumerate(skills)
                    if current.name.casefold() == skill.name.casefold()
                ),
                None,
            )
            if index is None and corrected_skill is not None:
                skills.append(skill)
                index = len(skills) - 1
            elif index is None:
                skills.append(
                    skill.model_copy(
                        update={
                            "provenance": _with_document_evidence(
                                skill.provenance, candidate.document_id
                            )
                        }
                    )
                )
                index = len(skills) - 1
            elif corrected_skill is None:
                skills[index] = skills[index].model_copy(
                    update={
                        "provenance": _with_document_evidence(
                            skills[index].provenance, candidate.document_id
                        )
                    }
                )
            confirmed = sorted(
                set(public_confirmed) | {f"professional.skills.{index}.name"}
            )
            profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": {
                            "skills": [
                                item.model_dump(mode="json") for item in skills
                            ]
                        },
                        "confirmed_fields": confirmed,
                    }
                )
            )
            return

        if path == "professional.education":
            education = Education.model_validate(value)
            values = [
                item.model_dump(mode="json") for item in profile.professional.education
            ]
            index = _matching_index(values, education.model_dump(mode="json"))
            if index is None:
                education = education.model_copy(
                    update={
                        "provenance": _with_document_evidence(
                            education.provenance, candidate.document_id
                        )
                    }
                )
                values.append(education.model_dump(mode="json"))
                index = len(values) - 1
            else:
                existing = profile.professional.education[index]
                values[index] = existing.model_copy(
                    update={
                        "provenance": _with_document_evidence(
                            existing.provenance, candidate.document_id
                        )
                    }
                ).model_dump(mode="json")
            confirmed = sorted(
                set(public_confirmed) | {f"professional.education.{index}"}
            )
            profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": {"education": values},
                        "confirmed_fields": confirmed,
                    }
                )
            )
            return

        if path == "professional.experience":
            experience = Experience.model_validate(value)
            values = [
                item.model_dump(mode="json") for item in profile.professional.experience
            ]
            index = _matching_index(values, experience.model_dump(mode="json"))
            if index is None:
                experience = experience.model_copy(
                    update={
                        "provenance": _with_document_evidence(
                            experience.provenance, candidate.document_id
                        )
                    }
                )
                values.append(experience.model_dump(mode="json"))
                index = len(values) - 1
            else:
                existing = profile.professional.experience[index]
                values[index] = existing.model_copy(
                    update={
                        "provenance": _with_document_evidence(
                            existing.provenance, candidate.document_id
                        )
                    }
                ).model_dump(mode="json")
            confirmed = sorted(
                set(public_confirmed) | {f"professional.experience.{index}"}
            )
            profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": {"experience": values},
                        "confirmed_fields": confirmed,
                    }
                )
            )
            return
    except ValidationError as error:
        raise DocumentConflictError() from error
    except ProfileDataError as error:
        raise DocumentConflictError() from error

    raise DocumentConflictError()


class DocumentStore:
    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self.data_dir = Path(data_dir)
        self.database_path = self.data_dir / "documents.sqlite3"
        self.documents_dir = self.data_dir / "documents"
        self.vault = Vault(self.data_dir / "private" / "documents.key")

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.database_path, timeout=5)
        except (OSError, sqlite3.Error) as error:
            raise DocumentStorageError() from error
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA secure_delete = ON")
            self._ensure_schema(connection)
            yield connection
            connection.commit()
        except sqlite3.Error as error:
            connection.rollback()
            raise DocumentStorageError() from error
        finally:
            connection.close()

    @staticmethod
    def _ensure_schema(connection: sqlite3.Connection) -> None:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise DocumentStorageError()
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
            ("table", "documents"),
        ).fetchone()
        if version == 0:
            if table_exists:
                raise DocumentStorageError()
            connection.execute(
                """
                CREATE TABLE documents (
                    document_id TEXT PRIMARY KEY,
                    content_hash TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL,
                    filename_ciphertext BLOB NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    extraction_status TEXT NOT NULL,
                    extracted_text_ciphertext BLOB NOT NULL,
                    candidates_ciphertext BLOB NOT NULL,
                    section_headings TEXT NOT NULL
                )
                """
            )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif not table_exists:
            raise DocumentStorageError()

    def _has_encrypted_data(self) -> bool:
        try:
            if self.documents_dir.exists() and any(
                self.documents_dir.glob("*.enc")
            ):
                return True
            if not self.database_path.exists():
                return False
            connection = sqlite3.connect(self.database_path, timeout=5)
            try:
                table_exists = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
                    ("table", "documents"),
                ).fetchone()
                if not table_exists:
                    return True
                return (
                    connection.execute("SELECT 1 FROM documents LIMIT 1").fetchone()
                    is not None
                )
            finally:
                connection.close()
        except (OSError, sqlite3.Error):
            return True

    def _associated_data(self, document_id: str, purpose: str) -> bytes:
        return b":".join(
            (_ASSOCIATED_DATA_PREFIX, document_id.encode("ascii"), purpose.encode("ascii"))
        )

    def _encrypt(
        self, document_id: str, purpose: str, plaintext: bytes
    ) -> bytes:
        return self.vault.encrypt(
            plaintext,
            encrypted_data_exists=self._has_encrypted_data,
            associated_data=self._associated_data(document_id, purpose),
        )

    def _decrypt(
        self, document_id: str, purpose: str, ciphertext: bytes
    ) -> bytes:
        return self.vault.decrypt(
            ciphertext,
            encrypted_data_exists=self._has_encrypted_data,
            associated_data=self._associated_data(document_id, purpose),
        )

    @staticmethod
    def _validate_filename(filename: str) -> str:
        if (
            not filename
            or len(filename) > 255
            or filename in {".", ".."}
            or any(character in filename for character in ("/", "\\", "\x00"))
            or any(ord(character) < 32 for character in filename)
        ):
            raise InvalidDocumentError()
        extension = Path(filename).suffix.casefold()
        if extension not in ALLOWED_EXTENSIONS:
            raise UnsupportedDocumentError()
        return extension

    @staticmethod
    def _canonical_id(document_id: str) -> str:
        try:
            return str(UUID(document_id))
        except (ValueError, AttributeError) as error:
            raise DocumentNotFoundError() from error

    def upload(
        self, filename: str, category: str, content: bytes
    ) -> DocumentSummary:
        extension = self._validate_filename(filename)
        if category not in DOCUMENT_CATEGORIES:
            raise InvalidDocumentError()
        if len(content) > MAX_UPLOAD_BYTES:
            raise DocumentTooLargeError()
        if extension == ".pdf" and not content.startswith(b"%PDF-"):
            raise InvalidDocumentError()
        if extension == ".docx" and not content.startswith(
            (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
        ):
            raise InvalidDocumentError()

        content_hash = hashlib.sha256(content).hexdigest()
        with self._connection() as connection:
            if connection.execute(
                "SELECT 1 FROM documents WHERE content_hash = ?",
                (content_hash,),
            ).fetchone():
                raise DuplicateDocumentError()

        try:
            extracted = extract_document(filename, content)
        except DocumentExtractionError as error:
            raise InvalidDocumentError() from error

        document_id = str(uuid4())
        candidates = [
            DocumentCandidate(
                candidate_id=str(uuid4()),
                document_id=document_id,
                field=candidate.field,
                value=candidate.value,
                evidence=candidate.evidence,
            )
            for candidate in extracted.candidates
        ]
        filename_ciphertext = self._encrypt(
            document_id, "filename", filename.encode("utf-8")
        )
        text_ciphertext = self._encrypt(
            document_id, "text", extracted.text.encode("utf-8")
        )
        candidates_ciphertext = self._encrypt(
            document_id,
            "candidates",
            _json_bytes([candidate.model_dump(mode="json") for candidate in candidates]),
        )
        original_ciphertext = self._encrypt(document_id, "original", content)
        file_path = self.documents_dir / f"{document_id}.enc"
        try:
            self.documents_dir.mkdir(parents=True, exist_ok=True)
            with file_path.open("xb") as encrypted_file:
                encrypted_file.write(original_ciphertext)
            with self._connection() as connection:
                try:
                    connection.execute(
                        """
                        INSERT INTO documents (
                            document_id, content_hash, category,
                            filename_ciphertext, uploaded_at, file_size,
                            extraction_status, extracted_text_ciphertext,
                            candidates_ciphertext, section_headings
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            document_id,
                            content_hash,
                            category,
                            filename_ciphertext,
                            _now(),
                            len(content),
                            extracted.status,
                            text_ciphertext,
                            candidates_ciphertext,
                            json.dumps(extracted.headings),
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    duplicate = connection.execute(
                        "SELECT 1 FROM documents WHERE content_hash = ?",
                        (content_hash,),
                    ).fetchone()
                    if duplicate:
                        raise DuplicateDocumentError() from error
                    raise DocumentStorageError() from error
        except (DocumentError, OSError) as error:
            try:
                if file_path.exists():
                    file_path.unlink()
            except OSError as cleanup_error:
                raise DocumentStorageError() from cleanup_error
            if isinstance(error, DocumentError):
                raise
            raise DocumentStorageError() from error
        return self.get_document(document_id)

    def _get_row(self, document_id: str) -> sqlite3.Row:
        canonical_id = self._canonical_id(document_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM documents WHERE document_id = ?",
                (canonical_id,),
            ).fetchone()
        if row is None:
            raise DocumentNotFoundError()
        return row

    def _decode_candidates(self, row: sqlite3.Row) -> list[DocumentCandidate]:
        try:
            plaintext = self._decrypt(
                row["document_id"], "candidates", row["candidates_ciphertext"]
            )
            values = json.loads(plaintext)
            if not isinstance(values, list):
                raise ValueError
            return [DocumentCandidate.model_validate(value) for value in values]
        except (json.JSONDecodeError, UnicodeDecodeError, ValidationError, TypeError, ValueError) as error:
            raise VaultError(
                "Document data could not be decrypted; restore its original key."
            ) from error

    def _summary(self, row: sqlite3.Row) -> DocumentSummary:
        try:
            filename = self._decrypt(
                row["document_id"], "filename", row["filename_ciphertext"]
            ).decode("utf-8")
            headings = json.loads(row["section_headings"])
            if not isinstance(headings, list) or not all(
                isinstance(heading, str) for heading in headings
            ):
                raise ValueError
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as error:
            raise DocumentStorageError() from error
        candidates = self._decode_candidates(row)
        return DocumentSummary(
            document_id=row["document_id"],
            original_filename=filename,
            category=row["category"],
            uploaded_at=row["uploaded_at"],
            file_size=row["file_size"],
            extraction_status=row["extraction_status"],
            section_headings=headings,
            pending_candidates=sum(
                candidate.status == "pending" for candidate in candidates
            ),
        )

    def get_document(self, document_id: str) -> DocumentSummary:
        return self._summary(self._get_row(document_id))

    def list_documents(self) -> list[DocumentSummary]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM documents ORDER BY uploaded_at DESC"
            ).fetchall()
        return [self._summary(row) for row in rows]

    def extraction_counts(self, category: DocumentCategory) -> dict[str, int]:
        """Read inventory metadata without opening document ciphertext."""
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT extraction_status, COUNT(*) AS total FROM documents
                WHERE category = ? GROUP BY extraction_status
                """,
                (category,),
            ).fetchall()
        return {row["extraction_status"]: row["total"] for row in rows}

    def preview(self, document_id: str) -> DocumentPreview:
        row = self._get_row(document_id)
        if row["extraction_status"] == "encrypted":
            text = ""
        else:
            try:
                text = self._decrypt(
                    row["document_id"], "text", row["extracted_text_ciphertext"]
                ).decode("utf-8")
            except UnicodeDecodeError as error:
                raise VaultError(
                    "Document data could not be decrypted; restore its original key."
                ) from error
        try:
            headings = json.loads(row["section_headings"])
            if not isinstance(headings, list) or not all(
                isinstance(heading, str) for heading in headings
            ):
                raise ValueError
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise DocumentStorageError() from error
        return DocumentPreview(
            document_id=row["document_id"],
            extraction_status=row["extraction_status"],
            text=text,
            section_headings=headings,
        )

    def list_candidates(self, document_id: str) -> list[DocumentCandidate]:
        return self._decode_candidates(self._get_row(document_id))

    @contextmanager
    def pending_candidates(self) -> Generator[list[DocumentCandidate], None, None]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            rows = connection.execute(
                "SELECT document_id, candidates_ciphertext FROM documents ORDER BY uploaded_at DESC"
            ).fetchall()
            yield [
                candidate
                for row in rows
                for candidate in self._decode_candidates(row)
                if candidate.status == "pending"
            ]

    def review_candidate(
        self,
        document_id: str,
        candidate_id: str,
        decision: ReviewDecision,
        *,
        profile_store: ProfileStore,
        authorized: bool = False,
        corrected_skill: str | None = None,
    ) -> DocumentCandidate:
        if not authorized:
            raise PermissionError("Document access is not authorized.")
        row = self._get_row(document_id)
        candidates = self._decode_candidates(row)
        candidate = next(
            (item for item in candidates if item.candidate_id == candidate_id),
            None,
        )
        if candidate is None:
            raise DocumentNotFoundError()
        desired_status: CandidateStatus = (
            "approved" if decision == "approve" else "rejected"
        )
        if candidate.status != "pending":
            if candidate.status != desired_status:
                raise DocumentConflictError()
            return candidate
        if decision == "approve":
            if corrected_skill is not None:
                if candidate.field != "professional.skills":
                    raise DocumentConflictError()
                if corrected_skill.casefold() == str(candidate.value).casefold():
                    corrected_skill = None
            _approve_candidate(profile_store, candidate, corrected_skill=corrected_skill)
        updated_candidate = candidate.model_copy(
            update={"status": desired_status}
        )
        candidates = [
            updated_candidate if item.candidate_id == candidate_id else item
            for item in candidates
        ]
        ciphertext = self._encrypt(
            row["document_id"],
            "candidates",
            _json_bytes([item.model_dump(mode="json") for item in candidates]),
        )
        with self._connection() as connection:
            connection.execute(
                "UPDATE documents SET candidates_ciphertext = ? WHERE document_id = ?",
                (ciphertext, row["document_id"]),
            )
        return updated_candidate

    def delete(self, document_id: str) -> None:
        row = self._get_row(document_id)
        file_path = self.documents_dir / f"{row['document_id']}.enc"
        try:
            if file_path.exists():
                file_path.unlink()
        except OSError as error:
            raise DocumentStorageError() from error
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM documents WHERE document_id = ?",
                (row["document_id"],),
            )
