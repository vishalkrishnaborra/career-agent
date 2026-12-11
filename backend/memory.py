"""Local memory with encrypted content and a typed, non-authoritative agent view."""

import re
import time
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, Response
from pydantic import Field, StrictBool, model_validator

from backend.execution import WorkflowObjective
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard
from backend.specialist_tools import Agent

Kind = Literal["conversation", "decision", "correction", "work_mode", "response_style", "procedure", "claim", "answer"]
Lifetime = Literal["temporary", "persistent"]
_KINDS = {"conversation": "working", "decision": "episodic", "correction": "episodic",
          "claim": "semantic", "answer": "semantic", "work_mode": "semantic",
          "response_style": "semantic", "procedure": "procedural", "workflow": "episodic"}
_SAFE_OPTIONS = {"work_mode": {"remote", "hybrid", "on_site"}, "response_style": {"brief", "detailed"},
                 "procedure": {"review_first", "collect_evidence"}}
_AUDIENCE = {"work_mode": {"job_discovery", "job_evaluation", "career_intelligence"},
             "claim": {"resume_tailoring", "career_intelligence", "job_evaluation"},
             "answer": {"application"}}
_PRIVATE_TEXT = re.compile(r"(?i)\b(?:bearer\s+[\w.~-]{8,}|(?:password|api[_ -]?key|token)\s*[:=]|"
                           r"-----BEGIN\s+[^-]+PRIVATE KEY-----|[\w.+-]+@[\w.-]+\.[a-z]{2,})")
_LIMIT = 500


class Settings(TemplateModel):
    enabled: StrictBool = True
    capture: StrictBool = False
    temporary_days: int = Field(default=7, strict=True, ge=1, le=30)
    persistent_days: int = Field(default=180, strict=True, ge=1, le=3650)


class SettingsEdit(Settings):
    revision: int = Field(strict=True, ge=0)


class Scope(TemplateModel):
    agent: Agent | None = None
    task: WorkflowObjective | None = None
    career_id: UUID | None = None
    thread_id: UUID | None = None


class Note(Scope):
    kind: Kind
    lifetime: Lifetime = "persistent"
    text: str | None = Field(default=None, max_length=2000)
    option: str | None = Field(default=None, max_length=40)
    reference: UUID | None = None
    confirmed: StrictBool = False

    @model_validator(mode="after")
    def verify(self):
        allowed = _SAFE_OPTIONS.get(self.kind)
        if (allowed is not None) != (self.option is not None) or (allowed and self.option not in allowed):
            raise ValueError("Choose a supported memory option.")
        has_ref = self.kind in {"claim", "answer"}
        if has_ref != (self.reference is not None):
            raise ValueError("Select an existing record reference.")
        if self.kind in {"conversation", "correction", "decision"}:
            if not self.text or not self.text.strip() or _PRIVATE_TEXT.search(self.text):
                raise ValueError("Use a short local note without contact addresses or credentials.")
            if any(not char.isprintable() and char not in "\n\t" for char in self.text):
                raise ValueError("Enter readable text.")
            self.text = self.text.strip()
        elif self.text is not None:
            raise ValueError("Use only the structured choice or reference.")
        if self.kind == "conversation":
            if not self.thread_id or self.lifetime != "temporary":
                raise ValueError("Conversational context requires a thread and temporary retention.")
        elif self.thread_id:
            raise ValueError("Thread IDs apply to conversational context only.")
        if (allowed or has_ref) and not self.confirmed:
            raise ValueError("Confirm preferences, procedures and references explicitly.")
        if self.kind in _AUDIENCE and self.agent and self.agent not in _AUDIENCE[self.kind]:
            raise ValueError("This memory type is outside the selected agent's duties.")
        return self


class Edit(Note, VersionGuard):
    pass


class Entry(Scope):
    kind: Kind | Literal["workflow"]
    lifetime: Lifetime
    text: str | None = None
    option: str | None = None
    reference: UUID | None = None
    fingerprint: str | None = None
    provenance: Literal["user", "workflow", "knowledge_base", "answer_bank"]
    confidence: Literal["confirmed", "recorded", "unverified"]
    created: float
    delegates: list[Agent] = Field(default_factory=list)


class Reset(TemplateModel):
    confirm: Literal["RESET"]


def _digest(value):
    return sha256(value.encode()).hexdigest()


def _iso(at):
    return datetime.fromtimestamp(at, UTC).isoformat()


class Memory:
    def __init__(self, apps, policy, *, clock=time.time):
        self.apps, self.policy, self.clock = apps, policy, clock

    @staticmethod
    def _settings(db):
        row = db.execute("SELECT revision,data FROM memory_settings WHERE singleton=1").fetchone()
        return (row["revision"], Settings.model_validate_json(row["data"])) if row else (0, Settings())

    def settings(self):
        with self.apps._db() as db:
            revision, settings = self._settings(db)
        return {"revision": revision, **settings.model_dump()}

    def configure(self, command):
        with self.apps._db(write=True) as db:
            revision, _ = self._settings(db)
            if command.revision != revision:
                raise TemplateError(409, "Refresh memory settings before saving.")
            settings = Settings.model_validate(command.model_dump(exclude={"revision"}))
            db.execute("INSERT OR REPLACE INTO memory_settings VALUES (1,?,?)", (revision + 1, settings.model_dump_json()))
            self._prune(db, settings, self.clock())
        return self.settings()

    def _decode(self, db, row):
        return self.apps._open(db, "agent-memory", row["id"], row["revision"], row["data"], Entry)

    @staticmethod
    def _expires(entry, row, settings):
        days = settings.temporary_days if entry.lifetime == "temporary" else settings.persistent_days
        return row["updated"] + days * 86400

    def _rows(self, db, settings, now):
        for row in db.execute("SELECT * FROM agent_memory ORDER BY updated DESC,id"):
            entry = self._decode(db, row)
            if self._expires(entry, row, settings) > now:
                yield row, entry

    def _prune(self, db, settings, now):
        horizon = now - min(settings.temporary_days, settings.persistent_days) * 86400
        oldest = list(db.execute("SELECT * FROM agent_memory WHERE updated <= ?", (horizon,)))
        expired = [(row["id"],) for row in oldest if self._expires(self._decode(db, row), row, settings) <= now]
        db.executemany("DELETE FROM agent_memory WHERE id=?", expired)

    def prune(self):
        with self.apps._db(write=True) as db:
            self._prune(db, self._settings(db)[1], self.clock())

    def _sources(self, entries):
        kinds = {entry.kind for entry in entries}
        claims = {row.entry_id: _digest(row.model_dump_json()) for row in self.apps.knowledge.retrieve(confirmed=True)
                  if row.category != "links"} if "claim" in kinds else {}
        answers = {row["id"]: (str(row["version"]), row["scope"].get("career_id"))
                   for row in self.apps.answer_bank() if row["status"] == "confirmed"
                   and not any(row["scope"].get(key) for key in ("country", "employer", "role"))} if "answer" in kinds else {}
        careers = {row.id for row in self.apps.tailoring.configured_careers()} if any(entry.career_id for entry in entries) else set()
        return claims, answers, careers

    @staticmethod
    def _source(entry, sources):
        if entry.kind == "claim":
            return sources[0].get(str(entry.reference))
        if entry.kind == "answer":
            answer = sources[1].get(str(entry.reference))
            return answer[0] if answer and answer[1] == entry.career_id else None
        return None

    def save(self, note, identifier=None):
        if note.career_id and not self.apps._career(note.career_id):
            raise TemplateError(404, "Career profile not found.")
        at = self.clock()
        provenance = {"claim": "knowledge_base", "answer": "answer_bank"}.get(note.kind, "user")
        entry = Entry(**note.model_dump(exclude={"expected_version", "confirmed"}), created=at, provenance=provenance,
                      confidence="confirmed" if note.confirmed else "unverified")
        if entry.reference:
            entry.fingerprint = self._source(entry, self._sources([entry]))
            if not entry.fingerprint:
                raise TemplateError(409, "Choose a current confirmed reference within this scope.")
        with self.apps._db(write=True) as db:
            _, settings = self._settings(db)
            if not settings.enabled:
                raise TemplateError(409, "Memory is disabled.")
            self._prune(db, settings, at)
            if identifier is not None:
                row = self._find(db, identifier, note.expected_version)
                existing = self._decode(db, row)
                entry.created = existing.created
                revision = row["revision"] + 1
            else:
                identifier, revision = uuid4(), 1
                if db.execute("SELECT count(*) FROM agent_memory").fetchone()[0] >= _LIMIT:
                    raise TemplateError(409, "Delete a memory entry before adding another.")
            self._write(db, str(identifier), revision, entry, at)
        return {"id": identifier, "revision": revision}

    @staticmethod
    def _find(db, identifier, revision):
        row = db.execute("SELECT * FROM agent_memory WHERE id=?", (str(identifier),)).fetchone()
        if not row:
            raise TemplateError(404, "Memory entry not found.")
        if row["revision"] != revision:
            raise TemplateError(409, "Refresh this memory entry before changing it.")
        return row

    def _write(self, db, identifier, revision, entry, at):
        data = self.apps._seal(db, "agent-memory", identifier, revision, entry)
        db.execute("INSERT OR REPLACE INTO agent_memory VALUES (?,?,?,?)", (identifier, revision, at, data))

    def _snapshot(self):
        at = self.clock()
        with self.apps._db() as db:
            _, settings = self._settings(db)
            rows = list(self._rows(db, settings, at))
        sources = self._sources([entry for _, entry in rows])
        conflicts = {}
        for _, entry in rows:
            if entry.kind in _SAFE_OPTIONS:
                key = self._conflict_key(entry)
                conflicts.setdefault(key, set()).add(entry.option)
        return settings, rows, sources, {key for key, values in conflicts.items() if len(values) > 1}

    @staticmethod
    def _conflict_key(entry):
        return entry.kind, entry.career_id, entry.agent, entry.task

    def _status(self, entry, sources, conflicts):
        if entry.career_id and entry.career_id not in sources[2]:
            return "outdated"
        if self._conflict_key(entry) in conflicts:
            return "conflict"
        if entry.reference and self._source(entry, sources) != entry.fingerprint:
            return "outdated"
        return "current"

    def inspect(self, thread_id=None):
        self.prune()
        settings, rows, sources, conflicts = self._snapshot()
        return [{"id": row["id"], "revision": row["revision"], "category": _KINDS[entry.kind],
                 "status": self._status(entry, sources, conflicts),
                 "updated": _iso(row["updated"]), "expires": _iso(self._expires(entry, row, settings)),
                 **entry.model_dump(mode="json", exclude={"fingerprint", "created"}), "created": _iso(entry.created)}
                for row, entry in rows if not thread_id or entry.thread_id == thread_id]

    def choices(self):
        claims = self.apps.knowledge.retrieve(confirmed=True)
        answers = self.apps.answer_bank()
        return {
            "careers": [{"id": row.id, "label": row.name} for row in self.apps.tailoring.configured_careers()],
            "claims": [{"id": row.entry_id, "label": row.category + " · " + str(row.data.get("name") or row.data.get("title") or row.entry_id)}
                       for row in claims if row.category != "links"],
            "answers": [{"id": row["id"], "label": row["question"], "career_id": row["scope"].get("career_id")}
                        for row in answers if row["status"] == "confirmed"
                        and not any(row["scope"].get(key) for key in ("country", "employer", "role"))],
        }

    def retrieve(self, scope, limit=12):
        policy, stopped = self.policy()
        if stopped or not policy.allow_workspace_reads or not self.settings()["enabled"]:
            return []
        if scope.career_id and not self.apps._career(scope.career_id):
            return []
        settings, rows, sources, conflicts = self._snapshot()
        if not settings.enabled:
            return []
        eligible = []
        for row, entry in rows:
            if ((entry.career_id and entry.career_id != scope.career_id)
                    or (entry.thread_id and (entry.thread_id != scope.thread_id or entry.career_id != scope.career_id))
                    or (entry.agent and entry.agent != scope.agent)
                    or (entry.task and entry.task != scope.task)
                    or (entry.delegates and scope.agent not in entry.delegates)
                    or (entry.kind in _AUDIENCE and scope.agent not in _AUDIENCE[entry.kind])):
                continue
            status = self._status(entry, sources, conflicts)
            if status == "outdated":
                continue
            specificity = 4 * bool(entry.career_id) + 2 * bool(entry.task) + bool(entry.agent)
            eligible.append((specificity, row, entry, status))
        # Relevance is deterministic. A more specific choice shadows a broader one.
        ordered, options = [], {}
        for score, row, entry, status in sorted(eligible, key=lambda item: (-item[0], -item[1]["updated"], item[1]["id"])):
            if entry.option:
                if entry.kind not in options:
                    options[entry.kind] = (score, {entry.option})
                elif options[entry.kind][0] == score:
                    options[entry.kind][1].add(entry.option)
            if status == "current":
                ordered.append((score, row, entry))
        recalled, seen = [], set()
        for score, row, entry in ordered:
            if entry.option:
                if entry.kind in seen or options[entry.kind][0] != score or len(options[entry.kind][1]) != 1:
                    continue
                seen.add(entry.kind)
            recalled.append({"id": row["id"], "kind": entry.kind, "category": _KINDS[entry.kind], "task": entry.task,
                             "option": entry.option, "reference": entry.reference, "confidence": entry.confidence,
                             "provenance": entry.provenance})
            if len(recalled) == limit:
                break
        return recalled

    def summary(self, scope):
        return dict(Counter(row["category"] for row in self.retrieve(scope)))

    def capture(self, state):
        policy, stopped = self.policy()
        if (stopped or not policy.allow_workspace_reads or state.model_provider or state.status != "completed"
                or not state.plan or not state.plan.delegates):
            return
        if state.application or state.application_batch or state.resume:
            return  # These workflows have separate private, versioned records.
        career = state.goal.career_id if state.goal else state.memory_career_id
        if state.preparation:
            careers = {target.career_id for target in state.preparation_targets}
            if len(careers) != 1 or None in careers:
                return
            career = careers.pop()
        if career and not self.apps._career(career):
            return
        identifier, at = str(uuid5(NAMESPACE_URL, f"friday:memory:{state.id}")), self.clock()
        with self.apps._db(write=True) as db:
            _, settings = self._settings(db)
            if not settings.enabled or not settings.capture:
                return
            self._prune(db, settings, at)
            if db.execute("SELECT 1 FROM agent_memory WHERE id=?", (identifier,)).fetchone():
                return
            if db.execute("SELECT count(*) FROM agent_memory").fetchone()[0] < _LIMIT:
                self._write(db, identifier, 1, Entry(kind="workflow", task=state.objective, career_id=career,
                            lifetime="persistent", provenance="workflow", confidence="recorded", created=at,
                            delegates=state.plan.delegates), at)

    def delete(self, identifier, revision):
        with self.apps._db(write=True) as db:
            self._find(db, identifier, revision)
            db.execute("DELETE FROM agent_memory WHERE id=?", (str(identifier),))

    def reset(self):
        with self.apps._db(write=True) as db:
            db.execute("DELETE FROM agent_memory")


def memory_router(service, authorize):
    router = APIRouter(prefix="/api/memory", dependencies=[Depends(authorize)])

    @router.get("")
    def inspect(thread_id: UUID | None = None):
        return {"settings": service.settings(), "entries": service.inspect(thread_id)}

    @router.get("/export")
    def export(response: Response):
        response.headers["Content-Disposition"] = 'attachment; filename="friday-memory.json"'
        return inspect()

    @router.get("/choices")
    def choices():
        return service.choices()

    @router.put("/settings")
    def settings(command: SettingsEdit):
        return service.configure(command)

    @router.post("/retrieve")
    def retrieve(scope: Scope):
        return service.retrieve(scope)

    @router.post("", status_code=201)
    def add(note: Note):
        return service.save(note)

    @router.put("/{identifier}")
    def edit(identifier: UUID, note: Edit):
        return service.save(note, identifier)

    @router.delete("/{identifier}", status_code=204)
    def delete(identifier: UUID, expected_version: int):
        service.delete(identifier, expected_version)

    @router.post("/reset", status_code=204)
    def reset(command: Reset):
        service.reset()

    return router
