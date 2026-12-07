from __future__ import annotations

from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import Field

from backend.config import CONFIG_DIR
from backend.resume_compiler import compile_latex, pdf_text, validate_pdf
from backend.resume_tailoring import (
    Evidence, RenderDecision, RenderReview, TailoringStore, _changes, _clean, _evidence_key, _job_digest, _phrase,
    _qualified_facts, _words,
)
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard
from backend.template_latex import escape_text

_TEMPLATE = (CONFIG_DIR / "templates" / "cover-letter.tex").read_text(encoding="utf-8")
_REVISION = sha256(_TEMPLATE.encode()).hexdigest()
_GREETING = "Dear Hiring Team,"
_CLOSING = "Thank you for considering my application."


class LetterEdit(VersionGuard):
    text: str = Field(min_length=1, max_length=6000)


class LetterContent(TemplateModel):
    text: str
    opening: str
    statements: dict[str, list[Evidence]]
    job_digest: str | None


def _paragraphs(text):
    return [_clean(line) for line in text.splitlines() if line.strip()]


def _generate(content, current_facts):
    opening = (f"I am applying for the {content.job_title} role at {content.company}."
               if content.company and content.job_title != "Untitled listing" else "")
    statements = {}
    current = {_evidence_key(ref): ref for _, wording in current_facts for ref in wording.evidence}
    chosen = [ref for change in _changes(content) if change["slot"] in content.visible_slots
              for ref in change["evidence"] if _evidence_key(ref) in current]
    relevant = [ref for ref in current.values() if any(_phrase(term, ref.quote.casefold()) for term in content.keywords)]
    for reference in [*chosen, *relevant]:
        quote = reference.quote.rstrip(".")
        prefix = {"skill": "My skills include", "education": "My education includes",
                  "certification": "My certifications include"}.get(reference.category)
        statement = f"{prefix} {quote}." if prefix else f"One example from my background: {quote}."
        statements.setdefault(statement, [reference])
        if len(statements) == 6:
            break
    text = "\n\n".join(filter(None, [_GREETING, opening, *list(statements)[:3], _CLOSING]))
    return LetterContent(text=text, opening=opening, statements=statements, job_digest=content.job_digest)


def _validation(letter):
    paragraphs = _paragraphs(letter.text)
    facts = list(dict.fromkeys(line for line in paragraphs if line in letter.statements))
    unsupported = [index for index, line in enumerate(paragraphs, 1)
                   if line not in letter.statements and line not in (_GREETING, _CLOSING, letter.opening)]
    return paragraphs, facts, unsupported


class CoverLetters:
    def __init__(self, tailoring: TailoringStore):
        self.tailoring = tailoring

    def _read(self, db, draft_id, expected=None):
        draft = self.tailoring._draft(db, draft_id)
        row = db.execute("""SELECT v.* FROM cover_letters l
                            JOIN cover_letter_versions v USING (draft_id, version) WHERE l.draft_id = ?""",
                         (draft["id"],)).fetchone()
        if row is None:
            raise TemplateError(404, "Prepare this job before opening its cover letter.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "The cover letter changed. Review its current version.")
        content = self.tailoring._open(db, "cover-letter", draft["id"], row["version"], row["content"], LetterContent)
        return draft, row, content

    def _append(self, db, draft, version, content):
        data = self.tailoring._seal(db, "cover-letter", draft["id"], version, content)
        db.execute("UPDATE cover_letters SET version = ? WHERE draft_id = ?", (version, draft["id"]))
        db.execute("INSERT INTO cover_letter_versions (draft_id, version, content) VALUES (?, ?, ?)",
                   (draft["id"], version, data))

    def _generated(self, db, draft):
        profile = self.tailoring.knowledge.profile_store.get_profile(include_evidence=True)
        return _generate(self.tailoring._content(db, draft), _qualified_facts(self.tailoring.knowledge, profile))

    def ensure(self, draft_id, permit):
        with self.tailoring._db(write=True) as db:
            permit()
            draft = self.tailoring._draft(db, draft_id)
            inserted = db.execute("INSERT OR IGNORE INTO cover_letters VALUES (?, 1)", (draft["id"],))
            if inserted.rowcount:
                self._append(db, draft, 1, self._generated(db, draft))
            return self._read(db, draft_id)[1]["version"]

    def edit(self, draft_id, change: LetterEdit | VersionGuard, *, regenerate=False):
        with self.tailoring._db(write=True) as db:
            draft, row, letter = self._read(db, draft_id, change.expected_version)
            if regenerate:
                updated = self._generated(db, draft)
            else:
                if any((ord(char) < 32 and char not in "\n\r\t") or 0x7f <= ord(char) < 0xa0 for char in change.text):
                    raise TemplateError(422, "Remove unsupported control characters from the cover letter.")
                if not _paragraphs(change.text):
                    raise TemplateError(422, "Enter cover letter text.")
                updated = letter.model_copy(update={"text": change.text})
            self._append(db, draft, row["version"] + 1, updated)
        return self.detail(draft_id)

    @staticmethod
    def _binding(draft, row, render_id=None):
        identifier = render_id or row["render_id"]
        revision = _REVISION if render_id else row["template_revision"]
        return f"friday:cover-pdf:{draft['id']}:{draft['job_id']}:{row['version']}:{identifier}:{revision}".encode()

    def _pdf(self, db, draft, row):
        return self.tailoring.vault.decrypt(row["pdf"], encrypted_data_exists=lambda: self.tailoring._has_data(db),
                                            associated_data=self._binding(draft, row))

    def _approval_digest(self, draft, row, letter, pdf):
        return sha256(self._binding(draft, row) + sha256(letter.model_dump_json().encode()).digest() + sha256(pdf).digest()).hexdigest()

    def _reasons(self, draft, letter, evidence):
        paragraphs, facts, unsupported = _validation(letter)
        reasons = []
        if not letter.opening or letter.opening not in paragraphs:
            reasons.append("target_information")
        if not facts:
            reasons.append("confirmed_evidence")
        if unsupported:
            reasons.append("unsupported_wording")
        job = self.tailoring._job(draft)
        if job is None or letter.job_digest != _job_digest(job.details):
            reasons.append("listing_changed")
        try:
            self.tailoring._check_evidence((ref for line in facts for ref in letter.statements[line]), evidence)
        except TemplateError:
            reasons.append("stale_evidence")
        return reasons

    def detail(self, draft_id):
        evidence = self.tailoring._current_evidence()
        with self.tailoring._db() as db:
            draft, row, letter = self._read(db, draft_id)
            _, _, unsupported = _validation(letter)
            reasons = self._reasons(draft, letter, evidence)
            approved = bool(row["template_revision"] == _REVISION and row["approval"] and not reasons and row["approval"] ==
                            self._approval_digest(draft, row, letter, self._pdf(db, draft, row)))
            return {"draft_id": draft_id, "version": row["version"], "text": letter.text, "evidence": letter.statements,
                    "unsupported_paragraphs": unsupported, "issues": reasons, "render_id": row["render_id"],
                    "status": "approved" if approved else "rejected" if row["rejected"] else "pending"}

    def render(self, draft_id, guard: VersionGuard, *, permit=None, reuse=False):
        with self.tailoring._db() as db:
            draft, row, letter = self._read(db, draft_id, guard.expected_version)
        if reuse and row["render_id"] and row["template_revision"] == _REVISION:
            return self.detail(draft_id)
        paragraphs = _paragraphs(letter.text)
        latex = _TEMPLATE.replace("<<FRIDAY:body>>", "\n\n".join(map(escape_text, paragraphs)))
        if permit:
            permit()
        pdf = compile_latex(latex.encode())
        if validate_pdf(pdf) != 1:
            raise TemplateError(422, "The cover letter must fit on one page.")
        extracted = _words(pdf_text(pdf))
        if not extracted or any(_words(line) not in extracted for line in paragraphs):
            raise TemplateError(422, "The cover letter PDF must contain extractable text for every paragraph.")
        render_id = str(uuid4())
        with self.tailoring._db(write=True) as db:
            if permit:
                permit()
            draft, row, _ = self._read(db, draft_id, guard.expected_version)
            data = self.tailoring.vault.encrypt(pdf, encrypted_data_exists=lambda: self.tailoring._has_data(db),
                                               associated_data=self._binding(draft, row, render_id))
            db.execute("""UPDATE cover_letter_versions SET render_id = ?, template_revision = ?, pdf = ?, approval = NULL
                          WHERE draft_id = ? AND version = ?""", (render_id, _REVISION, data, draft["id"], row["version"]))
        return self.detail(draft_id)

    def _exact(self, db, scope):
        draft, row, letter = self._read(db, scope.draft_id, scope.version)
        if row["render_id"] != str(scope.render_id):
            raise TemplateError(409, "The cover letter PDF changed. Preview it again.")
        return draft, row, letter

    def review(self, request: RenderReview):
        if len({scope.draft_id for scope in request.drafts}) != len(request.drafts):
            raise TemplateError(422, "Select each cover letter once per batch.")
        evidence = self.tailoring._current_evidence()
        with self.tailoring._db(write=True) as db:
            for scope in request.drafts:
                draft, row, letter = self._exact(db, scope)
                approval = None
                if request.decision == "approve":
                    if row["template_revision"] != _REVISION or self._reasons(draft, letter, evidence):
                        raise TemplateError(409, "Resolve the cover letter validation issues before approval.")
                    approval = self._approval_digest(draft, row, letter, self._pdf(db, draft, row))
                db.execute("""UPDATE cover_letter_versions SET approval = ?, rejected = ?
                              WHERE draft_id = ? AND version = ?""",
                           (approval, request.decision == "reject", draft["id"], row["version"]))
        return {"decision": request.decision, "drafts": request.drafts}

    def file(self, scope: RenderDecision, *, approved_job: UUID | None = None):
        evidence = self.tailoring._current_evidence() if approved_job else set()
        with self.tailoring._db() as db:
            draft, row, letter = self._exact(db, scope)
            pdf = self._pdf(db, draft, row)
            if approved_job and (draft["job_id"] != str(approved_job) or
                                 row["template_revision"] != _REVISION or
                                 row["approval"] != self._approval_digest(draft, row, letter, pdf) or
                                 self._reasons(draft, letter, evidence)):
                raise TemplateError(409, "No current approved cover letter matches this target job and version.")
            return pdf
