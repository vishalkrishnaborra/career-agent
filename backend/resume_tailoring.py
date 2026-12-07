from __future__ import annotations

import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal, get_args
from uuid import UUID, uuid4

from pydantic import Field, ValidationError

from backend.config import CONFIG_DIR, PROJECT_ROOT
from backend.job_matching import JobMatching, confirmed_skill_labels, evaluate, listing_requirements
from backend.job_models import JobData, JobError, OpportunitySearch
from backend.job_workspace import JobWorkspace
from backend.knowledge import KnowledgeBase
from backend.profile import CareerPreferences
from backend.resume_compiler import compile_latex, pdf_text, validate_pdf
from backend.resume_templates import (
    Identifier, Name, Presentation, SlotValues, TemplateError, TemplateModel, TemplateStore, VersionGuard, compose_snapshot,
)
from backend.template_latex import inspect_source
from backend.vault import Vault

Section = Literal["summary", "skill", "experience", "project", "education", "coursework", "certification", "achievement", "keep"]
_FIELDS = {
    "skill": ("name",),
    "experience": ("title", "summary", "accomplishments"),
    "project": ("name", "summary", "technologies"),
    "education": ("degree", "field_of_study", "relevant_coursework"),
    "certification": ("name",),
    "achievement": ("name", "details"),
    "award": ("name", "details"),
}
_LABELS = {
    "title": "Role", "summary": "Summary", "accomplishments": "Accomplishment",
    "project": "Project", "experience": "Experience", "skill": "Skill",
    "education": "Education", "coursework": "Coursework", "certification": "Certification",
    "achievement": "Achievement", "technologies": "Technology",
}
_ALIASES = {
    "skills": "skill", "projects": "project", "certifications": "certification", "achievements": "achievement",
    "profile": "summary", "professional-summary": "summary", "work": "experience", "work-experience": "experience",
    "courses": "coursework", "course": "coursework", **dict.fromkeys(("name", "focus", "contact", "phone", "email"), "keep"),
}
_PROMPT = (CONFIG_DIR / "resume-rewrite.txt").read_text(encoding="utf-8").strip()


class CareerConfig(TemplateModel):
    name: Name
    preferences: CareerPreferences = Field(default_factory=CareerPreferences)
    template_id: UUID | None = None
    slots: dict[Identifier, Section] = Field(default_factory=dict, max_length=64)


class CareerEdit(CareerConfig, VersionGuard):
    pass


class CareerView(CareerConfig):
    id: UUID
    version: int


class StartDraft(TemplateModel):
    job_id: UUID
    career_id: UUID


class EditDraft(Presentation, VersionGuard):
    pass


class DraftScope(TemplateModel):
    draft_id: UUID
    version: int = Field(ge=1, le=2_000_000_000, strict=True)


class RenderScope(VersionGuard):
    render_id: UUID


class RenderDecision(DraftScope):
    render_id: UUID


class RenderReview(TemplateModel):
    drafts: list[RenderDecision] = Field(min_length=1, max_length=20)
    decision: Literal["approve", "reject"]


class VersionOperation(VersionGuard):
    version: int = Field(ge=1, le=2_000_000_000, strict=True)


class DeleteVersion(VersionOperation):
    confirm: Literal[True]


class ReviewRequest(TemplateModel):
    drafts: list[DraftScope] = Field(min_length=1, max_length=20)
    decision: Literal["approve", "reject"]


class Evidence(TemplateModel):
    entry_id: str
    category: str
    field: str
    sources: list[str]
    quote: str


class Wording(TemplateModel):
    text: str
    evidence: list[Evidence]


class DraftContent(TemplateModel):
    job_title: str
    company: str | None
    career_name: str
    before: dict[str, str]
    values: dict[str, str]
    choices: dict[str, list[Wording]]
    keywords: list[str]
    missing: list[str]
    concerns: list[str]
    visible_slots: list[str]
    job_digest: str | None = None
    section_order: list[str] | None = None
    included_sections: list[str] | None = None
    origin: Literal["generated", "edited", "regenerated", "local_model", "duplicated", "restored"] = "generated"


class RewriteChoice(TemplateModel):
    slot: int = Field(ge=0, le=11, strict=True)
    option: int = Field(ge=0, le=2, strict=True)


class RewriteResult(TemplateModel):
    choices: list[RewriteChoice] = Field(max_length=12)


class RewriteInput(TemplateModel):
    slots: list[str]
    wording: list[list[str]]
    keywords: list[str]

    def prompt(self) -> str:
        return f"{_PROMPT}\nData:\n{self.model_dump_json()}"

    def digest(self) -> str:
        return sha256(self.prompt().encode()).hexdigest()

    def accepts(self, result: RewriteResult) -> bool:
        return len({item.slot for item in result.choices}) == len(result.choices) and all(
            item.slot < len(self.slots) and item.option < len(self.wording[item.slot]) for item in result.choices
        )


def _clean(value: str) -> str:
    return " ".join(value.split()).strip()


def _phrase(needle: str, haystack: str) -> bool:
    return bool(needle and re.search(r"(?<!\w)" + re.escape(_clean(needle).casefold()) + r"(?!\w)", haystack))


def _section(key: str) -> str:
    whole = key.replace("_", "-")
    stem = re.sub(r"-[0-9]+$", "", whole)
    return _ALIASES.get(stem, stem if stem in get_args(Section) else "keep")


def _job_digest(job: JobData) -> str:
    return sha256(job.model_dump_json().encode()).hexdigest()


def _qualified_facts(knowledge: KnowledgeBase, profile) -> list[tuple[str, Wording]]:
    facts = []
    for fact in knowledge.resume_facts(profile, _FIELDS) if profile else []:
        text = re.sub(r"^[-•]\s+", "", _clean(fact.pop("text")))
        if not text or len(text) > 800 or any(
            ord(char) < 32 or 0x7F <= ord(char) < 0xA0 or 0xD800 <= ord(char) <= 0xDFFF for char in text
        ):
            continue
        reference = Evidence(**fact, quote=text)
        category = "coursework" if reference.field == "relevant_coursework" else "achievement" if reference.category == "award" else reference.category
        facts.append((category, Wording(text=text, evidence=[reference])))
    return facts


def _generate(job: JobData, career: CareerView, template, matching: JobMatching, knowledge: KnowledgeBase) -> DraftContent:
    profile = knowledge.profile_store.get_profile(include_evidence=True)
    facts = _qualified_facts(knowledge, profile)
    rules = listing_requirements(job)
    stated = list(dict.fromkeys([*(rules.requirements.required_skills or []), *rules.requirements.preferred_skills]))
    listing = _clean(" ".join(filter(None, (job.title, job.description)))).casefold()
    # Only explicit listing terms or known skill phrases become keywords. Raw job prose is never copied into a resume.
    overlaps = [fact.text for category, fact in facts if category == "skill" and len(fact.text) <= 60 and _phrase(fact.text, listing)]
    keywords = list(dict.fromkeys([*stated, *overlaps]))[:24]
    role_terms = [word for role in career.preferences.target_roles for word in re.findall(r"[\w+#.]{3,}", role)][:24]
    ranked_terms = [*keywords, *role_terms]
    ranked = sorted(facts, key=lambda item: (
        -sum(_phrase(term, item[1].text.casefold()) for term in ranked_terms),
        -int(len(item[1].text) > 30), item[1].text.casefold(), item[1].evidence[0].entry_id,
    ))
    moment = datetime.now(UTC)
    context = replace(
        matching.context(moment.date(), private=False), preferences=career.preferences,
        evidence=knowledge.confirmed_match_evidence(profile) if profile else {},
    )
    match = evaluate("tailoring", job, "unknown", context, moment)
    before = {slot: template.snapshot.values.get(slot, "") for slot in template.inspection["slots"]}
    analysis = inspect_source(template.snapshot.source)
    included = template.snapshot.included_sections
    hidden = [section for section in analysis.sections if included is not None and section.key not in included]
    visible = [slot.key for slot in analysis.slots if not any(
        section.start <= slot.start < section.end for section in hidden
    )]
    values = before.copy()
    choices: dict[str, list[Wording]] = {}
    assigned: dict[str, set[str]] = {}
    concerns = []
    if rules.needs_review:
        concerns.append("Some listing requirements are ambiguous or use unsupported wording.")
    if not stated:
        concerns.append("The listing provides no reliably recognized explicit skills checklist.")
    for slot in before:
        if slot not in visible:
            continue
        category = career.slots.get(slot, _section(slot))
        if category == "keep":
            continue
        pool = [fact for kind, fact in ranked if kind == category and fact.text.casefold() not in assigned.get(category, set())]
        if category == "summary":
            relevant = [fact for kind, fact in ranked if kind == "skill" and any(_phrase(term, fact.text.casefold()) for term in keywords)][:4]
            if relevant:
                pool = [
                    Wording(text="Skills include " + ", ".join(fact.text for fact in relevant) + ".",
                            evidence=[ref for fact in relevant for ref in fact.evidence]),
                    *pool,
                ]
        if category == "skill" and pool:
            highlighted = [fact for fact in pool if any(_phrase(term, fact.text.casefold()) for term in keywords)][:5] or pool[:1]
            pool = [Wording(text=", ".join(fact.text for fact in highlighted),
                            evidence=[ref for fact in highlighted for ref in fact.evidence]), *pool]
        unique = list({fact.text: fact for fact in reversed(pool[:3])}.values())[::-1]
        if not unique:
            values[slot] = ""
            concerns.append(f"No confirmed evidence is available for the {slot} slot.")
            continue
        try:
            SlotValues(values=values | {slot: unique[0].text})
        except ValidationError:
            values[slot] = ""
            concerns.append(f"Confirmed wording for the {slot} slot exceeds the template content limits.")
            continue
        first = unique[0]
        prefix = _LABELS.get(first.evidence[0].field, _LABELS.get(category, "Evidence"))
        alternate = Wording(text=f"{prefix}: {first.text}", evidence=first.evidence)
        choices[slot] = [first, alternate, *[item for item in unique[1:2] if item.text != alternate.text]]
        values[slot] = first.text
        used = assigned.setdefault(category, set())
        used.update(fact.text.casefold() for _, fact in ranked if any(ref in first.evidence for ref in fact.evidence)
                    and _phrase(fact.text, first.text.casefold()))
    if not choices:
        concerns.append("Map relevant template slots and confirm knowledge entries to generate tailored wording.")
    return DraftContent(
        job_title=job.title or "Untitled listing", company=job.company, career_name=career.name, before=before,
        values=values, choices=choices, keywords=keywords, missing=match.missing_requirements, concerns=concerns,
        visible_slots=visible, job_digest=_job_digest(job),
    )


def _changes(content: DraftContent, baseline: DraftContent | None = None) -> list[dict]:
    result = []
    for key, original in (baseline.values if baseline else content.before).items():
        current = content.values[key]
        evidence = next((item.evidence for item in content.choices.get(key, []) if item.text == current), [])
        if evidence:
            note = "Uses confirmed professional evidence prioritized for this listing."
        elif current == content.before[key]:
            note = "Original template content retained. Review existing claims before approval."
        elif not current:
            note = "Cleared this slot instead of asserting a qualification."
        else:
            note = "Manual wording differs from the confirmed options and needs evidence review."
        kind = ("unchanged" if current == original else "added" if not original else
                "removed" if not current else "modified")
        result.append(dict(slot=key, before=original, after=current, kind=kind, explanation=note, evidence=evidence,
                           unsupported=bool(current and current != content.before[key] and not evidence)))
    return result


def _presentation(snapshot, content: DraftContent, *, original=False) -> Presentation:
    return Presentation(
        values=content.before if original else content.values,
        section_order=snapshot.section_order if original or content.section_order is None else content.section_order,
        included_sections=snapshot.included_sections if original or content.included_sections is None else content.included_sections,
    )


def _layout(snapshot, presentation):
    analysis = inspect_source(snapshot.source)
    natural = [section.key for section in analysis.sections]
    included = set(natural if presentation.included_sections is None else presentation.included_sections)
    visible = [slot.key for slot in analysis.slots if not any(
        section.key not in included and section.start <= slot.start < section.end for section in analysis.sections
    )]
    order = natural if presentation.section_order is None else presentation.section_order
    return visible, order, [name for name in order if name in included]


def _words(text: str) -> str:
    text = re.sub(r"(?<=[^\W\d_])-\s*\n\s*(?=[^\W\d_])", "", text)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.translate(str.maketrans("‘’“”−", "''\"\"-"))
    return "".join(text.split())


def _checks(content, pdf, pages, page_limit):
    extracted = pdf_text(pdf)
    normalized = _words(extracted)
    missing_slots = [
        key for key in content.visible_slots if (expected := _words(content.values[key])) and expected not in normalized
    ]
    return {
        "text_extractable": any(char.isalnum() for char in normalized),
        "missing_text_slots": missing_slots,
        "page_limit_met": pages <= page_limit,
        "keywords_found": [term for term in content.keywords if _phrase(term, _clean(extracted).casefold())],
    }


def _evidence_key(ref: Evidence) -> tuple[str, str, str, str, tuple[str, ...]]:
    return ref.entry_id, ref.category, ref.field, ref.quote, tuple(sorted(ref.sources))


class TailoringStore:
    def __init__(self, workspace: JobWorkspace, knowledge: KnowledgeBase, templates: TemplateStore,
                 data_dir: Path = PROJECT_ROOT / "data"):
        self.workspace, self.knowledge, self.templates = workspace, knowledge, templates
        root = data_dir / "tailoring"
        self.path = root / "tailoring.sqlite3"
        self.vault = Vault(root / "private" / "tailoring.key")

    def _current_evidence(self) -> set[tuple[str, str, str, str, tuple[str, ...]]]:
        profile = self.knowledge.profile_store.get_profile(include_evidence=True)
        return {_evidence_key(ref) for _, wording in _qualified_facts(self.knowledge, profile) for ref in wording.evidence}

    @staticmethod
    def _check_evidence(references, current):
        if any(_evidence_key(ref) not in current for ref in references):
            raise TemplateError(409, "Confirmed evidence changed. Regenerate the draft before review.")

    @contextmanager
    def _db(self, *, write=False):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=3)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS careers (
                        id TEXT PRIMARY KEY, version INTEGER NOT NULL, data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS drafts (
                        id TEXT PRIMARY KEY, job_id TEXT NOT NULL, career_id TEXT NOT NULL REFERENCES careers(id),
                        template_id TEXT NOT NULL, template_version INTEGER NOT NULL, version INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS draft_versions (
                        draft_id TEXT NOT NULL REFERENCES drafts(id), version INTEGER NOT NULL, data BLOB NOT NULL,
                        created TEXT NOT NULL, PRIMARY KEY(draft_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS draft_reviews (
                        id INTEGER PRIMARY KEY, draft_id TEXT NOT NULL, version INTEGER NOT NULL, digest TEXT NOT NULL,
                        decision TEXT NOT NULL, created TEXT NOT NULL,
                        FOREIGN KEY(draft_id, version) REFERENCES draft_versions(draft_id, version)
                    );
                    CREATE INDEX IF NOT EXISTS draft_reviews_version ON draft_reviews(draft_id, version, id DESC);
                    CREATE TABLE IF NOT EXISTS draft_renders (
                        draft_id TEXT NOT NULL, version INTEGER NOT NULL, id TEXT NOT NULL,
                        pages INTEGER NOT NULL, page_limit INTEGER NOT NULL, approved INTEGER NOT NULL,
                        data BLOB NOT NULL, PRIMARY KEY(draft_id, version),
                        FOREIGN KEY(draft_id, version) REFERENCES draft_versions(draft_id, version)
                    );
                    CREATE TABLE IF NOT EXISTS render_approvals (
                        draft_id TEXT NOT NULL, version INTEGER NOT NULL, digest TEXT NOT NULL,
                        approved_at TEXT NOT NULL, PRIMARY KEY(draft_id, version),
                        FOREIGN KEY(draft_id, version) REFERENCES draft_renders(draft_id, version) ON DELETE CASCADE
                    );
                    CREATE TABLE IF NOT EXISTS cover_letters (
                        draft_id TEXT PRIMARY KEY REFERENCES drafts(id), version INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS cover_letter_versions (
                        draft_id TEXT NOT NULL REFERENCES cover_letters(draft_id), version INTEGER NOT NULL,
                        content BLOB NOT NULL, render_id TEXT, template_revision TEXT, pdf BLOB,
                        approval TEXT, rejected INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(draft_id, version)
                    );
                """)
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                with db:
                    yield db
            finally:
                db.close()
        except (OSError, sqlite3.Error):
            raise TemplateError(503, "Resume tailoring storage is unavailable.") from None

    @staticmethod
    def _has_data(db) -> bool:
        return bool(db.execute("SELECT EXISTS(SELECT 1 FROM careers) OR EXISTS(SELECT 1 FROM draft_versions)").fetchone()[0])

    def _seal(self, db, purpose, identifier, version, model):
        return self.vault.encrypt(model.model_dump_json().encode(), encrypted_data_exists=lambda: self._has_data(db),
                                  associated_data=f"friday:tailoring:{purpose}:{identifier}:{version}".encode())

    def _open(self, db, purpose, identifier, version, data, model):
        raw = self.vault.decrypt(data, encrypted_data_exists=lambda: self._has_data(db),
                                 associated_data=f"friday:tailoring:{purpose}:{identifier}:{version}".encode())
        return model.model_validate_json(raw)

    def _career(self, db, identifier) -> CareerView:
        row = db.execute("SELECT * FROM careers WHERE id = ?", (str(identifier),)).fetchone()
        if row is None:
            raise TemplateError(404, "Career profile not found.")
        config = self._open(db, "career", row["id"], row["version"], row["data"], CareerConfig)
        return CareerView(**config.model_dump(), id=row["id"], version=row["version"])

    def save_career(self, config: CareerConfig, identifier: UUID | None = None, expected: int | None = None) -> CareerView:
        if config.template_id is not None:
            template = self.templates.get(config.template_id)
            if set(config.slots) - set(template.inspection["slots"]):
                raise TemplateError(422, "The slot map names slots absent from the selected template.")
        with self._db(write=True) as db:
            if identifier is None:
                identifier, version = uuid4(), 1
            else:
                current = self._career(db, identifier)
                if current.version != expected:
                    raise TemplateError(409, "The career profile changed. Reload it before editing.")
                version = current.version + 1
            encrypted = self._seal(db, "career", identifier, version, config)
            db.execute("""INSERT INTO careers VALUES (?, ?, ?) ON CONFLICT(id)
                          DO UPDATE SET version = excluded.version, data = excluded.data""",
                       (str(identifier), version, encrypted))
            return self._career(db, identifier)

    def _draft(self, db, identifier, expected=None):
        row = db.execute("SELECT * FROM drafts WHERE id = ?", (str(identifier),)).fetchone()
        if row is None:
            raise TemplateError(404, "Resume draft not found.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "The resume changed. Review its current version.")
        return row

    def _content(self, db, row, version=None):
        version = row["version"] if version is None else version
        data = db.execute("SELECT data FROM draft_versions WHERE draft_id = ? AND version = ?", (row["id"], version)).fetchone()
        if data is None:
            raise TemplateError(404, "Resume version not found.")
        return self._open(db, "draft", row["id"], version, data["data"], DraftContent)

    def _append(self, db, identifier, version, content):
        ciphertext = self._seal(db, "draft", identifier, version, content)
        db.execute("INSERT INTO draft_versions VALUES (?, ?, ?, ?)", (str(identifier), version, ciphertext, datetime.now(UTC).isoformat()))
        db.execute("UPDATE drafts SET version = ? WHERE id = ?", (version, str(identifier)))

    def _generated(self, job_id, career, template):
        if set(career.slots) - set(template.inspection["slots"]):
            raise TemplateError(409, "The career profile uses slots absent from this pinned template.")
        job = self.workspace.jobs.get(str(job_id))
        return _generate(job.details, career, template, self.workspace.matching, self.knowledge)

    def configured_careers(self):
        with self._db() as db:
            return [self._career(db, row["id"]) for row in db.execute("SELECT id FROM careers ORDER BY rowid")]

    def configured_template(self, career: CareerView):
        template_id = career.template_id or next((item.id for item in self.templates.list() if item.is_default), None)
        if template_id is None:
            raise TemplateError(409, "Select a locked template in the career profile or set a locked default.")
        template = self.templates.get(template_id)
        if not template.locked or template.status != "ready" or set(career.slots) - set(template.inspection["slots"]):
            raise TemplateError(409, "Select a locked, validated template with the configured slots.")
        return template

    def prepare_draft(self, identifier, job_id, career, template, digest, guard):
        with self._db() as db:
            prior = db.execute("SELECT version FROM drafts WHERE id = ?", (str(identifier),)).fetchone()
        if prior:
            return prior["version"]
        content = self._generated(job_id, career, template)
        if content.job_digest != digest:
            raise TemplateError(409, "The target listing changed.")
        guard()
        with self._db(write=True) as db:
            guard()
            inserted = db.execute("INSERT OR IGNORE INTO drafts VALUES (?, ?, ?, ?, ?, 1)",
                                  (str(identifier), str(job_id), str(career.id), str(template.id), template.version))
            if inserted.rowcount:
                self._append(db, identifier, 1, content)
            return self._draft(db, identifier)["version"]

    def create(self, request: StartDraft):
        if not self.workspace.jobs.is_shortlisted(str(request.job_id)):
            raise TemplateError(409, "Shortlist the job before starting a resume.")
        with self._db() as db:
            career = self._career(db, request.career_id)
        template = self.configured_template(career)
        content = self._generated(request.job_id, career, template)
        identifier = uuid4()
        with self._db(write=True) as db:
            db.execute("INSERT INTO drafts VALUES (?, ?, ?, ?, ?, 1)",
                       (str(identifier), str(request.job_id), str(request.career_id), str(template.id), template.version))
            self._append(db, identifier, 1, content)
        return self.detail(identifier)

    def _summary(self, db, row, content, version):
        decision = db.execute(
            "SELECT decision, digest, created FROM draft_reviews WHERE draft_id = ? AND version = ? ORDER BY id DESC LIMIT 1",
            (row["id"], version),
        ).fetchone()
        return {**dict(row), "version": version, "job_title": content.job_title, "company": content.company,
                "career_name": content.career_name, "status": ("preliminary_approved" if decision["decision"] == "approve"
                else "rejected") if decision else "pending", "review": dict(decision) if decision else None}

    def detail(self, identifier, version=None, against=None):
        with self._db() as db:
            row = self._draft(db, identifier)
            version = row["version"] if version is None else version
            content = self._content(db, row, version)
            baseline = None if against is None else self._content(db, row, against)
            summary = self._summary(db, row, content, version)
            render = db.execute(
                "SELECT * FROM draft_renders WHERE draft_id = ? AND version = ?",
                (row["id"], version),
            ).fetchone()
            approval = self._approval(db, row, version) if render else None
            pdf = self._render_parts(db, row, render)[1] if render else None
            history = [dict(item) for item in db.execute(
                "SELECT version, created FROM draft_versions WHERE draft_id = ? ORDER BY version DESC", (row["id"],),
            )]
            career = self._career(db, row["career_id"])
        template = self.templates.get(UUID(row["template_id"]), row["template_version"])
        snapshot = template.snapshot
        before = _presentation(snapshot, baseline or content, original=baseline is None)
        after = _presentation(snapshot, content)
        before_visible, _, before_order = _layout(snapshot, before)
        after_visible, order, after_order = _layout(snapshot, after)
        before_values = {key: before.values[key] for key in before_visible}
        after_values = {key: after.values[key] for key in after_visible}
        changes = _changes(content, baseline)
        comparison = [
            {**change, "before": old, "after": new,
             "kind": ("unchanged" if old == new else "added" if not old else "removed" if not new else "modified"),
             "explanation": ("This slot is in a hidden optional section." if change["slot"] not in after_values
                             else change["explanation"])}
            for change in changes
            for old, new in [(before_values.get(change["slot"], ""), after_values.get(change["slot"], ""))]
        ]
        def coverage(values):
            return sum(any(_phrase(term, text.casefold()) for text in values.values()) for term in content.keywords)
        job = self._job(row)
        scores = self._scores(row, job, career, before_values, after_values)
        evidence = self._current_evidence()
        unsupported = [item["slot"] for item in changes if item["unsupported"]]
        stale = [item["slot"] for item in changes if any(_evidence_key(ref) not in evidence for ref in item["evidence"])]
        rendered = None
        if render is not None:
            current_template = self.templates.get(UUID(row["template_id"]))
            current = (version == row["version"] and current_template.version == row["template_version"]
                       and current_template.locked and job is not None and content.job_digest == _job_digest(job.details))
            approved = bool(approval and current and not stale and not unsupported and job and
                            approval["digest"] == self._approval_digest(row, content, render, pdf, job))
            rendered = {**{key: render[key] for key in ("id", "pages", "page_limit")}, "current": current,
                        "approved": approved, "checks": _checks(content, pdf, render["pages"], render["page_limit"])}
        return {**summary, "current_version": row["version"], "changes": changes, "history": history, "render": rendered,
                "options": {key: [item.text for item in values] for key, values in content.choices.items()},
                "keywords": content.keywords, "missing": content.missing, "concerns": content.concerns,
                "origin": content.origin, "fit_before": coverage(before_values), "fit_after": coverage(after_values),
                "scores": scores, "unsupported_slots": unsupported, "stale_evidence_slots": stale,
                "comparison": comparison, "against": against,
                "layout": {"before": before_order, "after": after_order, "order": order,
                           "allow_reorder": snapshot.allow_reorder, "optional": snapshot.optional_sections}}

    def _job(self, row):
        try:
            return self.workspace.jobs.get(row["job_id"])
        except JobError as error:
            if error.status == 404:
                return None
            raise

    def _scores(self, row, job, career, before, after):
        if job is None:
            return None
        moment = datetime.now(UTC)
        context = replace(self.workspace.matching.context(moment.date(), private=False), preferences=career.preferences)
        labels = confirmed_skill_labels(context.evidence, moment.date())

        def score(values):
            text = _clean(unicodedata.normalize("NFKC", " ".join(values.values()))).casefold()
            skills = [{"name": label} for label in labels if _phrase(label, text)]
            projected = replace(context, evidence={"skill": skills})
            return evaluate(row["job_id"], job.details, job.status, projected, moment).score

        return {"before": score(before), "after": score(after)}

    def bootstrap(self, draft_offset=0):
        with self._db() as db:
            profiles = [self._career(db, row["id"]) for row in db.execute("SELECT id FROM careers ORDER BY rowid")]
            drafts = [self._summary(db, row, self._content(db, row), row["version"]) for row in db.execute(
                "SELECT * FROM drafts ORDER BY rowid DESC LIMIT 101 OFFSET ?", (draft_offset,))]
        shortlisted = self.workspace.search(OpportunitySearch(view="shortlisted", sort="recent", show_filtered=True), 50, 0, private=False)
        return {"careers": profiles, "drafts": drafts[:100], "more_drafts": len(drafts) > 100,
                "templates": [item for item in self.templates.list() if item.locked],
                "shortlisted": shortlisted.items}

    def edit(self, identifier, command: EditDraft):
        with self._db(write=True) as db:
            row = self._draft(db, identifier, command.expected_version)
            current = self._content(db, row)
            if set(command.values) - set(current.before):
                raise TemplateError(422, "Resume values must refer to slots in the pinned template.")
            try:
                values = SlotValues(values=current.values | command.values).values
            except ValidationError:
                raise TemplateError(422, "The combined resume content exceeds the supported limits.") from None
            layout = command.model_dump(exclude_unset=True, include={"section_order", "included_sections"})
            updated = current.model_copy(update={"values": values, "origin": "edited", **layout})
            snapshot = self.templates.get(UUID(row["template_id"]), row["template_version"]).snapshot
            presentation = _presentation(snapshot, updated)
            compose_snapshot(snapshot, presentation)
            updated.visible_slots = _layout(snapshot, presentation)[0]
            self._append(db, identifier, row["version"] + 1, updated)
        return self.detail(identifier)

    def copy_version(self, identifier, scope: VersionOperation, *, duplicate: bool):
        with self._db(write=True) as db:
            row = self._draft(db, identifier, scope.expected_version)
            content = self._content(db, row, scope.version)
            target, version = identifier, row["version"] + 1
            if duplicate:
                target, version = uuid4(), 1
                db.execute("INSERT INTO drafts VALUES (?, ?, ?, ?, ?, 1)",
                           (str(target), row["job_id"], row["career_id"], row["template_id"], row["template_version"]))
            self._append(db, target, version, content.model_copy(
                update={"origin": "duplicated" if duplicate else "restored"},
            ))
        return self.detail(target)

    def delete_version(self, identifier, scope: DeleteVersion):
        with self._db(write=True) as db:
            row = self._draft(db, identifier, scope.expected_version)
            if scope.version == row["version"]:
                raise TemplateError(409, "Restore another version before deleting the current version.")
            self._content(db, row, scope.version)
            for table in ("draft_reviews", "draft_renders", "draft_versions"):
                db.execute(f"DELETE FROM {table} WHERE draft_id = ? AND version = ?", (row["id"], scope.version))
        return self.detail(identifier)

    def regenerate(self, identifier, guard: VersionGuard):
        with self._db() as db:
            row = self._draft(db, identifier, guard.expected_version)
            career = self._career(db, row["career_id"])
            previous = self._content(db, row)
        template = self.templates.get(UUID(row["template_id"]), row["template_version"])
        content = self._generated(row["job_id"], career, template).model_copy(update={
            "origin": "regenerated", "section_order": previous.section_order, "included_sections": previous.included_sections,
        })
        content.visible_slots = _layout(template.snapshot, _presentation(template.snapshot, content))[0]
        with self._db(write=True) as db:
            self._draft(db, identifier, guard.expected_version)
            self._append(db, identifier, guard.expected_version + 1, content)
        return self.detail(identifier)

    def preview(self, identifier, version, *, original=False):
        with self._db() as db:
            row = self._draft(db, identifier)
            content = self._content(db, row, version)
        template = self.templates.get(UUID(row["template_id"]), row["template_version"])
        snapshot = template.snapshot
        return {"source": compose_snapshot(snapshot, _presentation(snapshot, content, original=original)),
                "page_limit": snapshot.page_limit}

    def comparison_pdf(self, identifier, version, *, original):
        if not original:
            with self._db() as db:
                row = self._draft(db, identifier)
                output = db.execute("SELECT * FROM draft_renders WHERE draft_id = ? AND version = ?",
                                    (row["id"], version)).fetchone()
                if output:
                    return self._render_parts(db, row, output)[1]
        preview = self.preview(identifier, version, original=original)
        pdf = compile_latex(preview["source"].encode("utf-8"))
        validate_pdf(pdf)
        return pdf

    @staticmethod
    def _render_binding(row, version, render_id, pages, page_limit):
        return (f"friday:render:{row['id']}:{row['job_id']}:{row['template_id']}:{row['template_version']}:"
                f"{version}:{render_id}:{pages}:{page_limit}").encode()

    def render(self, identifier: UUID, guard: VersionGuard, *, permit=None, reuse=False):
        with self._db() as db:
            row = self._draft(db, identifier, guard.expected_version)
            existing = reuse and db.execute("SELECT 1 FROM draft_renders WHERE draft_id = ? AND version = ?",
                                            (row["id"], row["version"])).fetchone()
        if existing:
            return self.detail(identifier)
        self._require_current_template(row)
        preview = self.preview(identifier, guard.expected_version)
        source = preview["source"].encode("utf-8")
        if permit:
            permit()
        pdf = compile_latex(source)
        pages = validate_pdf(pdf)
        render_id = str(uuid4())
        with self._db(write=True) as db:
            if permit:
                permit()
            row = self._draft(db, identifier, guard.expected_version)
            self._require_current_template(row)
            binding = self._render_binding(row, guard.expected_version, render_id, pages, preview["page_limit"])
            data = self.vault.encrypt(len(source).to_bytes(4, "big") + source + pdf,
                                      encrypted_data_exists=lambda: self._has_data(db), associated_data=binding)
            db.execute("""INSERT INTO draft_renders VALUES (?, ?, ?, ?, ?, 0, ?)
                          ON CONFLICT(draft_id, version) DO UPDATE SET id=excluded.id, pages=excluded.pages,
                          page_limit=excluded.page_limit, approved=0, data=excluded.data""",
                       (row["id"], guard.expected_version, render_id, pages, preview["page_limit"], data))
            db.execute("DELETE FROM render_approvals WHERE draft_id = ? AND version = ?", (row["id"], guard.expected_version))
        return self.detail(identifier)

    def _require_current_template(self, row):
        current = self.templates.get(UUID(row["template_id"]))
        if current.version != row["template_version"] or not current.locked:
            raise TemplateError(409, "The template has changed. Create a new draft from the updated locked template.")

    @staticmethod
    def _render_row(db, row, version, render_id):
        output = db.execute("SELECT * FROM draft_renders WHERE draft_id = ? AND version = ? AND id = ?",
                            (row["id"], version, str(render_id))).fetchone()
        if output is None:
            raise TemplateError(409, "This render is unavailable or was replaced. Reload the draft.")
        return output

    def _render_data(self, db, row, output):
        return self.vault.decrypt(output["data"], encrypted_data_exists=lambda: self._has_data(db),
                                  associated_data=self._render_binding(row, output["version"], output["id"],
                                                                       output["pages"], output["page_limit"]))

    def render_file(self, identifier, version, render_id, kind):
        with self._db() as db:
            row = self._draft(db, identifier)
            output = self._render_row(db, row, version, render_id)
            source, pdf = self._render_parts(db, row, output)
        return source if kind == "tex" else pdf

    def _render_parts(self, db, row, output):
        data = self._render_data(db, row, output)
        split = 4 + int.from_bytes(data[:4], "big")
        return data[4:split], data[split:]

    def approve_render(self, identifier: UUID, scope: RenderScope):
        self.review_renders(RenderReview(drafts=[RenderDecision(
            draft_id=identifier, version=scope.expected_version, render_id=scope.render_id,
        )], decision="approve"))
        return self.detail(identifier)

    @staticmethod
    def _approval(db, row, version):
        return db.execute("SELECT * FROM render_approvals WHERE draft_id = ? AND version = ?",
                          (row["id"], version)).fetchone()

    @staticmethod
    def _approval_digest(row, content, output, pdf, job):
        return sha256(b"\x00".join((
            TailoringStore._render_binding(row, output["version"], output["id"], output["pages"], output["page_limit"]),
            content.model_dump_json().encode(), sha256(pdf).digest(), job.details.model_dump_json().encode(),
        ))).hexdigest()

    def _approval_scope(self, db, row, output, evidence):
        self._require_current_template(row)
        content = self._content(db, row)
        changes = _changes(content)
        if any(item["unsupported"] for item in changes):
            raise TemplateError(409, "Replace unsupported wording before approving the PDF.")
        self._check_evidence((ref for item in changes for ref in item["evidence"]), evidence)
        if self._summary(db, row, content, row["version"])["status"] != "preliminary_approved":
            raise TemplateError(409, "Complete content approval before approving the rendered PDF.")
        job = self._job(row)
        if job is None or content.job_digest != _job_digest(job.details):
            raise TemplateError(409, "The target listing changed or is unavailable. Regenerate before approval.")
        source, pdf = self._render_parts(db, row, output)
        expected = self.templates.get(UUID(row["template_id"]), row["template_version"]).snapshot
        if source != compose_snapshot(expected, _presentation(expected, content)).encode():
            raise TemplateError(409, "The render does not match the locked source. Compile it again.")
        checks = _checks(content, pdf, output["pages"], output["page_limit"])
        if not checks["page_limit_met"]:
            raise TemplateError(409, "Shorten the resume and render a new version within the page limit.")
        if not checks["text_extractable"] or checks["missing_text_slots"]:
            raise TemplateError(409, "The PDF must contain extractable text for every visible resume value.")
        return self._approval_digest(row, content, output, pdf, job), pdf

    def review_renders(self, request: RenderReview):
        if len({scope.draft_id for scope in request.drafts}) != len(request.drafts):
            raise TemplateError(422, "Select each draft once per batch.")
        evidence = self._current_evidence() if request.decision == "approve" else set()
        with self._db(write=True) as db:
            for scope in request.drafts:
                row = self._draft(db, scope.draft_id, scope.version)
                output = self._render_row(db, row, scope.version, scope.render_id)
                if request.decision == "approve":
                    digest, _ = self._approval_scope(db, row, output, evidence)
                    db.execute("""INSERT INTO render_approvals VALUES (?, ?, ?, ?)
                                  ON CONFLICT(draft_id, version) DO UPDATE SET
                                  digest=excluded.digest, approved_at=excluded.approved_at""",
                               (row["id"], scope.version, digest, datetime.now(UTC).isoformat()))
                else:
                    db.execute("DELETE FROM render_approvals WHERE draft_id = ? AND version = ?", (row["id"], scope.version))
        return {"decision": request.decision, "drafts": request.drafts}

    def approved_document(self, job_id: UUID, scope: RenderDecision):
        """Resolve only the exact approved artifact for the requested job."""
        evidence = self._current_evidence()
        with self._db() as db:
            row = self._draft(db, scope.draft_id, scope.version)
            approval = self._approval(db, row, scope.version)
            if row["job_id"] != str(job_id) or not approval:
                raise TemplateError(409, "No current approved document matches this target job and version.")
            output = self._render_row(db, row, scope.version, scope.render_id)
            digest, pdf = self._approval_scope(db, row, output, evidence)
            if digest != approval["digest"]:
                raise TemplateError(409, "The approved document scope changed. Review the current PDF again.")
            return pdf

    def review(self, request: ReviewRequest):
        if len({scope.draft_id for scope in request.drafts}) != len(request.drafts):
            raise TemplateError(422, "Select each draft once per batch.")
        results = []
        current_evidence = self._current_evidence() if request.decision == "approve" else set()
        with self._db(write=True) as db:
            for scope in request.drafts:
                row = self._draft(db, scope.draft_id, scope.version)
                content = self._content(db, row)
                if request.decision == "approve":
                    changes = _changes(content)
                    if any(item["unsupported"] for item in changes):
                        raise TemplateError(409, "Replace unsupported wording with a confirmed option or regenerate from confirmed evidence.")
                    self._check_evidence((ref for item in changes for ref in item["evidence"]), current_evidence)
                    pinned = self.templates.get(UUID(row["template_id"]), row["template_version"])
                    if pinned.status != "ready":
                        raise TemplateError(409, "The pinned template version must pass source validation.")
                identity = f"{scope.draft_id}:{scope.version}:{row['template_id']}:{row['template_version']}:"
                digest = sha256((identity + content.model_dump_json()).encode()).hexdigest()
                db.execute("INSERT INTO draft_reviews (draft_id, version, digest, decision, created) VALUES (?, ?, ?, ?, ?)",
                           (row["id"], scope.version, digest, request.decision, datetime.now(UTC).isoformat()))
                if request.decision == "reject":
                    db.execute("DELETE FROM render_approvals WHERE draft_id = ? AND version = ?",
                               (row["id"], scope.version))
                results.append(self._summary(db, row, content, scope.version))
        return results

    @staticmethod
    def _rewrite(content: DraftContent) -> RewriteInput:
        choices = [(key, [item.text for item in items if len(item.text) <= 300]) for key, items in content.choices.items()]
        chosen = [(key, wording) for key, wording in choices if len(wording) > 1][:8]
        if not chosen:
            raise TemplateError(409, "Generate a draft with multiple supported wording options first.")
        confirmed = " ".join(text for _, wording in chosen for text in wording).casefold()
        return RewriteInput(slots=[key for key, _ in chosen], wording=[wording for _, wording in chosen],
                            keywords=[word for word in content.keywords if _phrase(word, confirmed)][:12])

    def rewrite_input(self, scope: DraftScope) -> RewriteInput:
        with self._db() as db:
            content = self._content(db, self._draft(db, scope.draft_id, scope.version))
        self._check_evidence((ref for choices in content.choices.values() for item in choices for ref in item.evidence),
                             self._current_evidence())
        return self._rewrite(content)

    def apply_rewrite(self, scope: DraftScope, digest: str, result: RewriteResult):
        current = self._current_evidence()
        with self._db(write=True) as db:
            row = self._draft(db, scope.draft_id, scope.version)
            content = self._content(db, row)
            source = self._rewrite(content)
            if source.digest() != digest or not source.accepts(result):
                raise TemplateError(409, "The rewrite no longer matches this draft.")
            values = content.values | {source.slots[item.slot]: source.wording[item.slot][item.option] for item in result.choices}
            if values == content.values:
                raise TemplateError(409, "The wording review did not suggest a change to this version.")
            try:
                SlotValues(values=values)
            except ValidationError:
                raise TemplateError(422, "The combined resume content exceeds the supported limits.") from None
            adopted = content.model_copy(update={"values": values, "origin": "local_model"})
            self._check_evidence((ref for item in _changes(adopted) for ref in item["evidence"]), current)
            self._append(db, scope.draft_id, scope.version + 1, adopted)
        return self.detail(scope.draft_id)
