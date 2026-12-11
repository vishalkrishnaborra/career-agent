"""Bounded local scheduler with durable task claims and UTC deadlines."""

import asyncio
import logging
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends
from pydantic import Field, StrictBool, field_validator, model_validator

from backend.resume_templates import TemplateError, TemplateModel

Task = Literal["discovery", "gmail", "alerts", "preparation"]
TASKS = ("discovery", "gmail", "alerts", "preparation")
POLL = 5
LEASE = 180
TIMEOUT = 120
LOGGER = logging.getLogger(__name__)


class Schedule(TemplateModel):
    enabled: StrictBool = False
    minutes: int = Field(default=60, strict=True, ge=5, le=10_080)
    priority: int = Field(default=3, strict=True, ge=1, le=5)
    daily_limit: int = Field(default=12, strict=True, ge=1, le=48)


class Settings(TemplateModel):
    paused: StrictBool = True
    timezone: str = Field(default="UTC", max_length=80)
    quiet_start: int | None = Field(default=None, strict=True, ge=0, le=1439)
    quiet_end: int | None = Field(default=None, strict=True, ge=0, le=1439)
    concurrency: int = Field(default=2, strict=True, ge=1, le=2)
    adaptive_discovery: StrictBool = True
    minimum_fit: int = Field(default=75, strict=True, ge=0, le=100)
    tasks: dict[Task, Schedule] = Field(default_factory=lambda: {key: Schedule() for key in TASKS})

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Enter an IANA timezone.") from None
        return value

    @model_validator(mode="after")
    def valid_window(self):
        if (self.quiet_start is None) != (self.quiet_end is None) or (
            self.quiet_start is not None and self.quiet_start == self.quiet_end
        ):
            raise ValueError("Set different quiet-hour endpoints or leave both empty.")
        if set(self.tasks) != set(TASKS):
            raise ValueError("Configure each supported task.")
        return self


class Change(Settings):
    revision: int = Field(strict=True, ge=0)


@dataclass(frozen=True)
class Result:
    count: int = 0
    status: Literal["complete", "idle", "cooldown", "partial"] = "complete"
    retry_at: float = 0
    next_at: float | None = None


def clock():
    return datetime.now(UTC).timestamp()


def quiet(at, settings):
    if settings.quiet_start is None:
        return False
    local = datetime.fromtimestamp(at, ZoneInfo(settings.timezone))
    minute = local.hour * 60 + local.minute
    start, end = settings.quiet_start, settings.quiet_end
    return start <= minute < end if start < end else minute >= start or minute < end


def quiet_end(at, settings):
    if not quiet(at, settings):
        return at
    candidate = (int(at) // 60 + 1) * 60
    while quiet(candidate, settings):
        candidate += 60
    return candidate


def next_day(at):
    return (datetime.fromtimestamp(at, UTC).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()


def iso(at):
    return datetime.fromtimestamp(at, UTC).isoformat() if at is not None else None


def machine_busy():
    if not hasattr(os, "getloadavg"):
        return False
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    return os.getloadavg()[0] >= cpus


class Scheduler:
    def __init__(self, directory, policy, handlers, *, now=clock, busy=machine_busy):
        self.path = directory / "scheduler.sqlite3"
        self.policy, self.handlers, self.now, self.busy = policy, handlers, now, busy
        self.work = set()
        self.loop = None
        self.wake = asyncio.Event()

    @contextmanager
    def _db(self, *, write=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER, data TEXT);
                CREATE TABLE IF NOT EXISTS tasks(
                    task TEXT PRIMARY KEY, due REAL NOT NULL, cooldown REAL NOT NULL DEFAULT 0,
                    owner TEXT, lease REAL, failures INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS runs(
                    id TEXT PRIMARY KEY, task TEXT NOT NULL, started REAL NOT NULL, ended REAL,
                    status TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS daily_runs ON runs(task,started);
                CREATE TABLE IF NOT EXISTS source_runs(source TEXT PRIMARY KEY, due REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS ranked_jobs(position INTEGER PRIMARY KEY, job_id TEXT NOT NULL,
                                                       score REAL NOT NULL, ranked_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS preparation_keys(key TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS alerts(
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, due REAL NOT NULL, seen INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS current_alerts(id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS notification_preferences(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS notification_visits(
                    id TEXT PRIMARY KEY, previous REAL, visited REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS notifications(
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, priority INTEGER NOT NULL, target TEXT,
                    created REAL NOT NULL, read_at REAL, dismissed REAL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS notification_inbox ON notifications(dismissed,priority,created);
                CREATE TABLE IF NOT EXISTS notification_episode(
                    kind TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, notice TEXT);
            """)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _config(db):
        row = db.execute("SELECT revision,data FROM settings WHERE id=1").fetchone()
        return (row["revision"], Settings.model_validate_json(row["data"])) if row else (0, Settings())

    def settings(self):
        with self._db() as db:
            return self._config(db)[1]

    def save(self, change):
        now = self.now()
        with self._db(write=True) as db:
            revision, prior = self._config(db)
            if change.revision != revision:
                raise TemplateError(409, "Refresh the scheduler settings before saving.")
            settings = Settings.model_validate(change.model_dump(exclude={"revision"}))
            db.execute("INSERT OR REPLACE INTO settings VALUES (1,?,?)", (revision + 1, settings.model_dump_json()))
            discovery_changed = prior.tasks["discovery"].minutes != settings.tasks["discovery"].minutes or (
                prior.adaptive_discovery != settings.adaptive_discovery)
            if discovery_changed:
                db.execute("DELETE FROM source_runs")
            for task, rule in settings.tasks.items():
                db.execute("INSERT OR IGNORE INTO tasks(task,due) VALUES (?,?)", (task, now))
                if rule.enabled and (not prior.tasks[task].enabled or prior.tasks[task].minutes != rule.minutes
                                     or (task == "discovery" and discovery_changed)):
                    db.execute("UPDATE tasks SET due=? WHERE task=?", (now, task))
        self.wake.set()
        return self.view()

    def allowed(self):
        policy, stopped = self.policy()
        return not stopped and policy.mode == "autonomous" and policy.allow_workspace_reads

    def guard(self, task, owner, revision=None):
        now = self.now()
        with self._db() as db:
            current, settings = self._config(db)
            row = db.execute("SELECT owner,lease FROM tasks WHERE task=?", (task,)).fetchone()
        if (not self.allowed() or settings.paused or not settings.tasks[task].enabled or quiet(now, settings)
                or (revision is not None and revision != current)
                or not row or row["owner"] != owner or row["lease"] <= now):
            raise TemplateError(409, "The background task is paused or no longer owns its claim.")

    @staticmethod
    def _used(db, task, at):
        start = next_day(at) - 86_400
        return db.execute("SELECT count(*) FROM runs WHERE task=? AND started>=? AND started<?",
                          (task, start, start + 86_400)).fetchone()[0]

    def claim(self):
        at = self.now()
        with self._db(write=True) as db:
            _, settings = self._config(db)
            db.execute("""UPDATE runs SET status='interrupted',ended=? WHERE status='running'
                AND id IN (SELECT owner FROM tasks WHERE lease<=?)""", (at, at))
            db.execute("UPDATE tasks SET owner=NULL,lease=NULL WHERE lease<=?", (at,))
            if settings.paused or quiet(at, settings) or not self.allowed():
                return None
            if db.execute("SELECT count(*) FROM tasks WHERE owner IS NOT NULL").fetchone()[0] >= settings.concurrency:
                return None
            rows = db.execute("SELECT * FROM tasks WHERE owner IS NULL AND due<=? AND cooldown<=?", (at, at)).fetchall()
            rows = sorted(rows, key=lambda row: (-settings.tasks[row["task"]].priority, row["due"], row["task"]))
            overloaded = self.busy()
            for row in rows:
                task = row["task"]
                rule = settings.tasks[task]
                if not rule.enabled or (task == "preparation" and overloaded) or self._used(db, task, at) >= rule.daily_limit:
                    continue
                identifier = uuid4().hex
                db.execute("UPDATE tasks SET owner=?,lease=? WHERE task=?", (identifier, at + LEASE, task))
                db.execute("INSERT INTO runs(id,task,started,status) VALUES (?,?,?,'running')", (identifier, task, at))
                return task, identifier
        return None

    def finish(self, task, owner, status, result=None):
        at = self.now()
        with self._db(write=True) as db:
            row = db.execute("SELECT * FROM tasks WHERE task=? AND owner=? AND lease>?", (task, owner, at)).fetchone()
            if not row:
                return
            _, settings = self._config(db)
            frequency = settings.tasks[task].minutes * 60
            failures = min(row["failures"] + 1, 8) if status in {"failed", "cooldown", "partial"} else 0
            delay = min(3600, 60 * 2 ** failures) if failures else 0
            due = at if status == "interrupted" else (
                result.next_at if result and result.next_at is not None else at + (delay or frequency))
            cooldown = max(at + delay, result.retry_at if result else 0) if failures else 0
            db.execute("UPDATE tasks SET due=?,cooldown=?,owner=NULL,lease=NULL,failures=? WHERE task=?",
                       (due, cooldown, failures, task))
            db.execute("UPDATE runs SET ended=?,status=?,count=? WHERE id=?", (at, status, result.count if result else 0, owner))
            db.execute("""DELETE FROM runs WHERE ended IS NOT NULL AND started<?
                          AND rowid NOT IN (SELECT rowid FROM runs ORDER BY started DESC LIMIT 300)""", (at - 86_400,))

    async def _execute(self, task, owner):
        status, result = "failed", None
        try:
            with self._db() as db:
                revision, _ = self._config(db)
            def guard():
                self.guard(task, owner, revision)
            async with asyncio.timeout(TIMEOUT):
                guard()
                result = await self.handlers[task](guard, self)
                guard()
                status = result.status
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        except TemplateError as error:
            if hasattr(error, "retry_after"):
                result = Result(status="cooldown", retry_at=self.now() + error.retry_after)
                status = "cooldown"
            else:
                try:
                    guard()
                except TemplateError:
                    status = "interrupted"
        except Exception:
            LOGGER.warning("Background %s task failed.", task)
        finally:
            self.finish(task, owner, status, result)

    async def _serve(self):
        while True:
            try:
                self.wake.clear()
                while len(self.work) < 2 and (claim := self.claim()):
                    worker = asyncio.create_task(self._execute(*claim))
                    self.work.add(worker)
                    worker.add_done_callback(self._completed)
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=POLL)
                except TimeoutError:
                    pass
            except (OSError, sqlite3.Error):
                LOGGER.warning("Scheduler storage unavailable.")
                await asyncio.sleep(POLL)

    def _completed(self, worker):
        self.work.discard(worker)
        if not worker.cancelled() and worker.exception():
            LOGGER.warning("A background task could not persist its outcome.")
        self.wake.set()

    def start(self):
        self.wake = asyncio.Event()
        self.loop = asyncio.create_task(self._serve())

    async def close(self):
        for task in [self.loop, *self.work]:
            if task:
                task.cancel()
        await asyncio.gather(*(task for task in [self.loop, *self.work] if task), return_exceptions=True)

    def view(self):
        at = self.now()
        with self._db() as db:
            revision, settings = self._config(db)
            tasks = {row["task"]: row for row in db.execute("SELECT * FROM tasks")}
            schedule = {}
            for task in TASKS:
                rule = settings.tasks[task]
                row = tasks.get(task)
                used = self._used(db, task, at)
                due = max(at, row["due"], row["cooldown"]) if row else at
                if used >= rule.daily_limit:
                    due = max(due, next_day(at))
                schedule[task] = {"next": iso(quiet_end(due, settings)) if rule.enabled else None,
                                  "used": used, "running": bool(row and row["owner"] and row["lease"] > at)}
            history = [{"task": row["task"], "status": row["status"], "count": row["count"],
                        "started": iso(row["started"]), "ended": iso(row["ended"])}
                       for row in db.execute("SELECT * FROM runs ORDER BY started DESC,rowid DESC LIMIT 40")]
            alerts = [{"id": row["id"], "kind": row["kind"], "target": row["target"], "due": iso(row["due"])}
                      for row in db.execute("SELECT * FROM alerts WHERE seen=0 ORDER BY due LIMIT 40")]
            ranked = [{"target": row["job_id"], "score": row["score"], "ranked_at": iso(row["ranked_at"])}
                      for row in db.execute("SELECT * FROM ranked_jobs ORDER BY position")]
        return {"revision": revision, "settings": settings, "now": iso(at), "allowed": self.allowed(),
                "tasks": schedule, "history": history, "alerts": alerts, "ranked": ranked}

    def alert(self, db, kind, target, due):
        identifier = sha256(f"{kind}:{target}:{due}".encode()).hexdigest()
        db.execute("INSERT OR IGNORE INTO current_alerts VALUES (?)", (identifier,))
        return db.execute("INSERT OR IGNORE INTO alerts(id,kind,target,due) VALUES (?,?,?,?)",
                          (identifier, kind, target, due)).rowcount


def scheduler_router(scheduler, authorize, titles):
    router = APIRouter(prefix="/api/scheduler", dependencies=[Depends(authorize)])

    @router.get("")
    def status():
        result = scheduler.view()
        if result["alerts"] or result["ranked"]:
            titles([*result["alerts"], *result["ranked"]])
        return result

    @router.put("")
    async def save(change: Change):
        scheduler.save(change)
        return status()

    @router.post("/alerts/{identifier}/read")
    def read(identifier: str):
        with scheduler._db(write=True) as db:
            db.execute("UPDATE alerts SET seen=1 WHERE id=?", (identifier,))
        return {"saved": True}

    return router
