from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from backend.application_answers import (
    DEFAULT_FIELDS, PERSONAL_PATHS, STANDARD, AnswerEdit, AnswerScope, AnswerUpdate, AnswerVersion,
    ApplicationQuestion, ReviewQuestion, StandardField, bank_status, confirmed_facts, evidence_digest,
    manual_question, question_key, resolve_screening, resolve_standard,
)
from backend.cover_letters import CoverLetters
from backend.learning import Scope as LearningScope
from backend.job_matching import _COMMON_COUNTRIES, _countries, _country, evaluate, listing_requirements
from backend.job_models import JobError, OpportunitySearch, safe_job_url
from backend.resume_preparation import MAX_PREPARATIONS, _career_for
from backend.resume_tailoring import RenderDecision, TailoringStore, _job_digest
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard
from backend.vault import Vault, VaultError


class ApplicationScope(TemplateModel):
    application_id: UUID
    version: int = Field(strict=True, ge=1, le=2_000_000_000)


class ApplicationBatchPlan(TemplateModel):
    items: list[ApplicationScope] = Field(default_factory=list, max_length=MAX_PREPARATIONS)
    job_ids: list[UUID] = Field(default_factory=list, max_length=MAX_PREPARATIONS)
    career_id: UUID | None = None
    request_id: UUID

    @model_validator(mode="after")
    def distinct_selection(self):
        if bool(self.items) == bool(self.job_ids):
            raise ValueError("Choose jobs or existing application records.")
        keys = self.job_ids or [item.application_id for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Choose distinct jobs or applications.")
        return self


class ApplicationBatchTarget(TemplateModel):
    scope: ApplicationScope
    digest: str | None


class ApplicationBatchResult(TemplateModel):
    application_id: UUID
    prepared: bool
    issue: str | None = None


class ApplicationSettings(TemplateModel):
    career_id: UUID | None = None
    country: str | None = Field(default=None, max_length=100)


class ApplicationStart(ApplicationSettings):
    job_id: UUID


class ApplicationUpdate(ApplicationSettings, VersionGuard):
    fields: list[StandardField] = Field(default_factory=lambda: list(DEFAULT_FIELDS), max_length=len(STANDARD))


class QuestionEdit(ReviewQuestion, VersionGuard):
    pass


class ApplicationDocuments(VersionGuard):
    resume: RenderDecision | None = None
    letter: RenderDecision | None = None


class ApplicationRun(VersionGuard):
    request_id: UUID


class ApplicationData(TemplateModel):
    career_id: UUID | None = None
    country: str | None = None
    standard_fields: list[StandardField] = Field(default_factory=lambda: list(DEFAULT_FIELDS))
    questions: list[ApplicationQuestion] = Field(default_factory=list, max_length=30)
    resume: RenderDecision | None = None
    letter: RenderDecision | None = None


def _now():
    return datetime.now(UTC)


def application_link(job):
    if not job or job.status == "expired":
        return None
    return safe_job_url(job.details.application_url or job.details.posting_url)


class Applications:
    def __init__(self, tailoring: TailoringStore, letters: CoverLetters):
        self.tailoring, self.letters = tailoring, letters
        self.workspace = tailoring.workspace
        self.knowledge = tailoring.knowledge
        self.profiles = self.knowledge.profile_store
        root = self.profiles.data_dir / "applications"
        self.path = root / "applications.sqlite3"
        self.vault = Vault(root / "private" / "applications.key")

    @contextmanager
    def _db(self, *, write=False):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=3)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS applications (
                        id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE, version INTEGER NOT NULL,
                        created TEXT NOT NULL, updated TEXT NOT NULL, prepared TEXT, preparation_digest TEXT,
                        prepared_input_version INTEGER, prepared_ready INTEGER, data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS answers (
                        id TEXT PRIMARY KEY, version INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_settings (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, data TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS agent_memory (
                        id TEXT PRIMARY KEY, revision INTEGER NOT NULL, updated REAL NOT NULL, data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS browser_inspections (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, updated TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS application_executions (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        destination_key TEXT UNIQUE, job_key TEXT UNIQUE,
                        request_id TEXT UNIQUE, status TEXT NOT NULL, receipt TEXT, updated TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS application_outcome_context (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS application_preparation_activity (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        first_prepared TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS career_learning_goals (
                        id TEXT PRIMARY KEY, career_id TEXT NOT NULL, version INTEGER NOT NULL, data BLOB NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS career_learning_goals_scope ON career_learning_goals(career_id);
                    CREATE TABLE IF NOT EXISTS conversations (
                        id TEXT PRIMARY KEY, updated TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS conversation_turns (
                        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                        created TEXT NOT NULL, data BLOB NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS conversation_turns_scope ON conversation_turns(conversation_id);
                    CREATE TABLE IF NOT EXISTS career_assessments (
                        id TEXT PRIMARY KEY, career_id TEXT NOT NULL, created TEXT NOT NULL, data BLOB NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS career_assessments_scope ON career_assessments(career_id, created);
                    CREATE TABLE IF NOT EXISTS career_actions (
                        id TEXT PRIMARY KEY, career_id TEXT NOT NULL, version INTEGER NOT NULL, data BLOB NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS career_actions_scope ON career_actions(career_id);
                    CREATE TABLE IF NOT EXISTS gmail_connection (
                        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS gmail_send_connection (
                        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS calendar_connection (
                        singleton INTEGER PRIMARY KEY CHECK(singleton = 1), data BLOB NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS interviews (
                        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES applications(id),
                        source TEXT REFERENCES recruitment_mail(id), source_kind TEXT, version INTEGER NOT NULL,
                        status TEXT NOT NULL, fingerprint TEXT UNIQUE, data BLOB NOT NULL, UNIQUE(source,source_kind)
                    );
                    CREATE TABLE IF NOT EXISTS outreach_conversations (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        interval_days INTEGER NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
                        snoozed_until TEXT, reply_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS outreach_messages (
                        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES outreach_conversations(application_id),
                        kind TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL, updated TEXT NOT NULL,
                        approval BLOB, delivery BLOB, fingerprint TEXT UNIQUE, reply_key TEXT UNIQUE
                    );
                    CREATE INDEX IF NOT EXISTS outreach_by_application ON outreach_messages(application_id,updated);
                    CREATE TABLE IF NOT EXISTS outreach_versions (
                        id TEXT NOT NULL REFERENCES outreach_messages(id), version INTEGER NOT NULL,
                        created TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(id,version)
                    );
                    CREATE TABLE IF NOT EXISTS recruitment_mail (
                        id TEXT PRIMARY KEY, received TEXT, application_id TEXT REFERENCES applications(id),
                        kind TEXT, decision TEXT, data BLOB
                    );
                    CREATE INDEX IF NOT EXISTS recruitment_application ON recruitment_mail(application_id, received);
                    CREATE TABLE IF NOT EXISTS recruitment_replies (
                        message_id TEXT PRIMARY KEY REFERENCES recruitment_mail(id),
                        application_id TEXT NOT NULL REFERENCES applications(id), received TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS gmail_audit (
                        id INTEGER PRIMARY KEY, at TEXT NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS application_dispatch_days (
                        request_id TEXT PRIMARY KEY, day TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS application_dispatch_day ON application_dispatch_days(day);
                    CREATE TABLE IF NOT EXISTS application_batches (
                        id TEXT PRIMARY KEY, created TEXT NOT NULL, status TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS application_batch_items (
                        batch_id TEXT NOT NULL REFERENCES application_batches(id),
                        application_id TEXT NOT NULL REFERENCES applications(id),
                        revision INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, scope BLOB,
                        PRIMARY KEY(batch_id, application_id)
                    );
                    CREATE TABLE IF NOT EXISTS answer_versions (
                        id TEXT NOT NULL REFERENCES answers(id), version INTEGER NOT NULL, created TEXT NOT NULL, data BLOB NOT NULL,
                        PRIMARY KEY(id, version)
                    );
                    CREATE TABLE IF NOT EXISTS external_applications (
                        application_id TEXT PRIMARY KEY REFERENCES applications(id),
                        link_key TEXT UNIQUE, revision INTEGER NOT NULL,
                        monitor INTEGER NOT NULL, next_check TEXT, checked TEXT, issue TEXT, data BLOB NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS external_checks ON external_applications(monitor,next_check);
                    CREATE TABLE IF NOT EXISTS external_application_events (
                        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES applications(id),
                        kind TEXT NOT NULL, received TEXT NOT NULL, source TEXT NOT NULL,
                        UNIQUE(application_id,kind,source)
                    );
                    CREATE VIEW IF NOT EXISTS application_status_evidence AS
                        SELECT id,application_id,kind,received,'gmail' AS source FROM recruitment_mail
                        WHERE decision IN ('automatic','confirmed')
                        UNION ALL
                        SELECT id,application_id,kind,received,source FROM external_application_events x
                        WHERE NOT EXISTS (
                            SELECT 1 FROM recruitment_mail m WHERE m.application_id=x.application_id
                              AND m.decision IN ('automatic','confirmed') AND (
                                m.kind=x.kind OR (m.kind IN ('offer','rejected') AND x.kind IN ('offer','rejected'))
                              )
                        );
                    CREATE VIEW IF NOT EXISTS external_tracking_issues AS
                        SELECT e.application_id, CASE WHEN EXISTS (
                            SELECT 1 FROM external_application_events x JOIN recruitment_mail m USING(application_id)
                            WHERE x.application_id=e.application_id AND x.kind IN ('offer','rejected')
                              AND m.kind IN ('offer','rejected') AND m.decision IN ('automatic','confirmed') AND x.kind<>m.kind
                        ) THEN 'conflicting_status' ELSE e.issue END AS issue FROM external_applications e;
                """)
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                with db:
                    yield db
            finally:
                db.close()
        except (OSError, sqlite3.Error):
            raise TemplateError(503, "Application storage is unavailable.") from None

    @staticmethod
    def _has_data(db):
        return bool(db.execute("""SELECT EXISTS(SELECT 1 FROM applications) OR EXISTS(SELECT 1 FROM answer_versions)
            OR EXISTS(SELECT 1 FROM agent_memory) OR EXISTS(SELECT 1 FROM career_learning_goals)
            OR EXISTS(SELECT 1 FROM career_assessments) OR EXISTS(SELECT 1 FROM career_actions)
            OR EXISTS(SELECT 1 FROM conversation_turns)
            OR EXISTS(SELECT 1 FROM gmail_connection) OR EXISTS(SELECT 1 FROM gmail_send_connection)
            OR EXISTS(SELECT 1 FROM calendar_connection) OR EXISTS(SELECT 1 FROM interviews)
            OR EXISTS(SELECT 1 FROM outreach_versions) OR EXISTS(SELECT 1 FROM external_applications)
            OR EXISTS(SELECT 1 FROM recruitment_mail WHERE data IS NOT NULL)""").fetchone()[0])

    @staticmethod
    def _binding(kind, identifier, version):
        return f"friday:application:{kind}:{identifier}:{version}".encode()

    def _seal(self, db, kind, identifier, version, model):
        return self.vault.encrypt(model.model_dump_json().encode(), encrypted_data_exists=lambda: self._has_data(db),
                                  associated_data=self._binding(kind, identifier, version))

    def _open(self, db, kind, identifier, version, data, model):
        raw = self.vault.decrypt(data, encrypted_data_exists=lambda: self._has_data(db),
                                 associated_data=self._binding(kind, identifier, version))
        return model.model_validate_json(raw)

    def _application(self, db, identifier, expected=None):
        row = db.execute("SELECT * FROM applications WHERE id = ?", (str(identifier),)).fetchone()
        if row is None:
            raise TemplateError(404, "Application record not found.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "The application changed. Open its current version.")
        data = self._open(db, "record", f"{row['id']}:{row['job_id']}", row["version"], row["data"], ApplicationData)
        return row, data

    def _career(self, identifier):
        return next((career for career in self.tailoring.configured_careers() if career.id == identifier), None)

    @staticmethod
    def _country_input(country):
        clean = " ".join((country or "").split())
        return clean or None

    def create(self, command: ApplicationStart):
        with self._db(write=True) as db:
            job, aliases = self.workspace.jobs.identity(str(command.job_id))
            identifiers = [job.id, *aliases]
            prior = db.execute(f"SELECT id FROM applications WHERE job_id IN ({','.join('?' for _ in identifiers)}) "
                               "ORDER BY created, id LIMIT 1", identifiers).fetchone()
            if prior:
                identifier = prior["id"]
            else:
                career = _career_for(job, self.tailoring.configured_careers(), command.career_id)
                if command.career_id and not career:
                    raise TemplateError(404, "Career profile not found.")
                identifier = str(uuid4())
                content = ApplicationData(career_id=career.id if career else None, country=self._country_input(command.country))
                data = self._seal(db, "record", f"{identifier}:{job.id}", 1, content)
                moment = _now().isoformat()
                db.execute("""INSERT INTO applications (id, job_id, version, created, updated, data)
                              VALUES (?, ?, 1, ?, ?, ?)""", (identifier, job.id, moment, moment, data))
        return self.detail(identifier)

    def _save(self, db, row, data):
        version = row["version"] + 1
        ciphertext = self._seal(db, "record", f"{row['id']}:{row['job_id']}", version, data)
        if row["prepared"]:
            db.execute("INSERT OR IGNORE INTO application_preparation_activity VALUES (?,?)", (row["id"], row["prepared"]))
        db.execute("""UPDATE applications SET version = ?, data = ?, updated = ?, prepared = NULL,
                      preparation_digest = NULL, prepared_input_version = NULL, prepared_ready = NULL WHERE id = ?""",
                   (version, ciphertext, _now().isoformat(), row["id"]))

    def settings(self, identifier, command: ApplicationUpdate):
        if command.career_id and not self._career(command.career_id):
            raise TemplateError(404, "Career profile not found.")
        with self._db(write=True) as db:
            row, data = self._application(db, identifier, command.expected_version)
            if data.career_id != command.career_id:
                data.resume = data.letter = None
            data.career_id = command.career_id
            data.country = self._country_input(command.country)
            data.standard_fields = list(dict.fromkeys(command.fields))
            self._save(db, row, data)
        return self.detail(identifier)

    def question(self, identifier, command: QuestionEdit, question_id=None):
        with self._db(write=True) as db:
            row, data = self._application(db, identifier, command.expected_version)
            if any(question.id != question_id and question_key(question.text) == question_key(command.text)
                   for question in data.questions):
                raise TemplateError(409, "This question is already on the application.")
            question = ApplicationQuestion(**command.model_dump(exclude={"expected_version", "kind"}),
                                           id=question_id or uuid4(),
                                           kind="manual" if manual_question(command.text) else command.kind)
            if question_id is None:
                if len(data.questions) >= 30:
                    raise TemplateError(422, "An application can have up to 30 screening questions.")
                data.questions.append(question)
            elif not any(item.id == question_id for item in data.questions):
                raise TemplateError(404, "Screening question not found.")
            else:
                data.questions = [question if item.id == question_id else item for item in data.questions]
            self._save(db, row, data)
        return self.detail(identifier)

    def _answers(self, db):
        rows = db.execute("""SELECT v.* FROM answers a JOIN answer_versions v USING(id, version)
                             ORDER BY v.id""")
        return [(row["id"], self._open(db, "answer", row["id"], row["version"], row["data"], AnswerVersion)) for row in rows]

    def answer_bank(self, identifier=None):
        with self._db() as db:
            rows = list(db.execute("SELECT * FROM answer_versions WHERE id = ? ORDER BY version DESC", (str(identifier),))) if identifier else list(
                db.execute("""SELECT v.* FROM answers a JOIN answer_versions v USING(id, version) ORDER BY v.created DESC"""))
            if identifier and not rows:
                raise TemplateError(404, "Answer not found.")
            answers = [(row, self._open(db, "answer", row["id"], row["version"], row["data"], AnswerVersion)) for row in rows]
        facts, today = confirmed_facts(self.knowledge), _now().date()
        return [dict(id=row["id"], version=row["version"], created=row["created"],
                     status=bank_status(answer, facts, today), **answer.model_dump(exclude={"evidence_digest"})) for row, answer in answers]

    def save_answer(self, answer: AnswerEdit, identifier=None):
        if manual_question(answer.question):
            raise TemplateError(422, "Handle sensitive declarations and consent questions manually.")
        if answer.scope.career_id and not self._career(answer.scope.career_id):
            raise TemplateError(404, "Career profile not found.")
        if len(set(answer.evidence_ids)) != len(answer.evidence_ids):
            raise TemplateError(422, "Select each evidence reference once.")
        content = AnswerVersion(**answer.model_dump(exclude={"expected_version"}))
        corrected = False
        with self._db(write=True) as db:
            if identifier is None:
                identifier, version = str(uuid4()), 1
                db.execute("INSERT INTO answers VALUES (?, 1)", (identifier,))
            else:
                head = self._answer_head(db, identifier, answer.expected_version)
                previous = self._open(db, "answer", str(identifier), head["version"], head["data"], AnswerVersion)
                corrected = previous.answer != content.answer
                identifier, version = str(identifier), head["version"] + 1
            self._save_answer(db, identifier, version, content)
        learning = getattr(self, "learning", None)
        if learning and corrected:
            learning.capture(LearningScope(career_id=content.scope.career_id, setting="answer_review", task="application"),
                             "screening_first", "answer_correction", f"{identifier}:{version}")
        return self.answer_bank(identifier)[0]

    @staticmethod
    def _answer_head(db, identifier, expected):
        row = db.execute("""SELECT v.* FROM answers a JOIN answer_versions v USING(id, version)
                            WHERE a.id = ?""", (str(identifier),)).fetchone()
        if row is None:
            raise TemplateError(404, "Answer not found.")
        if row["version"] != expected:
            raise TemplateError(409, "The answer changed. Review its current revision.")
        return row

    def _save_answer(self, db, identifier, version, answer):
        encrypted = self._seal(db, "answer", identifier, version, answer)
        db.execute("INSERT INTO answer_versions VALUES (?, ?, ?, ?)", (identifier, version, _now().isoformat(), encrypted))
        db.execute("UPDATE answers SET version = ? WHERE id = ?", (version, identifier))

    def confirm_answer(self, identifier, guard, *, confirmed=True):
        with self._db(write=True) as db:
            row = self._answer_head(db, identifier, guard.expected_version)
            answer = self._open(db, "answer", str(identifier), row["version"], row["data"], AnswerVersion)
            if confirmed and (manual_question(answer.question) or (answer.valid_until and answer.valid_until < _now().date())):
                raise TemplateError(409, "Update this answer before confirming it.")
            digest = evidence_digest(answer.evidence_ids, confirmed_facts(self.knowledge)) if confirmed else None
            if confirmed and digest is None:
                raise TemplateError(409, "Every cited reference must still contain confirmed evidence.")
            self._save_answer(db, str(identifier), row["version"] + 1, answer.model_copy(
                update={"confirmed": confirmed, "withdrawn": not confirmed, "evidence_digest": digest},
            ))
        return self.answer_bank(identifier)[0]

    def _job(self, row):
        try:
            return self.workspace.jobs.identity(row["job_id"])
        except JobError as error:
            if error.status == 404:
                return None, []
            raise

    def _context(self, job, data, rules):
        countries, complete = _countries(job.details, rules.requirements, set(_COMMON_COUNTRIES)) if job else (set(), False)
        country = data.country or (next(iter(countries)) if len(countries) == 1 and complete else None)
        conflict = bool(data.country and complete and countries and _country(data.country) not in countries)
        return AnswerScope(country=country, employer=job.details.company if job else None,
                           role=job.details.title if job else None, career_id=data.career_id), conflict

    def map_browser_fields(self, application, version, fields, *, resolve_values=False):
        with self._db() as db:
            row, data = self._application(db, application, version)
            job, _ = self._job(row)
            rules = listing_requirements(job.details) if job else None
            context, conflict = self._context(job, data, rules)
            answers = self._answers(db)
        facts = confirmed_facts(self.knowledge)
        personal = self.profiles.confirmed_application_values(PERSONAL_PATHS, authorized=True)
        authorizations = self.profiles.confirmed_work_authorizations(authorized=True)
        today = _now().date()
        terms = [*(rules.requirements.required_skills or []), *rules.requirements.preferred_skills] if rules else []
        resolved = {}
        for field in fields:
            field["availability"] = "manual"
            if field["mapping"] not in ("standard", "screening"):
                continue
            result = " ".join(field["label"].split())
            try:
                question = ApplicationQuestion(text=result, standard=field["standard"])
            except ValueError:
                continue
            if question.standard:
                resolution = resolve_standard(question, context=context, personal=personal, authorizations=authorizations,
                                              facts=facts, country_conflict=conflict, today=today)
            else:
                resolution = resolve_screening(question, context=context, answers=answers, facts=facts,
                                               today=today, job_terms=terms, country_conflict=conflict)
            field["availability"] = resolution["status"]
            if resolve_values and resolution["status"] == "answered":
                resolved[field["control"]] = resolution["value"]
        return resolved

    def _document(self, kind, job_id, career_id, scope):
        if not scope or not job_id or not career_id:
            return False
        with self.tailoring._db() as db:
            draft = self.tailoring._draft(db, scope.draft_id)
        if draft["career_id"] != str(career_id):
            raise TemplateError(409, "The approved document belongs to a different career profile.")
        if kind == "resume":
            return self.tailoring.approved_document(UUID(job_id), scope)
        return self.letters.file(scope, approved_job=UUID(job_id))

    def browser_document(self, application, version, kind):
        with self._db() as db:
            row, data = self._application(db, application, version)
            job, _ = self._job(row)
            scope = getattr(data, kind)
            if scope is None:
                return "missing", None
            try:
                pdf = self._document(kind, job.id if job and job.status != "expired" else None, data.career_id, scope)
            except (TemplateError, VaultError):
                return "outdated", None
        return ("approved", pdf) if pdf else ("outdated", None)

    def _document_state(self, kind, job_id, career_id, scope):
        if scope is None:
            return "missing"
        try:
            return "approved" if self._document(kind, job_id, career_id, scope) else "outdated"
        except (TemplateError, VaultError):
            return "outdated"

    def _document_options(self, job_id, career_id):
        choices = {"resume": [], "letter": []}
        if not job_id or not career_id:
            return choices
        with self.tailoring._db() as db:
            records = list(db.execute("""
                SELECT 'resume' AS kind, d.id, d.version, r.id AS render_id FROM drafts d
                JOIN draft_renders r ON r.draft_id = d.id AND r.version = d.version
                JOIN render_approvals a ON a.draft_id = r.draft_id AND a.version = r.version
                WHERE d.job_id = ? AND d.career_id = ?
                UNION ALL
                SELECT 'letter', d.id, l.version, v.render_id FROM drafts d
                JOIN cover_letters l ON l.draft_id = d.id
                JOIN cover_letter_versions v ON v.draft_id = l.draft_id AND v.version = l.version
                WHERE d.job_id = ? AND d.career_id = ? AND v.approval IS NOT NULL
                ORDER BY id, kind
            """, (job_id, str(career_id), job_id, str(career_id))))
        for row in records:
            scope = RenderDecision(draft_id=row["id"], version=row["version"], render_id=row["render_id"])
            if self._document_state(row["kind"], job_id, career_id, scope) == "approved":
                choices[row["kind"]].append(scope)
        return choices

    def set_documents(self, identifier, command: ApplicationDocuments):
        with self._db(write=True) as db:
            row, data = self._application(db, identifier, command.expected_version)
            job, _ = self._job(row)
            for kind in ("resume", "letter"):
                scope = getattr(command, kind)
                if scope and not self._document(kind, job.id if job else None, data.career_id, scope):
                    raise TemplateError(409, "Select a current approved document for this job and career profile.")
                setattr(data, kind, scope)
            self._save(db, row, data)
        return self.detail(identifier)

    def _summary(self, row, data):
        job, _ = self._job(row)
        return {"id": row["id"], "job_id": job.id if job else row["job_id"], "version": row["version"],
                "title": job.details.title if job else None, "company": job.details.company if job else None,
                "career_id": data.career_id, "created": row["created"], "updated": row["updated"],
                "prepared": row["prepared"], "prepared_ready": None if row["prepared_ready"] is None else bool(row["prepared_ready"])}

    def _details(self, row, data, answers, privacy, db=None):
        job, aliases = self._job(row)
        rules = listing_requirements(job.details) if job else None
        context, conflict = self._context(job, data, rules)
        career = self._career(data.career_id)
        now = _now()
        today = now.date()
        facts = confirmed_facts(self.knowledge)
        personal = self.profiles.confirmed_application_values(PERSONAL_PATHS, authorized=True)
        authorization = self.profiles.confirmed_work_authorizations(authorized=True)
        questions = [
            {"id": field, "text": STANDARD[field], "standard": field, "required": True,
             **resolve_standard(ApplicationQuestion(text=STANDARD[field], standard=field), context=context, personal=personal,
                                authorizations=authorization, facts=facts, country_conflict=conflict, today=today)}
            for field in data.standard_fields
        ]
        terms = [*(rules.requirements.required_skills or []), *rules.requirements.preferred_skills] if rules else []
        questions.extend({**item.model_dump(), **resolve_screening(item, context=context, answers=answers, facts=facts, today=today,
                                                                  job_terms=terms, country_conflict=conflict)}
                         for item in data.questions)
        documents = {kind: {"scope": getattr(data, kind), "status": self._document_state(kind, job.id if job else None,
                       data.career_id, getattr(data, kind))} for kind in ("resume", "letter")}
        match = None
        if job and career:
            match_context = replace(self.workspace.matching.context(today), preferences=career.preferences)
            match = evaluate(job.id, job.details, job.status, match_context, now)
        concerns = []
        if job is None:
            concerns.append("job_unavailable")
        if not career:
            concerns.append("career_required")
        if conflict:
            concerns.append("country_conflict")
        if aliases and self._duplicate_exists(row, [job.id, *aliases], db=db):
            concerns.append("duplicate_listing")
        if match and match.eligibility != "eligible":
            concerns.append(match.eligibility)
        if match and match.missing_requirements:
            concerns.append("missing_qualifications")
        for kind, document in documents.items():
            if document["status"] == "outdated":
                concerns.append(f"{kind}_outdated")
        unanswered = sum(item["required"] and item["status"] != "answered" for item in questions)
        ready = not concerns and not unanswered and all(item["status"] == "approved" for item in documents.values())
        if not privacy:
            for item in questions:
                for key in ("value", "suggestions", "evidence"):
                    item.pop(key, None)
        return {**self._summary(row, data), "context": context, "country_override": data.country, "questions": questions,
                "application_link": application_link(job) if privacy else None,
                "standard_fields": data.standard_fields, "documents": documents, "ready": ready, "unanswered": unanswered,
                "concerns": concerns, "eligible": match.eligibility if match else None,
                "eligibility_checks": [item for item in match.checks if item.outcome != "met"] if match and privacy else [],
                "missing_qualifications": match.missing_requirements if match and privacy else []}

    def _duplicate_exists(self, row, job_ids, *, db=None):
        if db is None:
            with self._db() as connection:
                return self._duplicate_exists(row, job_ids, db=connection)
        return db.execute(f"SELECT 1 FROM applications WHERE id <> ? AND job_id IN ({','.join('?' for _ in job_ids)})",
                          (row["id"], *job_ids)).fetchone() is not None

    def detail(self, identifier, *, options=False):
        with self._db() as db:
            row, data = self._application(db, identifier)
            answers = self._answers(db)
            recruitment = self._recruitment(db, row["id"])
        view = self._details(row, data, answers, privacy=True)
        learning = getattr(self, "learning", None)
        if learning and learning.effective("answer_review", data.career_id, "application") == "screening_first":
            view["questions"].sort(key=lambda question: bool(question.get("standard")))
        view["recruitment"] = dict(recruitment) if recruitment else None
        if options:
            view["document_options"] = self._document_options(view["job_id"], data.career_id)
        return view

    def workspace_view(self, offset):
        with self._db() as db:
            rows = list(db.execute("SELECT id FROM applications ORDER BY created DESC, id LIMIT 21 OFFSET ?", (offset,)))
            records = [self._application(db, row["id"]) for row in rows[:20]]
            summaries = [self._tracking(db, row, data) for row, data in records]
        jobs = self.workspace.search(OpportunitySearch(view="shortlisted", show_filtered=True), 50, 0, private=False)
        return {"applications": summaries, "more": len(rows) > 20,
                "careers": [{"id": career.id, "name": career.name} for career in self.tailoring.configured_careers()],
                "jobs": [{"id": item.id, "title": item.title, "company": item.company} for item in jobs.items], "fields": STANDARD}

    @staticmethod
    def _recruitment(db, identifier):
        return db.execute("""SELECT kind,received FROM application_status_evidence
            WHERE application_id=? AND kind<>'recruiter'
            ORDER BY CASE kind WHEN 'offer' THEN 0 WHEN 'rejected' THEN 0 WHEN 'interview' THEN 1
                               WHEN 'assessment' THEN 1 ELSE 2 END,received DESC,id LIMIT 1""", (identifier,)).fetchone()

    def _tracking(self, db, row, data):
        summary = self._summary(row, data)
        identifier = row["id"]
        job, _ = self._job(row)
        execution = db.execute("SELECT status FROM application_executions WHERE application_id=?", (identifier,)).fetchone()
        batch = db.execute("""SELECT status,reason FROM application_batch_items WHERE application_id=?
            ORDER BY rowid DESC LIMIT 1""", (identifier,)).fetchone()
        inspection = db.execute("SELECT status FROM browser_inspections WHERE application_id=?", (identifier,)).fetchone()
        recruitment = self._recruitment(db, identifier)
        status = execution["status"] if execution else None
        external = db.execute("SELECT issue FROM external_tracking_issues WHERE application_id=?", (identifier,)).fetchone()
        intervention = external["issue"] if external else None
        if status in {"failed", "uncertain", "manual_intervention"}:
            intervention = status
        elif status != "submitted" and batch and batch["status"] in {"manual_intervention", "failed", "uncertain"}:
            intervention = batch["reason"] or batch["status"]
        elif status != "submitted" and inspection and inspection["status"] in {
            "captcha", "login", "mfa", "restricted", "unsupported", "manual_only", "manual_navigation", "expired",
        }:
            intervention = inspection["status"]
        lane = ("outcome" if recruitment and recruitment["kind"] in {"offer", "rejected"} else
                "interview" if recruitment and recruitment["kind"] in {"interview", "assessment"} else
                "submitted" if status == "submitted" or recruitment else
                "intervention" if intervention else "prepared" if row["prepared"] else "draft")
        return {**summary, "lane": lane, "execution_status": status,
                "recruitment": dict(recruitment) if recruitment else None,
                "intervention": intervention,
                "deadline": job.details.deadline if job else None, "application_link": application_link(job)}

    def timeline(self, identifier):
        with self._db() as db:
            self._application(db, identifier)
            events = [dict(item) for item in db.execute("""SELECT CASE source WHEN 'gmail' THEN 'recruitment' ELSE source END
                AS channel,kind AS label,received AS at
                FROM application_status_evidence WHERE application_id=? AND received IS NOT NULL
                UNION ALL SELECT 'outreach',kind || ' ' || status,updated FROM outreach_messages WHERE application_id=?
                ORDER BY at DESC LIMIT 30""", (str(identifier), str(identifier)))]
        return events

    def review_queue(self, offset):
        with self._db() as db:
            rows = list(db.execute("SELECT id FROM applications ORDER BY updated DESC, id LIMIT 21 OFFSET ?", (offset,)))
            records = [self._application(db, row["id"]) for row in rows[:20]]
            answers = self._answers(db)
            tracking = {row["id"]: self._tracking(db, row, data) for row, data in records}
        return {"items": [
            {**item, **tracking[row["id"]], "questions": [question for question in item["questions"] if question["status"] != "answered"]}
            for row, data in records if (tracking[row["id"]]["lane"] in {"draft", "prepared", "intervention"}
                                         or tracking[row["id"]]["intervention"])
            for item in [self._details(row, data, answers, privacy=False)]
            if not item["ready"] or tracking[row["id"]]["intervention"]
        ], "more": len(rows) > 20}

    def intake_batch(self, command):
        if command.items:
            return command.items, []
        scopes, issues = [], []
        for job_id in command.job_ids:
            try:
                record = self.create(ApplicationStart(job_id=job_id, career_id=command.career_id))
                scope = ApplicationScope(application_id=record["id"], version=record["version"])
                if scope not in scopes:
                    scopes.append(scope)
            except (JobError, TemplateError, VaultError):
                issues.append({"job_id": job_id, "issue": "Application record could not be prepared."})
        return scopes, issues

    def plan(self, scope):
        with self._db() as db:
            row, data = self._application(db, scope.application_id, scope.version)
        return self._plan(row, data)

    def _plan(self, row, data):
        job, _ = self._job(row)
        if not job:
            raise TemplateError(409, "The target listing is unavailable.")
        career = self._career(data.career_id) or _career_for(job, self.tailoring.configured_careers(), data.career_id)
        return sha256(f"{job.id}:{_job_digest(job.details)}:{career.id if career else ''}:{career.version if career else 0}".encode()).hexdigest()

    def prepare(self, scope, digest, permit):
        permit()
        with self._db(write=True) as db:
            row, data = self._application(db, scope.application_id)
            if row["prepared_input_version"] == scope.version and row["preparation_digest"] == digest:
                return
            if row["version"] != scope.version or self._plan(row, data) != digest:
                raise TemplateError(409, "The application, listing or career profile changed after planning.")
            job, _ = self._job(row)
            if job is None:
                raise TemplateError(409, "The target listing is unavailable.")
            career = self._career(data.career_id) or _career_for(job, self.tailoring.configured_careers(), data.career_id)
            if career:
                data.career_id = career.id
            options = self._document_options(job.id, data.career_id)
            for kind, docs in options.items():
                if getattr(data, kind) is None and len(docs) == 1:
                    setattr(data, kind, docs[0])
            ready = self._details(row, data, self._answers(db), privacy=False, db=db)["ready"]
            permit()
            if self._plan(row, data) != digest:
                raise TemplateError(409, "The listing or career profile changed after planning.")
            self._save(db, row, data)
            prepared = _now().isoformat()
            db.execute("INSERT OR IGNORE INTO application_preparation_activity VALUES (?,?)", (row["id"], prepared))
            db.execute("UPDATE applications SET prepared = ?, preparation_digest = ?, prepared_input_version = ?, prepared_ready = ? WHERE id = ?",
                       (prepared, digest, scope.version, ready, row["id"]))
