from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.documents import DocumentError, DocumentStore
from backend.profile import (
    Award,
    Certification,
    Education,
    EvidenceReference,
    Experience,
    Language,
    LeadershipActivity,
    ProfessionalAchievement,
    ProfessionalEntryMetadata,
    ProfessionalLinks,
    ProfileNotFoundError,
    ProfilePatch,
    ProfileStore,
    Project,
    Skill,
)


KnowledgeCategory = Literal[
    "summary",
    "education",
    "skill",
    "experience",
    "project",
    "certification",
    "award",
    "language",
    "leadership",
    "achievement",
    "links",
]
EvidenceStatus = Literal[
    "evidence_backed", "self_reported", "unconfirmed_extracted"
]
ConfirmationStatus = Literal["user_confirmed", "unconfirmed"]

_COLLECTIONS = {
    "education": ("education", Education),
    "skill": ("skills", Skill),
    "experience": ("experience", Experience),
    "project": ("projects", Project),
    "certification": ("certifications", Certification),
    "award": ("awards", Award),
    "language": ("languages", Language),
    "leadership": ("leadership", LeadershipActivity),
    "achievement": ("achievements", ProfessionalAchievement),
}
_EVIDENCE_BACKED_SOURCES = {
    "uploaded_document",
    "professional_link",
    "github",
}


class KnowledgeError(RuntimeError):
    status_code = 400
    public_message = "The knowledge entry could not be updated."


class KnowledgeEntryNotFoundError(KnowledgeError):
    status_code = 404
    public_message = "The knowledge entry was not found."


class DuplicateKnowledgeEntryError(KnowledgeError):
    status_code = 409
    public_message = "An equivalent knowledge entry already exists."


class KnowledgeConflictError(KnowledgeError):
    status_code = 409
    public_message = "This change conflicts with an existing entry or confirmation."


class KnowledgeValidationError(KnowledgeError):
    status_code = 422
    public_message = "The knowledge entry or evidence reference is invalid."


class KnowledgeModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KnowledgeEntryInput(KnowledgeModel):
    category: KnowledgeCategory
    data: dict[str, Any]
    evidence: list[EvidenceReference] = Field(default_factory=list)
    confirmed: bool | None = None
    confirm_overwrite: bool = False


class KnowledgeSummary(KnowledgeModel):
    text: str
    provenance: ProfessionalEntryMetadata


class KnowledgeEntry(KnowledgeModel):
    entry_id: str
    category: KnowledgeCategory
    data: dict[str, Any]
    evidence: list[EvidenceReference]
    evidence_status: EvidenceStatus
    confirmation_status: ConfirmationStatus
    independently_verified: bool = False
    created_at: datetime
    updated_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


def _paths_overlap(first: str, second: str) -> bool:
    return (
        first == second
        or first.startswith(second + ".")
        or second.startswith(first + ".")
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _entry_identity(category: str, data: dict[str, Any]) -> tuple[str, ...]:
    fields = {
        "education": ("university", "degree", "field_of_study"),
        "skill": ("name",),
        "experience": ("kind", "organization", "title", "start_date"),
        "project": ("name",),
        "certification": ("name", "issuer"),
        "award": ("name", "issuer"),
        "language": ("name",),
        "leadership": ("kind", "name", "organization"),
        "achievement": ("name", "issuer"),
    }
    if category in {"summary", "links"}:
        return (category,)
    return tuple(
        str(data.get(field) or "").strip().casefold()
        for field in fields[category]
    )


class KnowledgeBase:
    """Deterministic retrieval and editing over the existing profile store."""

    def __init__(
        self, profile_store: ProfileStore, document_store: DocumentStore
    ) -> None:
        self.profile_store = profile_store
        self.document_store = document_store

    @staticmethod
    def _record_data(category: str, record: Any) -> dict[str, Any]:
        if category == "summary":
            return {"text": record.text}
        return record.model_dump(
            mode="json", exclude={"provenance"}, exclude_none=True
        )

    @staticmethod
    def _entry_path(category: str, index: int | None = None) -> str:
        if category == "summary":
            return "professional.summary"
        if category == "links":
            return "professional.links"
        collection = _COLLECTIONS[category][0]
        base = f"professional.{collection}"
        return f"{base}.{index}" if index is not None else base

    @staticmethod
    def _entry_confirmed(path: str, confirmed_fields: list[str]) -> bool:
        return any(_paths_overlap(field, path) for field in confirmed_fields)

    def _as_entry(
        self,
        category: str,
        record: Any,
        path: str,
        confirmed_fields: list[str],
    ) -> KnowledgeEntry:
        provenance = record.provenance
        confirmed = self._entry_confirmed(path, confirmed_fields)
        sources = {item.source_type for item in provenance.evidence}
        if not confirmed and sources & {"uploaded_document", "ai_extraction"}:
            evidence_status: EvidenceStatus = "unconfirmed_extracted"
        elif sources & _EVIDENCE_BACKED_SOURCES:
            evidence_status = "evidence_backed"
        else:
            evidence_status = "self_reported"
        return KnowledgeEntry(
            entry_id=provenance.record_id,
            category=category,
            data=self._record_data(category, record),
            evidence=provenance.evidence,
            evidence_status=evidence_status,
            confirmation_status="user_confirmed" if confirmed else "unconfirmed",
            independently_verified=False,
            created_at=provenance.created_at,
            updated_at=provenance.updated_at,
        )

    def retrieve(
        self,
        *,
        category: KnowledgeCategory | None = None,
        query: str | None = None,
        evidence_status: EvidenceStatus | None = None,
        confirmed: bool | None = None,
    ) -> list[KnowledgeEntry]:
        profile = self.profile_store.get_profile(include_evidence=True)
        if profile is None:
            return []
        professional = profile.professional
        entries: list[KnowledgeEntry] = []
        if professional.summary:
            entries.append(
                self._as_entry(
                    "summary",
                    KnowledgeSummary(
                        text=professional.summary,
                        provenance=professional.summary_provenance,
                    ),
                    self._entry_path("summary"),
                    profile.confirmed_fields,
                )
            )
        for item_category, (collection, _) in _COLLECTIONS.items():
            for index, record in enumerate(getattr(professional, collection)):
                entries.append(
                    self._as_entry(
                        item_category,
                        record,
                        self._entry_path(item_category, index),
                        profile.confirmed_fields,
                    )
                )
        if any(
            getattr(professional.links, field) is not None
            for field in ("linkedin", "github", "portfolio")
        ):
            entries.append(
                self._as_entry(
                    "links",
                    professional.links,
                    self._entry_path("links"),
                    profile.confirmed_fields,
                )
            )

        normalized_query = (query or "").strip().casefold()
        return [
            entry
            for entry in entries
            if (category is None or entry.category == category)
            and (evidence_status is None or entry.evidence_status == evidence_status)
            and (
                confirmed is None
                or (entry.confirmation_status == "user_confirmed") is confirmed
            )
            and (
                not normalized_query
                or normalized_query
                in _canonical(
                    {
                        "category": entry.category,
                        "data": entry.data,
                        "evidence": [
                            reference.model_dump(mode="json")
                            for reference in entry.evidence
                        ],
                    }
                ).casefold()
            )
        ]

    def retrieve_for_agent(
        self,
        query: str,
        *,
        category: KnowledgeCategory | None = None,
    ) -> list[KnowledgeEntry]:
        return self.retrieve(query=query, category=category)

    def confirmed_match_evidence(self, profile) -> dict[str, list[dict]]:
        fields = {
            "skill": ("name", "years_experience"),
            "project": ("technologies",),
            "experience": ("kind", "title", "start_date", "end_date", "currently_working"),
            "education": ("degree", "field_of_study", "graduation_date", "currently_enrolled"),
            "certification": ("name", "expires_on"),
        }
        confirmed = set(profile.confirmed_fields)
        result = {}
        for category, keys in fields.items():
            collection, _ = _COLLECTIONS[category]
            result[category] = rows = []
            for index, record in enumerate(getattr(profile.professional, collection)):
                path = self._entry_path(category, index)
                values = self._record_data(category, record)
                row = {key: values[key] for key in keys if values.get(key) is not None and (
                    confirmed & {"professional", f"professional.{collection}", path, f"{path}.{key}"}
                )}
                if row:
                    rows.append(row)
        return result

    def resume_facts(self, profile, fields: dict[str, tuple[str, ...]]) -> list[dict]:
        """Read only explicitly confirmed fields and return their professional references."""
        confirmed = set(profile.confirmed_fields)
        facts = []
        if profile.professional.summary and confirmed & {"professional", "professional.summary"}:
            facts.append({"category": "summary", "field": "summary", "text": profile.professional.summary,
                          "entry_id": profile.professional.summary_provenance.record_id, "sources": []})
        for category, keys in fields.items():
            collection, _ = _COLLECTIONS[category]
            for index, record in enumerate(getattr(profile.professional, collection)):
                path = self._entry_path(category, index)
                values = self._record_data(category, record)
                if category == "certification" and values.get("expires_on") and values["expires_on"] < datetime.now(UTC).date().isoformat():
                    continue
                for key in keys:
                    value = values.get(key)
                    full = f"{path}.{key}"
                    whole = bool(confirmed & {"professional", f"professional.{collection}", path, full})
                    items = value if isinstance(value, list) else [value]
                    for item_index, item in enumerate(items):
                        if isinstance(item, str) and item.strip() and (whole or f"{full}.{item_index}" in confirmed):
                            facts.append({
                                "category": category, "field": key, "text": item,
                                "entry_id": record.provenance.record_id,
                                "sources": sorted({reference.source_type for reference in record.provenance.evidence}),
                            })
        return facts

    def resume_metrics(self, profile) -> list[dict]:
        if profile is None:
            return []
        confirmed = set(profile.confirmed_fields)
        result = []
        for category in ("experience", "project", "achievement"):
            collection, _ = _COLLECTIONS[category]
            for index, record in enumerate(getattr(profile.professional, collection)):
                path = self._entry_path(category, index)
                for position, metric in enumerate(record.metrics):
                    if confirmed & {"professional", f"professional.{collection}", path, f"{path}.metrics", f"{path}.metrics.{position}"}:
                        result.append({
                            "category": category, "field": f"metric:{metric.dimension}", "text": metric.accomplishment(),
                            "entry_id": record.provenance.record_id,
                            "sources": sorted({ref.source_type for ref in record.provenance.evidence}),
                        })
        return result

    def _validated_record(
        self,
        category: KnowledgeCategory,
        data: dict[str, Any],
        provenance: ProfessionalEntryMetadata,
    ) -> Any:
        if "provenance" in data:
            raise KnowledgeValidationError()
        try:
            if category == "summary":
                if set(data) != {"text"} or not isinstance(data["text"], str):
                    raise ValueError
                text = data["text"].strip()
                if not text:
                    raise ValueError
                return KnowledgeSummary(text=text, provenance=provenance)
            if category == "links":
                if not data or not any(data.values()):
                    raise ValueError
                return ProfessionalLinks.model_validate(
                    {**data, "provenance": provenance.model_dump(mode="json")}
                )
            _, model = _COLLECTIONS[category]
            record = model.model_validate(
                {**data, "provenance": provenance.model_dump(mode="json")}
            )
            if category == "education" and not any(
                getattr(record, field)
                for field in ("university", "degree", "field_of_study")
            ):
                raise ValueError
            return record
        except (ValidationError, TypeError, ValueError) as error:
            raise KnowledgeValidationError() from error

    def _validate_evidence(self, evidence: list[EvidenceReference]) -> None:
        for reference in evidence:
            if reference.source_type == "uploaded_document":
                try:
                    self.document_store.get_document(reference.source_id or "")
                except DocumentError as error:
                    raise KnowledgeValidationError() from error

    @staticmethod
    def _record_provenance(record: Any) -> ProfessionalEntryMetadata:
        return record.provenance

    def _find_record(
        self, category: str, entry_id: str
    ) -> tuple[Any, int | None]:
        profile = self.profile_store.get_profile(include_evidence=True)
        if profile is None:
            raise ProfileNotFoundError("Profile has not been created.")
        if category == "summary":
            record = KnowledgeSummary(
                text=profile.professional.summary or "",
                provenance=profile.professional.summary_provenance,
            )
            if record.provenance.record_id == entry_id and record.text:
                return record, None
        elif category == "links":
            record = profile.professional.links
            if record.provenance.record_id == entry_id:
                return record, None
        else:
            collection, _ = _COLLECTIONS[category]
            for index, record in enumerate(getattr(profile.professional, collection)):
                if record.provenance.record_id == entry_id:
                    return record, index
        raise KnowledgeEntryNotFoundError()

    def _profile_for_update(self):
        profile = self.profile_store.get_profile(include_evidence=True)
        if profile is None:
            raise ProfileNotFoundError("Profile has not been created.")
        return profile

    def _write_collection(
        self,
        profile: Any,
        category: str,
        records: list[Any],
        confirmed_ids: set[str],
    ) -> None:
        collection, _ = _COLLECTIONS[category]
        collection_path = f"professional.{collection}"
        preserved = [
            path
            for path in profile.confirmed_fields
            if not _paths_overlap(path, collection_path)
        ]
        confirmed_paths = [
            f"{collection_path}.{index}"
            for index, record in enumerate(records)
            if record.provenance.record_id in confirmed_ids
        ]
        payload = ProfilePatch.model_validate(
            {
                "professional": {
                    collection: [
                        record.model_dump(mode="json") for record in records
                    ]
                },
                "confirmed_fields": preserved + confirmed_paths,
            }
        )
        self.profile_store.update_profile(payload)

    def _write_single(
        self,
        profile: Any,
        category: str,
        record: Any,
        *,
        confirmed: bool,
    ) -> None:
        path = self._entry_path(category)
        preserved = [
            field
            for field in profile.confirmed_fields
            if not _paths_overlap(field, path)
        ]
        if confirmed:
            preserved.append(path)
        if category == "summary":
            professional = {
                "summary": record.text,
                "summary_provenance": record.provenance.model_dump(mode="json"),
            }
        else:
            professional = {"links": record.model_dump(mode="json")}
        self.profile_store.update_profile(
            ProfilePatch.model_validate(
                {"professional": professional, "confirmed_fields": preserved}
            )
        )

    def add(self, payload: KnowledgeEntryInput) -> KnowledgeEntry:
        profile = self._profile_for_update()
        self._validate_evidence(payload.evidence)
        provenance = ProfessionalEntryMetadata(evidence=payload.evidence)
        record = self._validated_record(payload.category, payload.data, provenance)
        if payload.category in {"summary", "links"}:
            if payload.category == "summary":
                existing = profile.professional.summary_provenance
                existing_value: Any = profile.professional.summary
            else:
                existing = profile.professional.links
                existing_value = self._record_data("links", existing)
            if existing_value:
                raise KnowledgeConflictError()
            self._write_single(
                profile, payload.category, record, confirmed=payload.confirmed is True
            )
            return next(
                entry for entry in self.retrieve() if entry.entry_id == provenance.record_id
            )

        collection, _ = _COLLECTIONS[payload.category]
        records = list(getattr(profile.professional, collection))
        identity = _entry_identity(
            payload.category, self._record_data(payload.category, record)
        )
        confirmed_ids = {
            current.provenance.record_id
            for index, current in enumerate(records)
            if self._entry_confirmed(
                self._entry_path(payload.category, index), profile.confirmed_fields
            )
        }
        for index, current in enumerate(records):
            current_data = self._record_data(payload.category, current)
            if _entry_identity(payload.category, current_data) != identity:
                continue
            if _canonical(current_data) != _canonical(
                self._record_data(payload.category, record)
            ):
                raise KnowledgeConflictError()
            merged_evidence = self._merge_evidence(
                current.provenance.evidence, payload.evidence
            )
            if merged_evidence == current.provenance.evidence and payload.confirmed is not True:
                raise DuplicateKnowledgeEntryError()
            current = current.model_copy(
                update={
                    "provenance": current.provenance.model_copy(
                        update={
                            "evidence": merged_evidence,
                            "updated_at": _now(),
                        }
                    )
                }
            )
            records[index] = current
            if payload.confirmed is True:
                confirmed_ids.add(current.provenance.record_id)
            self._write_collection(profile, payload.category, records, confirmed_ids)
            return next(
                entry for entry in self.retrieve() if entry.entry_id == current.provenance.record_id
            )
        records.append(record)
        if payload.confirmed is True:
            confirmed_ids.add(record.provenance.record_id)
        self._write_collection(profile, payload.category, records, confirmed_ids)
        return next(
            entry for entry in self.retrieve() if entry.entry_id == record.provenance.record_id
        )

    @staticmethod
    def _merge_evidence(
        existing: list[EvidenceReference], additional: list[EvidenceReference]
    ) -> list[EvidenceReference]:
        def fingerprint(item: EvidenceReference) -> str:
            return _canonical(
                item.model_dump(mode="json", exclude={"recorded_at"})
            )

        merged = list(existing)
        fingerprints = {fingerprint(item) for item in existing}
        for item in additional:
            item_fingerprint = fingerprint(item)
            if item_fingerprint not in fingerprints:
                merged.append(item)
                fingerprints.add(item_fingerprint)
        return merged

    def update(self, entry_id: str, payload: KnowledgeEntryInput) -> KnowledgeEntry:
        profile = self._profile_for_update()
        existing_entry = next(
            (entry for entry in self.retrieve() if entry.entry_id == entry_id),
            None,
        )
        if existing_entry is None:
            raise KnowledgeEntryNotFoundError()
        if existing_entry.category != payload.category:
            raise KnowledgeConflictError()
        self._validate_evidence(payload.evidence)
        record, index = self._find_record(payload.category, entry_id)
        previous_data = self._record_data(payload.category, record)
        provenance = self._record_provenance(record)
        merged_evidence = self._merge_evidence(provenance.evidence, payload.evidence)
        updated_record = self._validated_record(
            payload.category,
            payload.data,
            provenance.model_copy(
                update={"evidence": merged_evidence, "updated_at": _now()}
            ),
        )
        updated_data = self._record_data(payload.category, updated_record)
        changed = _canonical(previous_data) != _canonical(updated_data)
        confirmed_before = existing_entry.confirmation_status == "user_confirmed"
        if changed and confirmed_before and not payload.confirm_overwrite:
            raise KnowledgeConflictError()
        for other in self.retrieve(category=payload.category):
            if other.entry_id == entry_id:
                continue
            if _entry_identity(payload.category, other.data) == _entry_identity(
                payload.category, updated_data
            ):
                if _canonical(other.data) == _canonical(updated_data):
                    raise DuplicateKnowledgeEntryError()
                raise KnowledgeConflictError()
        confirmed_after = (
            payload.confirmed
            if payload.confirmed is not None
            else (not changed or payload.confirm_overwrite)
            if confirmed_before
            else (payload.confirmed is True)
        )
        if payload.category in {"summary", "links"}:
            self._write_single(
                profile,
                payload.category,
                updated_record,
                confirmed=confirmed_after,
            )
        else:
            collection, _ = _COLLECTIONS[payload.category]
            records = list(getattr(profile.professional, collection))
            confirmed_ids = {
                item.provenance.record_id
                for position, item in enumerate(records)
                if self._entry_confirmed(
                    self._entry_path(payload.category, position),
                    profile.confirmed_fields,
                )
            }
            records[index] = updated_record
            if confirmed_after:
                confirmed_ids.add(entry_id)
            else:
                confirmed_ids.discard(entry_id)
            self._write_collection(profile, payload.category, records, confirmed_ids)
        return next(entry for entry in self.retrieve() if entry.entry_id == entry_id)

    def delete(self, entry_id: str, *, confirmed: bool = False) -> None:
        if not confirmed:
            raise KnowledgeConflictError()
        profile = self._profile_for_update()
        entry = next(
            (item for item in self.retrieve() if item.entry_id == entry_id), None
        )
        if entry is None:
            raise KnowledgeEntryNotFoundError()
        if entry.category in {"summary", "links"}:
            path = self._entry_path(entry.category)
            preserved = [
                field
                for field in profile.confirmed_fields
                if not _paths_overlap(field, path)
            ]
            professional = (
                {"summary": None, "summary_provenance": ProfessionalEntryMetadata().model_dump(mode="json")}
                if entry.category == "summary"
                else {"links": {"provenance": ProfessionalEntryMetadata().model_dump(mode="json")}}
            )
            self.profile_store.update_profile(
                ProfilePatch.model_validate(
                    {"professional": professional, "confirmed_fields": preserved}
                )
            )
            return

        collection, _ = _COLLECTIONS[entry.category]
        records = list(getattr(profile.professional, collection))
        old_confirmed_ids = {
            record.provenance.record_id
            for index, record in enumerate(records)
            if self._entry_confirmed(
                self._entry_path(entry.category, index), profile.confirmed_fields
            )
        }
        records = [
            record
            for record in records
            if record.provenance.record_id != entry_id
        ]
        old_confirmed_ids.discard(entry_id)
        self._write_collection(profile, entry.category, records, old_confirmed_ids)

    def remove_document_evidence(self, document_id: str) -> None:
        profile = self.profile_store.get_profile(include_evidence=True)
        if profile is None:
            return
        professional = profile.professional
        updates: dict[str, Any] = {}

        def without_source(provenance: ProfessionalEntryMetadata):
            evidence = [
                reference
                for reference in provenance.evidence
                if not (
                    reference.source_type == "uploaded_document"
                    and reference.source_id == document_id
                )
            ]
            if len(evidence) == len(provenance.evidence):
                return provenance, False
            return provenance.model_copy(
                update={"evidence": evidence, "updated_at": _now()}
            ), True

        summary_provenance, changed = without_source(
            professional.summary_provenance
        )
        if changed:
            updates["summary_provenance"] = summary_provenance.model_dump(mode="json")
        links_provenance, changed = without_source(professional.links.provenance)
        if changed:
            links = professional.links.model_dump(mode="json")
            links["provenance"] = links_provenance.model_dump(mode="json")
            updates["links"] = links
        for collection, _ in _COLLECTIONS.values():
            records = list(getattr(professional, collection))
            cleaned: list[Any] = []
            changed_collection = False
            for record in records:
                provenance, changed = without_source(record.provenance)
                cleaned.append(
                    record.model_copy(update={"provenance": provenance})
                    if changed
                    else record
                )
                changed_collection = changed_collection or changed
            if changed_collection:
                updates[collection] = [
                    record.model_dump(mode="json") for record in cleaned
                ]
        if updates:
            self.profile_store.update_profile(
                ProfilePatch.model_validate(
                    {
                        "professional": updates,
                        "confirmed_fields": profile.confirmed_fields,
                    }
                )
            )
