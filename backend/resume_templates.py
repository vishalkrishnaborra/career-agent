from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Callable, Literal, TypeVar
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Path as PathParameter, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError, field_validator

from backend.config import CONFIG_DIR, PROJECT_ROOT
from backend.template_latex import KEY, MAX_SLOTS, MAX_SOURCE_BYTES, Inspection, compose, fixed_frame_ranges, inspect_source, literal_text
from backend.vault import Vault

_EXAMPLE = CONFIG_DIR / "templates" / "synthetic-resume.tex"
_MAX_BODY = 2 * 1024 * 1024
_T = TypeVar("_T", bound=BaseModel)
Identifier = Annotated[str, StringConstraints(pattern=rf"^{KEY}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Status = Literal["ready", "draft"]


class TemplateError(RuntimeError):
    def __init__(self, status: int, detail: str, diagnostic: list[dict] | None = None):
        self.status = status
        self.diagnostic = diagnostic
        super().__init__(detail)


class TemplateModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SlotValues(TemplateModel):
    values: dict[Identifier, str] = Field(default_factory=dict, max_length=MAX_SLOTS)

    @field_validator("values")
    @classmethod
    def validate_text(cls, values: dict[str, str]) -> dict[str, str]:
        if any(len(value) > 4000 or any(
            ord(char) < 32 or 0x7F <= ord(char) < 0xA0 or 0xD800 <= ord(char) <= 0xDFFF for char in value
        ) or "\u2028" in value or "\u2029" in value for value in values.values()):
            raise ValueError("Use plain single-line content of up to 4000 characters per slot.")
        if sum(len(value.encode("utf-8")) for value in values.values()) > 128 * 1024:
            raise ValueError("The combined content is too large.")
        return values


class SourceInput(TemplateModel):
    source: str = Field(min_length=1, max_length=MAX_SOURCE_BYTES)

    @field_validator("source")
    @classmethod
    def bounded_source(cls, value: str) -> str:
        try:
            if len(value.encode("utf-8")) > MAX_SOURCE_BYTES:
                raise ValueError("The LaTeX source exceeds the size limit.")
        except UnicodeEncodeError:
            raise ValueError("Use valid UTF-8 LaTeX source.") from None
        return value


class Presentation(SlotValues):
    section_order: list[Identifier] | None = Field(default=None, max_length=24)
    included_sections: list[Identifier] | None = Field(default=None, max_length=24)


class MasterRef(TemplateModel):
    id: UUID
    version: int = Field(strict=True, ge=1, le=2_000_000_000)


class Snapshot(SourceInput, Presentation):
    name: Name
    description: str = Field(default="", max_length=1200)
    page_limit: int = Field(default=1, strict=True, ge=1, le=10)
    allow_reorder: StrictBool = False
    optional_sections: list[Identifier] = Field(default_factory=list, max_length=24)
    master: MasterRef | None = None


class VersionGuard(TemplateModel):
    expected_version: int = Field(strict=True, ge=1, le=2_000_000_000)


class MasterSource(SourceInput):
    name: Name


class MasterReplace(MasterSource, VersionGuard):
    pass


class TemplateEdit(Snapshot, VersionGuard):
    pass


class LockChange(VersionGuard):
    locked: StrictBool


class Duplicate(VersionGuard):
    name: Name


class DefaultSelection(TemplateModel):
    template_id: UUID | None
    expected_version: int | None = Field(default=None, strict=True, ge=1)
    only_if_unset: StrictBool = False


class TemplateSummary(TemplateModel):
    id: UUID
    name: str
    description: str
    version: int
    locked: bool
    is_default: bool
    page_limit: int
    status: Status
    updated_at: datetime


class TemplateVersion(TemplateModel):
    version: int
    created_at: datetime
    status: Status


class TemplateDetails(TemplateSummary):
    snapshot: Snapshot
    inspection: dict
    history: list[TemplateVersion]


class Selection(TemplateModel):
    key: Identifier
    start: int = Field(ge=0, le=MAX_SOURCE_BYTES, strict=True)
    end: int = Field(gt=0, le=MAX_SOURCE_BYTES, strict=True)


class Conversion(SourceInput, SlotValues):
    selections: list[Selection] = Field(default_factory=list, max_length=MAX_SLOTS)
    auto_items: StrictBool = False
    auto_content: StrictBool = False
    group_headings: StrictBool = False


class ConversionPreview(TemplateModel):
    source: str
    values: dict[str, str]
    inspection: dict


def _report(result: Inspection) -> dict:
    return {
        "status": "blocked" if result.blocked else "ready" if result.ready else "draft",
        "issues": [{"kind": item.kind, "line": item.line, "message": item.message} for item in result.issues],
        "slots": [slot.key for slot in result.slots],
        "sections": [{"key": section.key, "title": section.title} for section in result.sections],
        "suggestions": [dict(key=item.key, start=item.start, end=item.end) for item in result.suggestions],
        "content_suggestions": len(result.content_suggestions or ()),
        "can_group_headings": bool(result.body and not result.region and 1 <= len(result.headings) <= 24),
    }


def _check_source(source: str) -> Inspection:
    result = inspect_source(source)
    if result.blocked:
        raise TemplateError(422, "Remove blocked constructs before saving or converting the template.", _report(result)["issues"])
    return result


def _settings(snapshot: Snapshot, inspection: Inspection, options: Presentation) -> tuple[dict[str, str], list[str], set[str]]:
    keys = {slot.key for slot in inspection.slots}
    if set(options.values) - keys:
        raise TemplateError(422, "A content value refers to a slot that is absent from the source.")
    values = {key: options.values.get(key, "") for key in keys}
    original = [section.key for section in inspection.sections]
    sections = set(original)
    optional = set(snapshot.optional_sections)
    if len(optional) != len(snapshot.optional_sections) or optional - sections:
        raise TemplateError(422, "Optional sections must be unique IDs from the section group.")
    order = options.section_order if options.section_order is not None else original
    if len(order) != len(original) or set(order) != sections or (not snapshot.allow_reorder and order != original):
        raise TemplateError(422, "Keep all sections in the approved order, or allow reordering in the template settings.")
    included = options.included_sections if options.included_sections is not None else original
    if len(included) != len(set(included)) or not sections - optional <= set(included) <= sections:
        raise TemplateError(422, "Only approved optional sections may be hidden.")
    if snapshot.allow_reorder and not sections:
        raise TemplateError(422, "Mark a section group before allowing reordering.")
    return values, order, set(included)


def compose_snapshot(snapshot: Snapshot, options: Presentation) -> str:
    source = _check_source(snapshot.source)
    if not source.ready:
        raise TemplateError(409, "Finish conversion before previewing composed source.")
    values, order, included = _settings(snapshot, source, options)
    return compose(snapshot.source, source, values, order, included)


def _master_text(source: str) -> str:
    marker = re.compile(r"^\s*%\s*FRIDAY:(?:sections|end-sections|section [a-z][a-z0-9_-]{0,39})\s*$")
    return "\n".join(line for line in source.replace("\r\n", "\n").replace("\r", "\n").split("\n") if not marker.fullmatch(line))


def resume_name_hint(snapshot: Snapshot) -> str | None:
    for key in ("full_name", "name"):
        value = snapshot.values.get(key)
        if isinstance(value, str) and value.strip():
            return value
    body = snapshot.source.partition(r"\begin{document}")[2]
    header = re.search(
        r"\{\s*\\centering\s*\{\s*\\fontsize\s*\{[\d.]+\}\s*\{[\d.]+\}\s*"
        r"\\selectfont\s*\\bfseries\s*(?:\\color\{[A-Za-z0-9_-]+\}\s*)?"
        r"(?P<name>[^\W\d_]+(?:[ '\u2019-][^\W\d_]+){1,7})\s*(?:\\par\s*\}|\}\s*\\par\b)",
        body[:1200],
    )
    return header.group("name") if header else None


def _convert(payload: Conversion) -> ConversionPreview:
    source = payload.source
    analysis = _check_source(source)
    values = dict(payload.values)
    keys = {slot.key for slot in analysis.slots}
    edits = []
    selected = sorted(payload.selections, key=lambda value: value.start)
    suggestions = (analysis.content_suggestions or ()) if payload.auto_content else analysis.suggestions if payload.auto_items else ()
    for suggestion in suggestions:
        if len(keys) + len(selected) >= MAX_SLOTS:
            break
        if any(suggestion.start < item.end and suggestion.end > item.start for item in [*selected, *analysis.slots]):
            continue
        base = suggestion.key if payload.auto_content else f"item-{len(keys) + len(selected) + 1}"
        key = base
        suffix = 2
        while key in keys or any(item.key == key for item in selected):
            key = f"{base}-{suffix}"
            suffix += 1
        selected.append(Selection(key=key, start=suggestion.start, end=suggestion.end))
    if len(keys) + len(selected) > MAX_SLOTS:
        raise TemplateError(422, "The converted template would exceed 64 slots.")
    previous_end = 0
    for item in sorted(selected, key=lambda value: value.start):
        if (item.key in keys or item.start < previous_end or not analysis.body
                or not analysis.body[0] <= item.start < item.end <= analysis.body[1]
                or any(item.start < slot.end and item.end > slot.start for slot in analysis.slots)
                or any(item.start < b and item.end > a for a, b in analysis.protected)):
            raise TemplateError(422, "Select nonoverlapping document text with a unique slot name.")
        original = source[item.start:item.end]
        text = literal_text(original)
        if text is None:
            raise TemplateError(422, "Select single-line literal text. Keep LaTeX formatting commands outside the selection.")
        keys.add(item.key)
        values[item.key] = text
        previous_end = item.end
        edits.append((item.start, item.end, f"<<FRIDAY:{item.key}>>"))
    if payload.group_headings:
        if not analysis.body or not 1 <= len(analysis.headings) <= 24 or analysis.region:
            raise TemplateError(422, "Group 1 to 24 standalone headings in a document without an existing section group.")
        closing = analysis.body[1]
        last_line = max(source.rfind("\n", 0, closing), source.rfind("\r", 0, closing)) + 1
        if source[last_line:closing].strip():
            raise TemplateError(422, "Place the document closing tag on its own line before grouping sections.")
        for number, heading in enumerate(analysis.headings, 1):
            line = source[heading.start:heading.end]
            newline = "\r\n" if line.endswith("\r\n") else "\r" if line.endswith("\r") else "\n"
            opener = f"% FRIDAY:sections{newline}" if number == 1 else ""
            edits.append((heading.start, heading.start, f"{opener}% FRIDAY:section section-{number}{newline}"))
        last_newline = "\r\n" if source[:last_line].endswith("\r\n") else "\r" if source[:last_line].endswith("\r") else "\n"
        edits.append((last_line, last_line, f"% FRIDAY:end-sections{last_newline}"))
    for start, end, replacement in sorted(edits, reverse=True):
        source = source[:start] + replacement + source[end:]
    try:
        SourceInput(source=source)
        values = SlotValues(values={key: value for key, value in values.items() if key in keys}).values
    except ValidationError:
        raise TemplateError(422, "The converted source or extracted slot content exceeds supported limits.") from None
    result = _check_source(source)
    if (not keys <= {slot.key for slot in result.slots}
            or payload.group_headings and len(result.sections) != len(analysis.headings)):
        raise TemplateError(422, "A selection crosses a LaTeX command or section boundary. Adjust the selected text.",
                            _report(result)["issues"])
    if payload.auto_content and not analysis.slots and not payload.group_headings and result.ready:
        if compose(source, result, values, [section.key for section in result.sections],
                   {section.key for section in result.sections}) != payload.source:
            raise TemplateError(422, "Automatic conversion could not reproduce the original LaTeX source.")
    return ConversionPreview(source=source, values=values, inspection=_report(result))


class TemplateStore:
    def __init__(self, data_dir: Path = PROJECT_ROOT / "data"):
        root = data_dir / "templates"
        self.path = root / "templates.sqlite3"
        self.vault = Vault(root / "private" / "templates.key")

    @contextmanager
    def _connection(self, *, write: bool = False):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=3)
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS templates (
                        id TEXT PRIMARY KEY, version INTEGER NOT NULL, locked INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS template_versions (
                        template_id TEXT NOT NULL REFERENCES templates(id), version INTEGER NOT NULL,
                        created_at TEXT NOT NULL, status TEXT NOT NULL, snapshot BLOB NOT NULL,
                        PRIMARY KEY(template_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS template_default (
                        id INTEGER PRIMARY KEY CHECK(id = 1), template_id TEXT NOT NULL REFERENCES templates(id)
                    );
                    CREATE TABLE IF NOT EXISTS resume_masters (
                        id TEXT PRIMARY KEY, version INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS resume_master_versions (
                        master_id TEXT NOT NULL REFERENCES resume_masters(id), version INTEGER NOT NULL,
                        created TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(master_id, version)
                    );
                """)
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                with connection:
                    yield connection
            finally:
                connection.close()
        except (OSError, sqlite3.Error, ValidationError):
            raise TemplateError(503, "Template storage is unavailable.") from None

    @staticmethod
    def _template(db, template_id: UUID, expected: int | None = None, *, editable: bool = False):
        row = db.execute("SELECT * FROM templates WHERE id = ?", (str(template_id),)).fetchone()
        if row is None:
            raise TemplateError(404, "Template not found.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "The template changed. Reload it before making another edit.")
        if editable and row["locked"]:
            raise TemplateError(409, "Unlock the template before changing it.")
        return row

    @staticmethod
    def _default(db) -> str | None:
        row = db.execute("SELECT template_id FROM template_default WHERE id = 1").fetchone()
        return row["template_id"] if row else None

    @staticmethod
    def _has_versions(db) -> bool:
        return bool(db.execute("SELECT EXISTS(SELECT 1 FROM template_versions) OR EXISTS(SELECT 1 FROM resume_master_versions)").fetchone()[0])

    @staticmethod
    def _aad(template_id: str, version: int) -> bytes:
        return f"friday:resume-template:v1:{template_id}:{version}".encode("ascii")

    def _read(self, db, template_id: str, version: int):
        row = db.execute("SELECT * FROM template_versions WHERE template_id = ? AND version = ?",
                         (template_id, version)).fetchone()
        if row is None:
            raise TemplateError(404, "Template version not found.")
        plaintext = self.vault.decrypt(row["snapshot"], encrypted_data_exists=lambda: self._has_versions(db),
                                       associated_data=self._aad(template_id, version))
        return Snapshot.model_validate_json(plaintext), row

    def _append(self, db, template_id: str, version: int, snapshot: Snapshot, analysis: Inspection) -> None:
        status = "ready" if analysis.ready else "draft"
        if status == "draft" and self._default(db) == template_id:
            raise TemplateError(409, "Clear or change the default before saving a draft version.")
        if analysis.ready:
            _settings(snapshot, analysis, snapshot)
        if snapshot.master is not None:
            original = self._read_master(db, snapshot.master.id, snapshot.master.version)
            source = compose_snapshot(snapshot, Presentation(values=snapshot.values)) if analysis.ready else snapshot.source
            if _master_text(original["source"]) != _master_text(source):
                raise TemplateError(422, "The template must reproduce the saved master before tailoring. Keep formatting commands outside the editable slots.")
        ciphertext = self.vault.encrypt(snapshot.model_dump_json().encode("utf-8"),
                                       encrypted_data_exists=lambda: self._has_versions(db),
                                       associated_data=self._aad(template_id, version))
        db.execute("INSERT INTO template_versions VALUES (?, ?, ?, ?, ?)",
                   (template_id, version, datetime.now(UTC).isoformat(), status, ciphertext))
        db.execute("UPDATE templates SET version = ? WHERE id = ?", (version, template_id))

    @staticmethod
    def _master_binding(master_id, version):
        return f"friday:resume-master:{master_id}:{version}".encode()

    def _read_master(self, db, identifier, version=None):
        head = db.execute("SELECT version FROM resume_masters WHERE id = ?", (str(identifier),)).fetchone()
        if not head:
            raise TemplateError(404, "Master resume not found.")
        selected = head["version"] if version is None else version
        row = db.execute("SELECT * FROM resume_master_versions WHERE master_id = ? AND version = ?",
                         (str(identifier), selected)).fetchone()
        if not row:
            raise TemplateError(404, "Master resume revision not found.")
        payload = self.vault.decrypt(row["data"], encrypted_data_exists=lambda: self._has_versions(db),
                                     associated_data=self._master_binding(identifier, selected))
        master = MasterSource.model_validate_json(payload)
        return {"id": identifier, "version": selected, "current_version": head["version"], "created": row["created"], **master.model_dump()}

    def masters(self):
        with self._connection() as db:
            return [{key: value for key, value in self._read_master(db, row["id"]).items() if key != "source"}
                    for row in db.execute("SELECT id FROM resume_masters ORDER BY rowid DESC")]

    def master(self, identifier, version=None):
        with self._connection() as db:
            view = self._read_master(db, identifier, version)
            view["history"] = [dict(row) for row in db.execute(
                "SELECT version, created FROM resume_master_versions WHERE master_id = ? ORDER BY version DESC", (str(identifier),)
            )]
            return view

    def save_master(self, payload, identifier=None):
        _check_source(payload.source)
        with self._connection(write=True) as db:
            if identifier is None:
                identifier, version = uuid4(), 1
                db.execute("INSERT INTO resume_masters VALUES (?, 1)", (str(identifier),))
            else:
                head = db.execute("SELECT version FROM resume_masters WHERE id = ?", (str(identifier),)).fetchone()
                if not head:
                    raise TemplateError(404, "Master resume not found.")
                if head["version"] != payload.expected_version:
                    raise TemplateError(409, "The master resume changed. Review its latest revision.")
                version = head["version"] + 1
            original = MasterSource(name=payload.name, source=payload.source)
            data = self.vault.encrypt(original.model_dump_json().encode(), encrypted_data_exists=lambda: self._has_versions(db),
                                      associated_data=self._master_binding(identifier, version))
            db.execute("INSERT INTO resume_master_versions VALUES (?, ?, ?, ?)",
                       (str(identifier), version, datetime.now(UTC).isoformat(), data))
            db.execute("UPDATE resume_masters SET version = ? WHERE id = ?", (version, str(identifier)))
        return self.master(identifier)

    def current_master(self, reference: MasterRef | None) -> bool:
        if reference is None:
            return True
        with self._connection() as db:
            row = db.execute("SELECT version FROM resume_masters WHERE id = ?", (str(reference.id),)).fetchone()
            return bool(row and row["version"] == reference.version)

    @staticmethod
    def _summary(row, snapshot: Snapshot, version, default: str | None) -> TemplateSummary:
        return TemplateSummary(
            id=row["id"], name=snapshot.name, description=snapshot.description,
            version=version["version"], locked=bool(row["locked"]), is_default=row["id"] == default,
            page_limit=snapshot.page_limit, status=version["status"], updated_at=version["created_at"],
        )

    def _details(self, db, row, version: int | None = None) -> TemplateDetails:
        snapshot, stored = self._read(db, row["id"], version or row["version"])
        history = db.execute("""SELECT version, created_at, status FROM template_versions
                                WHERE template_id = ? ORDER BY version DESC""", (row["id"],))
        return TemplateDetails(
            **self._summary(row, snapshot, stored, self._default(db)).model_dump(), snapshot=snapshot,
            inspection=_report(inspect_source(snapshot.source)), history=[TemplateVersion(**item) for item in history],
        )

    def list(self) -> list[TemplateSummary]:
        with self._connection() as db:
            default = self._default(db)
            result = []
            for row in db.execute("SELECT * FROM templates"):
                snapshot, version = self._read(db, row["id"], row["version"])
                result.append(self._summary(row, snapshot, version, default))
            return sorted(result, key=lambda item: (not item.is_default, item.name.casefold(), str(item.id)))

    def _create(self, db, snapshot: Snapshot, analysis: Inspection) -> TemplateDetails:
        template_id = uuid4()
        db.execute("INSERT INTO templates (id, version) VALUES (?, 1)", (str(template_id),))
        self._append(db, str(template_id), 1, snapshot, analysis)
        return self._details(db, self._template(db, template_id))

    def create(self, snapshot: Snapshot) -> TemplateDetails:
        analysis = _check_source(snapshot.source)
        with self._connection(write=True) as db:
            return self._create(db, snapshot, analysis)

    def working_from_master(self, master_id: UUID, guard: VersionGuard) -> TemplateDetails:
        reference = MasterRef(id=master_id, version=guard.expected_version)
        with self._connection(write=True) as db:
            master = self._read_master(db, master_id, reference.version)
            existing = None
            for row in db.execute("SELECT * FROM templates ORDER BY rowid DESC"):
                current, version = self._read(db, row["id"], row["version"])
                if current.master != reference:
                    continue
                if version["status"] == "ready":
                    return self._details(db, row)
                if existing is None and not row["locked"] and current.source == master["source"] and not current.values:
                    existing = row, current
            conversion = _convert(Conversion(source=master["source"], auto_content=True))
            if conversion.inspection["status"] != "ready":
                raise TemplateError(422, "This master still needs conversion review.", conversion.inspection["issues"])
            analysis = _check_source(conversion.source)
            updates = {"source": conversion.source, "values": conversion.values, "page_limit": 1}
            if existing:
                row, current = existing
                self._append(db, row["id"], row["version"] + 1, current.model_copy(update=updates), analysis)
                return self._details(db, self._template(db, row["id"]))
            return self._create(db, Snapshot(name=master["name"], master=reference, **updates), analysis)

    def preview_pdf(self, template_id: UUID, version: int, *, original: bool = False) -> bytes:
        from backend.resume_compiler import compile_latex, validate_pdf

        snapshot = self.get(template_id, version).snapshot
        master = self.master(snapshot.master.id, snapshot.master.version)["source"] if snapshot.master else None
        if original and master is None:
            raise TemplateError(409, "This template has no linked master.")
        source = master if original else compose_snapshot(snapshot, snapshot)
        frames = fixed_frame_ranges(source, master) if master is not None else ()
        pdf = compile_latex(source.encode("utf-8"), **({"fixed_frames": frames} if frames else {}))
        if validate_pdf(pdf) > snapshot.page_limit:
            raise TemplateError(422, "The PDF exceeds the template page limit.")
        return pdf

    def get(self, template_id: UUID, version: int | None = None) -> TemplateDetails:
        with self._connection() as db:
            return self._details(db, self._template(db, template_id), version)

    def edit(self, template_id: UUID, edit: TemplateEdit) -> TemplateDetails:
        snapshot = Snapshot.model_validate(edit.model_dump(exclude={"expected_version"}))
        analysis = _check_source(snapshot.source)
        with self._connection(write=True) as db:
            row = self._template(db, template_id, edit.expected_version, editable=True)
            self._append(db, row["id"], row["version"] + 1, snapshot, analysis)
            return self._details(db, self._template(db, template_id))

    def lock(self, template_id: UUID, change: LockChange) -> TemplateDetails:
        with self._connection(write=True) as db:
            row = self._template(db, template_id, change.expected_version)
            if change.locked and not inspect_source(self._read(db, row["id"], row["version"])[0].source).ready:
                raise TemplateError(409, "Finish conversion before locking this template.")
            db.execute("UPDATE templates SET locked = ? WHERE id = ?", (change.locked, row["id"]))
            return self._details(db, self._template(db, template_id))

    def duplicate(self, template_id: UUID, copy: Duplicate) -> TemplateDetails:
        with self._connection(write=True) as db:
            row = self._template(db, template_id, copy.expected_version)
            snapshot, _ = self._read(db, row["id"], row["version"])
            return self._create(db, snapshot.model_copy(update={"name": copy.name}), _check_source(snapshot.source))

    def restore(self, template_id: UUID, version: int, guard: VersionGuard) -> TemplateDetails:
        with self._connection(write=True) as db:
            row = self._template(db, template_id, guard.expected_version, editable=True)
            snapshot, _ = self._read(db, row["id"], version)
            self._append(db, row["id"], row["version"] + 1, snapshot, _check_source(snapshot.source))
            return self._details(db, self._template(db, template_id))

    def select_default(self, selection: DefaultSelection) -> None:
        with self._connection(write=True) as db:
            if selection.only_if_unset and (
                selection.template_id is None or db.execute("SELECT 1 FROM template_default").fetchone()
            ):
                raise TemplateError(409, "Setup could not set the default because a default already exists or no template was selected.")
            if selection.template_id is None:
                db.execute("DELETE FROM template_default")
                return
            if selection.expected_version is None:
                raise TemplateError(422, "Select a specific current template version.")
            row = self._template(db, selection.template_id, selection.expected_version)
            snapshot, _ = self._read(db, row["id"], row["version"])
            if not inspect_source(snapshot.source).ready:
                raise TemplateError(409, "Finish conversion before selecting a default.")
            db.execute("INSERT OR REPLACE INTO template_default VALUES (1, ?)", (row["id"],))

    def preview(self, template_id: UUID, expected: int, presentation: Presentation) -> dict:
        with self._connection() as db:
            row = self._template(db, template_id, expected)
            snapshot, _ = self._read(db, row["id"], row["version"])
        try:
            options = Presentation(
                values=snapshot.values | presentation.values,
                section_order=presentation.section_order if "section_order" in presentation.model_fields_set else snapshot.section_order,
                included_sections=presentation.included_sections if "included_sections" in presentation.model_fields_set else snapshot.included_sections,
            )
        except ValidationError:
            raise TemplateError(422, "The combined preview values exceed supported content limits.") from None
        return {"source": compose_snapshot(snapshot, options), "page_limit": snapshot.page_limit}


async def _body(request: Request, model: type[_T], *, label: str = "template") -> _T:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise TemplateError(415, f"Send {label} data as JSON.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > _MAX_BODY:
            raise TemplateError(413, f"The {label} request is too large.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise TemplateError(422, f"Check the {label} fields and content limits.") from None


def template_router(store: TemplateStore, authorize: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/templates", dependencies=[Depends(authorize)])

    @router.get("")
    def list_templates() -> list[TemplateSummary]:
        return store.list()

    @router.post("", status_code=201)
    async def create_template(request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.create, await _body(request, Snapshot))

    @router.post("/inspect")
    async def inspect_template(request: Request) -> dict:
        payload = await _body(request, SourceInput)
        return _report(await run_in_threadpool(inspect_source, payload.source))

    @router.post("/convert")
    async def convert_template(request: Request) -> ConversionPreview:
        return await run_in_threadpool(_convert, await _body(request, Conversion))

    @router.post("/example", status_code=201)
    def add_example() -> TemplateDetails:
        with _EXAMPLE.open(encoding="utf-8", newline="") as file:
            source = file.read()
        return store.create(Snapshot(
            name="Synthetic example", description="Sample layout with editable project and skills sections.",
            source=source, allow_reorder=True, optional_sections=["skills"],
            values={"name": "Sample Candidate", "focus": "Engineering portfolio", "project": "Synthetic mapping project",
                    "skill": "Technical writing and data analysis"},
        ))

    @router.get("/masters")
    def list_masters():
        return store.masters()

    @router.post("/masters", status_code=201)
    async def import_master(request: Request):
        return await run_in_threadpool(store.save_master, await _body(request, MasterSource, label="master resume"))

    @router.get("/masters/{master_id}")
    def read_master(master_id: UUID, version: int | None = None):
        return store.master(master_id, version)

    @router.put("/masters/{master_id}")
    async def replace_master(master_id: UUID, request: Request):
        return await run_in_threadpool(store.save_master, await _body(request, MasterReplace, label="master resume"), master_id)

    @router.post("/masters/{master_id}/working-template")
    async def working_template(master_id: UUID, request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.working_from_master, master_id, await _body(request, VersionGuard))

    @router.put("/default")
    async def set_default(request: Request) -> dict:
        selection = await _body(request, DefaultSelection)
        await run_in_threadpool(store.select_default, selection)
        return {"template_id": selection.template_id}

    @router.get("/{template_id}")
    def template_details(template_id: UUID) -> TemplateDetails:
        return store.get(template_id)

    @router.put("/{template_id}")
    async def edit_template(template_id: UUID, request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.edit, template_id, await _body(request, TemplateEdit))

    @router.put("/{template_id}/lock")
    async def change_lock(template_id: UUID, request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.lock, template_id, await _body(request, LockChange))

    @router.post("/{template_id}/duplicate", status_code=201)
    async def duplicate_template(template_id: UUID, request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.duplicate, template_id, await _body(request, Duplicate))

    @router.get("/{template_id}/versions/{version}")
    def template_version(template_id: UUID, version: Annotated[int, PathParameter(ge=1)]) -> TemplateDetails:
        return store.get(template_id, version)

    @router.post("/{template_id}/versions/{version}/restore")
    async def restore_template(template_id: UUID, version: Annotated[int, PathParameter(ge=1)], request: Request) -> TemplateDetails:
        return await run_in_threadpool(store.restore, template_id, version, await _body(request, VersionGuard))

    @router.post("/{template_id}/preview")
    async def preview_template(template_id: UUID, version: Annotated[int, Field(ge=1)], request: Request) -> dict:
        return await run_in_threadpool(store.preview, template_id, version, await _body(request, Presentation))

    @router.get("/{template_id}/preview-pdf")
    def preview_template_pdf(template_id: UUID, version: Annotated[int, Field(ge=1)], original: bool = False) -> Response:
        return Response(store.preview_pdf(template_id, version, original=original), media_type="application/pdf",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    return router
