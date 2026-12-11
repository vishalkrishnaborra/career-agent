"""Typed feedback, evidence-bound recommendations, and approved local behavior."""

import json
import logging
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field, StrictBool, model_validator

from backend.resume_templates import TemplateError, TemplateModel
from backend.tailoring_policy import PolicyConfig

Setting = Literal["work_mode", "resume_summary", "answer_review", "message_style", "workflow_pause",
                  "discovery_strategy", "preparation_strategy"]
Task = Literal["ranking", "resume_tailoring", "application", "communication", "specialist_review", "discovery", "preparation"]
OPTIONS = {"work_mode": ("remote", "hybrid", "on_site"), "resume_summary": ("omit", "keep"),
           "answer_review": ("screening_first", "standard_first"), "message_style": ("concise", "balanced"),
           "workflow_pause": ("pause", "continue"), "discovery_strategy": ("balanced", "outcome_assisted"),
           "preparation_strategy": ("fit_first", "deadline_first")}
TASKS = dict(zip(OPTIONS, ("ranking", "resume_tailoring", "application", "communication", "specialist_review",
                          "discovery", "preparation"), strict=True))
Source = Literal["explicit", "shortlist", "dismissal", "resume_edit", "resume_approval", "resume_rejection",
                 "answer_correction", "message_edit", "workflow_choice"]
logger = logging.getLogger(__name__)


def digest(value):
    return sha256(value.encode()).hexdigest()


class Scope(TemplateModel):
    career_id: UUID | None = None
    task: Task | None = None
    setting: Setting

    @model_validator(mode="after")
    def verify(self):
        if self.task and self.task != TASKS[self.setting]:
            raise ValueError("Choose the task that uses this preference.")
        return self

    def key(self):
        task = "resume_tailoring" if self.setting == "resume_summary" else self.task or "all"
        return f"{self.career_id or 'global'}:{task}"


class Feedback(Scope):
    value: str = Field(max_length=30)

    @model_validator(mode="after")
    def choice(self):
        if self.value not in OPTIONS[self.setting]:
            raise ValueError("Choose a supported preference.")
        return self


class Evidence(TemplateModel):
    value: str
    source: Source
    positive: bool


class Enabled(TemplateModel):
    revision: int = Field(strict=True, ge=0)
    enabled: StrictBool


class Version(TemplateModel):
    value: str | None = None
    policy_version: int | None = None
    previous_policy: PolicyConfig | None = None
    evidence: list[dict] = Field(default_factory=list)
    rollback: bool = False


class Approval(Feedback):
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmed: Literal[True]
    acknowledge_conflict: StrictBool = False


class Rollback(Scope):
    expected_version: int = Field(strict=True, ge=1)
    confirmed: Literal[True]


class Learning:
    def __init__(self, store, policy):
        self.store, self.policy = store, policy

    @staticmethod
    def _settings(db):
        row = db.execute("SELECT revision,enabled FROM learning_settings WHERE singleton=1").fetchone()
        return {"revision": row["revision"], "enabled": bool(row["enabled"])} if row else {"revision": 0, "enabled": False}

    def settings(self):
        with self.store._db() as db:
            return self._settings(db)

    def enable(self, command):
        with self.store._db(write=True) as db:
            current = self._settings(db)
            if current["revision"] != command.revision:
                raise TemplateError(409, "Refresh learning settings before saving.")
            db.execute("INSERT OR REPLACE INTO learning_settings VALUES (1,?,?)", (command.revision + 1, command.enabled))
        return self.settings()

    def guard(self, db):
        policy, stopped = self.policy()
        if stopped or not policy.allow_workspace_reads or not self._settings(db)["enabled"]:
            raise TemplateError(409, "Enable learning and supervisor workspace reads first.")

    def capture(self, scope, value, source, identity, *, positive=True, explicit=False):
        try:
            if value not in OPTIONS[scope.setting]:
                return
            key = scope.key()
            identifier = digest(f"{key}:{scope.setting}:{identity}")
            with self.store._db(write=True) as db:
                self.guard(db)
                if scope.career_id:
                    self.store._career(db, scope.career_id)
                row = db.execute("SELECT data FROM learning_signals WHERE id=?", (identifier,)).fetchone()
                evidence = Evidence(value=value, source=source, positive=positive)
                if row and self.store._open(db, "feedback", identifier, 1, row["data"], Evidence) == evidence:
                    return
                data = self.store._seal(db, "feedback", identifier, 1, evidence)
                now = datetime.now(UTC)
                db.execute("INSERT OR REPLACE INTO learning_signals VALUES (?,?,?,?,?)",
                           (identifier, key, scope.setting, now.isoformat(), data))
                db.execute("DELETE FROM learning_signals WHERE updated<?", ((now - timedelta(days=180)).isoformat(),))
                db.execute("""DELETE FROM learning_signals WHERE scope=? AND setting=? AND id IN (
                    SELECT id FROM learning_signals WHERE scope=? AND setting=? ORDER BY updated DESC,id LIMIT -1 OFFSET 100)""",
                           (key, scope.setting, key, scope.setting))
        except TemplateError:
            if explicit:
                raise
        except Exception:
            if explicit:
                raise
            logger.warning("A feedback signal could not be recorded.")

    def withdraw_job(self, scope, identity):
        identifier = digest(f"{scope.key()}:{scope.setting}:{identity}")
        try:
            with self.store._db(write=True) as db:
                db.execute("DELETE FROM learning_signals WHERE id=?", (identifier,))
        except Exception:
            logger.warning("A withdrawn listing signal could not be removed.")

    @staticmethod
    def _latest(db, scope):
        return db.execute("""SELECT * FROM learned_revisions WHERE scope=? AND setting=?
                             ORDER BY version DESC LIMIT 1""", (scope.key(), scope.setting)).fetchone()

    def _version(self, db, row):
        return self.store._open(db, "learned", f"{row['scope']}:{row['setting']}", row["version"], row["data"], Version)

    def _record(self, db, scope, version, content):
        data = self.store._seal(db, "learned", f"{scope.key()}:{scope.setting}", version, content)
        db.execute("INSERT INTO learned_revisions VALUES (?,?,?,?,?)",
                   (scope.key(), scope.setting, version, datetime.now(UTC).isoformat(), data))

    def effective(self, setting, career_id=None, task=None):
        with self.store._db() as db:
            for career in (career_id, None) if career_id else (None,):
                for context in (task, None) if task else (None,):
                    row = self._latest(db, Scope(setting=setting, career_id=career, task=context))
                    if row and (value := self._version(db, row).value) is not None:
                        if setting == "resume_summary":
                            _, policy = self.store.policies.effective(career_id or "global", db=db)
                            if not policy or policy.summary != value:
                                return None
                        return value
        return None

    def _preview(self, db, scope):
        if scope.career_id:
            self.store._career(db, scope.career_id)
        evidence = []
        cutoff = (datetime.now(UTC) - timedelta(days=180)).isoformat()
        for row in db.execute("""SELECT id,updated,data FROM learning_signals WHERE scope=? AND setting=? AND updated>=?
                                 ORDER BY updated DESC,id""", (scope.key(), scope.setting, cutoff)):
            item = self.store._open(db, "feedback", row["id"], 1, row["data"], Evidence)
            evidence.append({"id": row["id"], "updated": row["updated"], **item.model_dump()})
        latest = self._latest(db, scope)
        version = latest["version"] if latest else 0
        native = None
        if scope.setting == "resume_summary":
            native = self.store.policies._view(db, scope.career_id or "global")
        binding = {"scope": scope.model_dump(mode="json", include={"career_id", "task", "setting"}), "version": version,
                   "evidence": evidence, "native": native["version"] if native else None,
                   "effective_policy": native["effective"].model_dump() if native and native["effective"] else None}
        choices = []
        for value in OPTIONS[scope.setting]:
            supporting = [item for item in evidence if item["value"] == value and item["positive"]]
            opposition = [item for item in evidence if (item["positive"] and item["value"] != value)
                          or (not item["positive"] and item["value"] == value)]
            if supporting:
                explicit = any(item["source"] == "explicit" for item in supporting)
                confidence = "conflicting" if opposition else "explicit" if explicit else "repeated" if len(supporting) >= 2 else "tentative"
                choices.append({"value": value, "confidence": confidence, "support": len(supporting), "opposition": len(opposition),
                                "reviewable": explicit or len(supporting) >= 2,
                                "token": digest(json.dumps({**binding, "value": value}, sort_keys=True))})
        history = []
        for row in db.execute("""SELECT * FROM learned_revisions WHERE scope=? AND setting=? ORDER BY version DESC LIMIT 25""",
                              (scope.key(), scope.setting)):
            item = self._version(db, row)
            history.append({"version": row["version"], "created": row["created"], "value": item.value,
                            "rollback": item.rollback, "evidence": item.evidence})
        return {"version": version, "choices": choices, "evidence": evidence, "history": history,
                "needs_tailoring_policy": bool(native and not native["effective"])}, native

    def preview(self, scope):
        with self.store._db() as db:
            return self._preview(db, scope)[0]

    def approve(self, command):
        with self.store._db(write=True) as db:
            self.guard(db)
            result, native = self._preview(db, command)
            accepted = next((row for row in result["choices"] if row["value"] == command.value and row["token"] == command.token), None)
            if not accepted or not accepted["reviewable"] or (accepted["opposition"] and not command.acknowledge_conflict):
                raise TemplateError(409, "Review current evidence and acknowledge any conflict before applying.")
            latest = self._latest(db, command)
            if latest and self._version(db, latest).value == command.value:
                raise TemplateError(409, "This preference is already applied at this scope.")
            version = Version(value=command.value, evidence=result["evidence"])
            if native:
                if not native["effective"]:
                    raise TemplateError(409, "Set an initial tailoring policy before applying learned summary preferences.")
                config = native["effective"].model_dump()
                config["summary"] = command.value
                if command.value == "omit":
                    config["section_priority"] = [key for key in config["section_priority"] if key != "summary"]
                version.previous_policy = native["config"]
                changed = self.store.policies._save(db, command.career_id or "global", native["version"], PolicyConfig.model_validate(config))
                version.policy_version = changed["version"]
            self._record(db, command, result["version"] + 1, version)
        return self.preview(command)

    def resume_signal(self, identifier, version, source):
        if not self.settings()["enabled"]:
            return
        from backend.resume_tailoring import _section
        try:
            with self.store._db() as db:
                row = self.store._draft(db, identifier, version)
                career = self.store._career(db, row["career_id"])
                current = self.store._content(db, row)
                keys = [key for key in current.values if career.slots.get(key, _section(key)) == "summary"]
                if not keys:
                    return
                shown = any(current.values[key].strip() and key in current.visible_slots for key in keys)
                if source == "resume_edit":
                    previous = self.store._content(db, row, version - 1)
                    if shown == any(previous.values.get(key, "").strip() and key in previous.visible_slots for key in keys):
                        return
            self.capture(Scope(career_id=career.id, setting="resume_summary", task="resume_tailoring"),
                         "keep" if shown else "omit", source, f"resume:{identifier}", positive=source != "resume_rejection")
        except Exception:
            logger.warning("A resume feedback signal could not be recorded.")

    def rollback(self, command):
        with self.store._db(write=True) as db:
            latest = self._latest(db, command)
            if not latest or latest["version"] != command.expected_version:
                raise TemplateError(409, "Refresh the current learning revision before rolling back.")
            current = self._version(db, latest)
            prior = db.execute("SELECT * FROM learned_revisions WHERE scope=? AND setting=? AND version=?",
                               (command.key(), command.setting, command.expected_version - 1)).fetchone()
            previous = self._version(db, prior) if prior else Version()
            restored = Version(value=previous.value, rollback=True)
            if current.policy_version is not None:
                updated = self.store.policies._save(db, command.career_id or "global", current.policy_version, current.previous_policy)
                restored.policy_version = updated["version"]
                restored.previous_policy = self.store.policies._state(
                    db, self.store.policies._revision(db, command.career_id or "global", current.policy_version)).config
            self._record(db, command, command.expected_version + 1, restored)
        return self.preview(command)


def learning_router(service, authorize):
    router = APIRouter(prefix="/api/learning", dependencies=[Depends(authorize)])

    @router.get("")
    def state():
        return {"settings": service.settings(),
                "careers": [{"id": row.id, "name": row.name} for row in service.store.configured_careers()]}

    @router.put("/settings")
    def settings(command: Enabled):
        return service.enable(command)

    @router.post("/feedback")
    def feedback(command: Feedback):
        service.capture(command, command.value, "explicit", f"explicit:{command.value}", explicit=True)
        return service.preview(command)

    @router.post("/preview")
    def preview(scope: Scope):
        return service.preview(scope)

    @router.post("/approve")
    def approve(command: Approval):
        return service.approve(command)

    @router.post("/rollback")
    def rollback(command: Rollback):
        return service.rollback(command)

    return router
