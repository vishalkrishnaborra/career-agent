from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, ValidationError, model_validator

from backend.config import CONFIG_DIR
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard

MetricDimension = Literal["time", "speed", "scale", "volume", "accuracy", "efficiency", "reliability"]
PolicySection = Literal["summary", "skill", "experience", "project", "education", "coursework", "certification", "achievement"]
PolicyScope = Literal["global"] | UUID

METRIC_QUESTIONS = {
    "time": "How much time did the work save, and what was the baseline?",
    "speed": "Which speed or response time did you measure before and after?",
    "scale": "How many users, systems, teams, or locations did the work reach?",
    "volume": "How many items or requests did you handle, and over what period?",
    "accuracy": "Which accuracy or error-rate measure did you verify?",
    "efficiency": "Which resources did you save, and how did you measure the change?",
    "reliability": "Which uptime, failure, or recovery measure did you verify?",
}


class PolicyConfig(TemplateModel):
    max_pages: int = Field(strict=True, ge=1, le=10)
    text_only: StrictBool
    writing_style: Literal["concise", "balanced"]
    summary: Literal["omit", "relevant", "keep"]
    allow_section_reorder: StrictBool
    section_priority: list[PolicySection] = Field(max_length=8)
    prefer_xyz: StrictBool
    metric_dimensions: list[MetricDimension] = Field(max_length=7)
    max_skills: int = Field(strict=True, ge=1, le=20)
    entry_words: int = Field(strict=True, ge=5, le=100)
    instructions: str = Field(default="", max_length=1800)

    def terms(self, operation: str) -> list[str]:
        return [line.partition(":")[2].strip() for line in self.instructions.splitlines()
                if line.partition(":")[0].strip().casefold() == operation]

    @model_validator(mode="after")
    def validate_rules(self):
        lines = [line.strip() for line in self.instructions.splitlines() if line.strip()]
        if any(not re.fullmatch(r"(?:prefer|avoid|note):\s*[^:\r\n]{1,160}", line, re.I) for line in lines):
            raise ValueError("Use one prefer:, avoid:, or note: instruction per line.")
        if {item.casefold() for item in self.terms("prefer")} & {item.casefold() for item in self.terms("avoid")}:
            raise ValueError("The same term cannot be preferred and avoided.")
        if len(set(self.section_priority)) != len(self.section_priority) or len(set(self.metric_dimensions)) != len(self.metric_dimensions):
            raise ValueError("List each section and metric dimension once.")
        if self.summary == "omit" and "summary" in self.section_priority:
            raise ValueError("A summary cannot be omitted and prioritized.")
        return self


class PolicyPin(TemplateModel):
    scope: PolicyScope
    version: int = Field(ge=1)
    inherit_revision: int | None = None


class PolicyState(TemplateModel):
    config: PolicyConfig | None


class PolicySave(PolicyState):
    expected_version: int = Field(strict=True, ge=0)
    confirm: Literal[True]


class PolicyRestore(VersionGuard):
    version: int = Field(strict=True, ge=1)
    confirm: Literal[True]


class PolicyFeedback(TemplateModel):
    action: Literal["omit_summary", "keep_summary", "prefer_term", "avoid_term", "ask_metrics", "skip_metrics"]
    term: str = Field(default="", max_length=100)


def starter_policy():
    return PolicyConfig.model_validate_json((CONFIG_DIR / "resume-tailoring-policy.json").read_text(encoding="utf-8"))


class TailoringPolicies:
    def __init__(self, store):
        self.store = store

    def _latest(self, db, scope):
        return db.execute("SELECT * FROM tailoring_policies WHERE scope = ? ORDER BY version DESC LIMIT 1",
                          (str(scope),)).fetchone()

    def _state(self, db, row):
        return self.store._open(db, "policy", row["scope"], row["version"], row["data"], PolicyState)

    def effective(self, career_id, *, db=None):
        if db is None:
            with self.store._db() as connection:
                return self.effective(career_id, db=connection)
        local = self._latest(db, career_id)
        if local:
            state = self._state(db, local)
            if state.config is not None:
                return PolicyPin(scope=local["scope"], version=local["version"]), state.config
        global_row = self._latest(db, "global")
        if global_row:
            state = self._state(db, global_row)
            if state.config is not None or not local:
                return PolicyPin(scope="global", version=global_row["version"],
                                 inherit_revision=local["version"] if local else None), state.config
        return (PolicyPin(scope=local["scope"], version=local["version"]), None) if local else (None, None)

    def pinned(self, pin, *, db=None):
        if pin is None:
            return None
        if db is None:
            with self.store._db() as connection:
                return self.pinned(pin, db=connection)
        row = self._revision(db, pin.scope, pin.version)
        return self._state(db, row).config

    @staticmethod
    def _revision(db, scope, version):
        row = db.execute("SELECT * FROM tailoring_policies WHERE scope = ? AND version = ?", (str(scope), version)).fetchone()
        if not row:
            raise TemplateError(404, "Tailoring policy revision not found.")
        return row

    def _view(self, db, scope):
        if scope != "global":
            self.store._career(db, scope)
        rows = list(db.execute("SELECT * FROM tailoring_policies WHERE scope = ? ORDER BY version DESC", (str(scope),)))
        pin, effective = self.effective(scope, db=db)
        return {"scope": scope, "version": rows[0]["version"] if rows else 0,
                "config": self._state(db, rows[0]).config if rows else None, "effective": effective, "effective_pin": pin,
                "starter": starter_policy(),
                "history": [{"version": row["version"], "created": row["created"], "config": self._state(db, row).config} for row in rows]}

    def view(self, scope):
        with self.store._db() as db:
            return self._view(db, scope)

    def _save(self, db, scope, expected, config):
        if scope != "global":
            self.store._career(db, scope)
        latest = self._latest(db, scope)
        if expected != (latest["version"] if latest else 0):
            raise TemplateError(409, "The tailoring policy changed. Review the current revision.")
        if latest and self._state(db, latest).config == config:
            return self._view(db, scope)
        version = expected + 1
        ciphertext = self.store._seal(db, "policy", scope, version, PolicyState(config=config))
        db.execute("INSERT INTO tailoring_policies VALUES (?, ?, ?, ?)",
                   (str(scope), version, datetime.now(UTC).isoformat(), ciphertext))
        return self._view(db, scope)

    def save(self, scope, change):
        with self.store._db(write=True) as db:
            return self._save(db, scope, change.expected_version, change.config)

    def restore(self, scope, change):
        with self.store._db(write=True) as db:
            config = self._state(db, self._revision(db, scope, change.version)).config
            return self._save(db, scope, change.expected_version, config)

    def propose(self, scope, feedback):
        view = self.view(scope)
        config = (view["effective"] or view["starter"]).model_dump()
        if feedback.action in ("omit_summary", "keep_summary"):
            config["summary"] = "omit" if feedback.action == "omit_summary" else "keep"
            if feedback.action == "omit_summary":
                config["section_priority"] = [key for key in config["section_priority"] if key != "summary"]
        elif feedback.action in ("ask_metrics", "skip_metrics"):
            config["metric_dimensions"] = list(METRIC_QUESTIONS) if feedback.action == "ask_metrics" else []
        else:
            term = feedback.term.strip()
            if not term or ":" in term or "\n" in term or "\r" in term:
                raise TemplateError(422, "Enter a single term for the feedback.")
            instruction = ("prefer" if feedback.action == "prefer_term" else "avoid") + ": " + term
            lines = [line for line in config["instructions"].splitlines()
                     if line.partition(":")[0].strip().casefold() not in {"prefer", "avoid"}
                     or line.partition(":")[2].strip().casefold() != term.casefold()]
            config["instructions"] = "\n".join([*lines, instruction])
        try:
            proposal = PolicyConfig.model_validate(config)
        except ValidationError:
            raise TemplateError(422, "The feedback conflicts with the policy or its instruction limits.") from None
        return {"version": view["version"], "config": proposal}
