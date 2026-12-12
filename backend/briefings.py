"""Private dashboard notifications and briefings from existing workspace records."""

import asyncio
import json
import re
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import Field, field_validator, model_validator

from backend.job_models import JobError
from backend.resume_templates import TemplateError, TemplateModel
from backend.scheduler import Result, Settings, iso, quiet

Category = Literal["matches", "deadlines", "recruitment", "intervention"]
_CATEGORIES = ["matches", "deadlines", "recruitment", "intervention"]
_DEADLINES = {"job_deadline", "deadline", "interview", "assessment", "follow_up"}
_LABELS = {
    "job_deadline": "Job deadline", "deadline": "Recruitment deadline", "interview": "Interview",
    "assessment": "Assessment", "follow_up": "Follow-up due", "reply": "Recruiter reply",
    "application_status": "External application status changed",
    "strong_match": "Strong estimated job match", "intervention": "Applications need attention",
    "daily": "Daily briefing", "weekly": "Weekly career report",
}


class Preferences(TemplateModel):
    timezone: str | None = Field(default=None, max_length=80)
    quiet_start: int | None = Field(default=None, strict=True, ge=0, le=1439)
    quiet_end: int | None = Field(default=None, strict=True, ge=0, le=1439)
    categories: list[Category] = Field(default_factory=lambda: list(_CATEGORIES), max_length=4)
    minimum_fit: int = Field(default=75, strict=True, ge=0, le=100)
    daily_minute: int | None = Field(default=480, strict=True, ge=0, le=1439)
    weekly_day: int = Field(default=0, strict=True, ge=0, le=6)
    weekly_minute: int | None = Field(default=480, strict=True, ge=0, le=1439)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        return Settings.valid_zone(value) if value is not None else value

    @model_validator(mode="after")
    def valid_preferences(self):
        if (self.quiet_start is None) != (self.quiet_end is None) or (
            self.quiet_start is not None and self.quiet_start == self.quiet_end
        ):
            raise ValueError("Enter two different quiet-hour endpoints.")
        if len(self.categories) != len(set(self.categories)):
            raise ValueError("Use each notification topic once.")
        return self


class Change(Preferences):
    revision: int = Field(strict=True, ge=0)


class BriefingZone(TemplateModel):
    timezone: str = Field(max_length=80)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        # Chromium still reports this alias, which slim tzdata builds may omit.
        return Settings.valid_zone("Asia/Kolkata" if value == "Asia/Calcutta" else value)


class Visit(BriefingZone):
    id: UUID


class Update(TemplateModel):
    action: Literal["read", "unread", "dismiss"]


def periods(at, prefs, zone):
    """Most recent completed day and reporting week whose delivery time has passed."""
    local = datetime.fromtimestamp(at, zone)
    today = local.date()
    minute = local.hour * 60 + local.minute
    for kind, days, due in (("daily", 1, prefs.daily_minute), ("weekly", 7, prefs.weekly_minute)):
        if due is None:
            continue
        end = today if days == 1 else today - timedelta(days=(today.weekday() - prefs.weekly_day) % 7)
        if end == today and minute < due:
            end -= timedelta(days=days)
        begin = end - timedelta(days=days)
        yield kind, end.isoformat(), datetime.combine(begin, time.min, zone).timestamp(), datetime.combine(end, time.min, zone).timestamp()


class Briefings:
    def __init__(self, scheduler, applications, supervisor, collect_alerts, *, analytics=None, guidance=None, career_reviews=None):
        self.scheduler, self.apps, self.supervisor, self.collect_alerts = scheduler, applications, supervisor, collect_alerts
        self.workspace = applications.workspace
        self.analytics = analytics
        self.guidance = guidance
        self.career_reviews = career_reviews

    @staticmethod
    def _preferences(db):
        row = db.execute("SELECT revision,data FROM notification_preferences WHERE singleton=1").fetchone()
        return (row["revision"], Preferences.model_validate_json(row["data"])) if row else (0, Preferences())

    def save(self, command):
        with self.scheduler._db(write=True) as db:
            revision, _ = self._preferences(db)
            if revision != command.revision:
                raise TemplateError(409, "Refresh the notification preferences before saving.")
            prefs = Preferences.model_validate(command.model_dump(exclude={"revision"}))
            db.execute("INSERT OR REPLACE INTO notification_preferences VALUES (1,?,?)", (revision + 1, prefs.model_dump_json()))

    def _job_matches(self, start, end, prefs, moment):
        criteria = self.workspace.jobs.opportunity_preferences().model_copy(update={"sort": "fit", "view": "active"})
        return self.workspace.search(criteria, 12, 0, private=False, minimum_fit=prefs.minimum_fit,
                                     discovery_window=(start, end), moment=datetime.fromtimestamp(moment, UTC))

    def _guard(self):
        policy, stopped = self.supervisor.policy()
        if stopped or not policy.allow_workspace_reads:
            raise TemplateError(409, "Supervisor controls currently block briefing generation.")

    def opening(self, command):
        self._guard()
        at = self.scheduler.now()
        with self.scheduler._db(write=True) as db:
            _, prefs = self._preferences(db)
            visit = db.execute("SELECT previous,visited FROM notification_visits WHERE id=?", (str(command.id),)).fetchone()
            if visit:
                since, at = visit["previous"], visit["visited"]
            else:
                since = db.execute("SELECT MAX(visited) FROM notification_visits WHERE visited <= ?", (at,)).fetchone()[0]
                db.execute("INSERT INTO notification_visits VALUES (?,?,?)", (str(command.id), since, at))
                db.execute("""DELETE FROM notification_visits WHERE rowid NOT IN
                              (SELECT rowid FROM notification_visits ORDER BY visited DESC,rowid DESC LIMIT 50)""")
        page = self._job_matches(since if since is not None else at - 86400, at, prefs, at)
        local, greeting = self._greeting(prefs.timezone or command.timezone)
        return {"greeting": greeting, "now": local.isoformat(),
                "since": iso(since), "through": iso(at), "total": page.total, "jobs": page.items[:5]}

    def _greeting(self, timezone, at=None):
        local = datetime.fromtimestamp(self.scheduler.now() if at is None else at, ZoneInfo(timezone))
        period = "morning" if local.hour < 12 else "afternoon" if local.hour < 18 else "evening"
        names = self.apps.profiles.confirmed_application_values(("personal.preferred_name", "personal.full_name"), authorized=True)
        name = names.get("personal.preferred_name") or names.get("personal.full_name")
        return local, f"Good {period}" + (f", {name}" if name else "")

    def home(self, command):
        self._guard()
        at = self.scheduler.now()
        with self.scheduler._db() as db:
            _, prefs = self._preferences(db)
            upcoming = dict(db.execute("""SELECT a.kind, count(*) FROM alerts a JOIN current_alerts c ON a.id=c.id
                WHERE a.due>=? AND a.due<=? AND a.seen=0 GROUP BY a.kind""", (at, at + 3 * 86400)))
        with self.apps._db() as db:
            interventions = len(self._interventions(db))
        local, greeting = self._greeting(prefs.timezone or command.timezone, at)
        start = datetime.combine(local.date(), time.min, local.tzinfo).timestamp()
        summary = self._reports(start, at, at, upcoming, interventions)
        return {"greeting": greeting, **{key: summary[key] for key in (
            "discovered", "applications_created", "recorded_submissions", "workflow_approvals", "document_reviews",
            "batch_reviews", "outreach_drafts", "upcoming_actions", "interventions",
        )}}

    @staticmethod
    def _interventions(db):
        return sorted(row[0] for row in db.execute("""
            SELECT application_id FROM application_executions WHERE status IN ('uncertain','manual_intervention')
            UNION SELECT application_id FROM external_tracking_issues WHERE issue IS NOT NULL
            UNION
            SELECT i.application_id FROM application_batch_items i
            WHERE i.status IN ('manual_intervention','uncertain') AND NOT EXISTS(
                SELECT 1 FROM application_executions e WHERE e.application_id=i.application_id AND e.status='submitted'
            )"""))

    def _reports(self, start, end, at, upcoming, needs_attention):
        bounds = (iso(start), iso(end))
        with self.apps._db() as db:
            applications = db.execute("SELECT count(*) FROM applications WHERE created >= ? AND created < ?", bounds).fetchone()[0]
            submitted = db.execute("""SELECT count(*) FROM application_executions
                WHERE status='submitted' AND updated >= ? AND updated < ?""", bounds).fetchone()[0]
            outcomes = dict(db.execute("""SELECT kind,count(DISTINCT application_id) FROM application_status_evidence
                WHERE application_id IS NOT NULL AND received >= ? AND received < ? GROUP BY kind""", bounds))
            batch_reviews = db.execute("""SELECT count(DISTINCT i.application_id) FROM application_batch_items i
                WHERE i.status='pending_review' AND NOT EXISTS(SELECT 1 FROM application_executions e
                WHERE e.application_id=i.application_id AND e.status='submitted')""").fetchone()[0]
            drafts = db.execute("SELECT count(*) FROM outreach_messages WHERE status='draft'").fetchone()[0]
        approvals = self.supervisor.pending_approval_count(at)
        with self.apps.tailoring._db() as db:
            documents = db.execute("""SELECT
                (SELECT count(*) FROM draft_renders r JOIN drafts d ON d.id=r.draft_id AND d.version=r.version
                WHERE r.approved=0 AND COALESCE((SELECT decision FROM draft_reviews v WHERE v.draft_id=r.draft_id
                    AND v.version=r.version ORDER BY v.id DESC LIMIT 1),'')<>'reject')
                + (SELECT count(*) FROM cover_letter_versions v JOIN cover_letters c ON c.draft_id=v.draft_id AND c.version=v.version
                   WHERE v.render_id IS NOT NULL AND v.approval IS NULL AND v.rejected=0)""").fetchone()[0]
        discovered = self.workspace.jobs.discovered_count(start, end)
        recommendations = []
        if needs_attention:
            recommendations.append({"text": "Review the applications that need manual attention.", "link": "#applications"})
        if approvals or batch_reviews or drafts:
            recommendations.append({"text": "Review outstanding approvals and drafts.", "link": "#workflows" if approvals else "#applications"})
        if documents:
            recommendations.append({"text": "Review rendered documents waiting for approval.", "link": "#resume-tailoring"})
        if upcoming:
            recommendations.append({"text": "Check upcoming interviews and deadlines.", "link": "#applications"})
        if discovered and not applications:
            recommendations.append({"text": "Review the newly discovered listings before creating application records.", "link": "#job-discovery"})
        return {"start": iso(start), "end": iso(end), "snapshot_at": iso(at), "discovered": discovered,
                "applications_created": applications, "recorded_submissions": submitted, "outcomes": outcomes,
                "workflow_approvals": approvals, "document_reviews": documents, "batch_reviews": batch_reviews, "outreach_drafts": drafts,
                "upcoming_actions": sum(upcoming.values()), "upcoming_by_kind": dict(upcoming),
                "interventions": needs_attention, "recommendations": recommendations}

    @staticmethod
    def _insert(db, kind, key, priority, target, at, data):
        identifier = sha256(f"{kind}:{key}".encode()).hexdigest()
        installed = db.execute("""INSERT OR IGNORE INTO notifications(id,kind,priority,target,created,data)
                                  VALUES (?,?,?,?,?,?)""",
                               (identifier, kind, priority, target, at, json.dumps(data))).rowcount
        return identifier, installed

    def produce(self, guard):
        guard()
        at = self.scheduler.now()
        settings = self.scheduler.settings()
        with self.scheduler._db() as db:
            revision, prefs = self._preferences(db)
            alerts = [dict(row) for row in db.execute("""SELECT a.* FROM alerts a JOIN current_alerts c ON a.id=c.id
                WHERE a.due>=? ORDER BY a.due""", (at - 86400,))]
        seen_alerts = {row["id"] for row in alerts if row["seen"]}
        zone = ZoneInfo(prefs.timezone or settings.timezone)
        if quiet(at, prefs.model_copy(update={"timezone": zone.key})):
            return Result(status="idle")
        with self.apps._db() as db:
            needs_attention = self._interventions(db)
            mail = list(db.execute("""SELECT id,kind,application_id,received FROM recruitment_mail
                WHERE received>=? AND received<=? AND decision<>'dismissed' AND kind IN
                ('recruiter','rejected','offer','interview','assessment') ORDER BY received DESC LIMIT 100""",
                                   (iso(at - 14 * 86400), iso(at))))
            replies = list(db.execute("""SELECT r.message_id, r.application_id, r.received FROM recruitment_replies r
                JOIN recruitment_mail m ON m.id=r.message_id WHERE r.received>=? AND r.received<=?
                AND m.decision IS NOT 'dismissed' ORDER BY r.received DESC LIMIT 100""", (iso(at - 14 * 86400), iso(at))))
            updates = list(db.execute("""SELECT id,kind,application_id,received FROM application_status_evidence
                WHERE source<>'gmail' AND received>=? AND received<=? ORDER BY received DESC LIMIT 100""",
                                      (iso(at - 14 * 86400), iso(at))))
        records = []
        if "matches" in prefs.categories:
            page = self._job_matches(at - 7 * 86400, at, prefs, at)
            records.extend(("strong_match", str(job.id), 2, str(job.id), {"score": job.score}) for job in page.items)
        if "deadlines" in prefs.categories:
            records.extend((row["kind"], row["id"], 3 if row["due"] <= at + 86400 else 2,
                            row["target"], {"due": iso(row["due"])}) for row in alerts if row["kind"] in _DEADLINES)
        if "recruitment" in prefs.categories:
            records.extend(("application_status", row["id"], 2, row["application_id"],
                            {"outcome": row["kind"], "received": row["received"]}) for row in updates)
            linked = {row["message_id"]: row for row in replies}
            for row in mail:
                reply = linked.pop(row["id"], None)
                records.append(("reply", row["id"], 3 if row["kind"] in {"offer", "interview"} else 2,
                                row["application_id"] or (reply["application_id"] if reply else None),
                                {"outcome": row["kind"], "received": row["received"]}))
            records.extend(("reply", row["message_id"], 2, row["application_id"], {"received": row["received"]})
                           for row in linked.values())
        for kind, key, start, end in periods(at, prefs, zone):
            identifier = sha256(f"{kind}:{key}".encode()).hexdigest()
            with self.scheduler._db() as db:
                if db.execute("SELECT 1 FROM notifications WHERE id=?", (identifier,)).fetchone():
                    continue
            upcoming = Counter(row["kind"] for row in alerts if at <= row["due"] <= at + 3 * 86400)
            report = self._reports(start, end, at, upcoming, len(needs_attention))
            if kind == "weekly" and self.analytics:
                report["analytics"] = self.analytics.summary(
                    datetime.fromtimestamp(start, UTC), datetime.fromtimestamp(end, UTC), datetime.fromtimestamp(at, UTC))
            if kind == "weekly" and self.career_reviews:
                summary = self.career_reviews.weekly(key, datetime.fromtimestamp(at, UTC), guard)
                report["career_reviews"] = {"reviews": summary["reviews"]}
                report["guidance"] = {"profiles_reviewed": summary["reviews"],
                                      "profiles_with_priority_gaps": summary["profiles_with_priority_gaps"]}
            elif kind == "weekly" and self.guidance:
                report["guidance"] = self.guidance.weekly(datetime.fromtimestamp(at, UTC))
            records.append((kind, key, 1, None, report))
        guard()
        with self.scheduler._db(write=True) as db:
            if self._preferences(db)[0] != revision:
                return Result(status="idle")
            created = 0
            for kind, key, priority, target, data in records:
                identifier, inserted = self._insert(db, kind, key, priority, target, at, data)
                if key in seen_alerts and inserted:
                    db.execute("UPDATE notifications SET read_at=? WHERE id=?", (at, identifier))
                if kind in _DEADLINES and not inserted:
                    db.execute("UPDATE notifications SET priority=MAX(priority,?) WHERE id=? AND dismissed IS NULL",
                               (priority, identifier))
                created += inserted
            key = sha256(",".join(needs_attention).encode()).hexdigest() if needs_attention and "intervention" in prefs.categories else ""
            previous = db.execute("SELECT fingerprint,notice FROM notification_episode WHERE kind='intervention'").fetchone()
            if (previous["fingerprint"] if previous else "") != key:
                if previous and previous["notice"]:
                    db.execute("UPDATE notifications SET dismissed=COALESCE(dismissed,?) WHERE id=?", (at, previous["notice"]))
                notice = None
                if key:
                    notice, installed = self._insert(db, "intervention", uuid4().hex, 3, None, at, {"count": len(needs_attention)})
                    created += installed
                db.execute("INSERT OR REPLACE INTO notification_episode VALUES ('intervention',?,?)", (key, notice))
        return Result(count=created)

    async def refresh(self, guard, scheduler):
        alerts = await self.collect_alerts(guard, scheduler)
        result = await asyncio.to_thread(self.produce, guard)
        return Result(count=alerts.count + result.count)

    def unread(self):
        with self.scheduler._db() as db:
            return db.execute("SELECT count(*) FROM notifications WHERE read_at IS NULL AND dismissed IS NULL").fetchone()[0]

    def update(self, identifier, change):
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise TemplateError(422, "Invalid notification ID.")
        at = self.scheduler.now()
        with self.scheduler._db(write=True) as db:
            if change.action == "dismiss":
                result = db.execute("UPDATE notifications SET dismissed=? WHERE id=? AND dismissed IS NULL", (at, identifier))
            else:
                value = at if change.action == "read" else None
                result = db.execute("UPDATE notifications SET read_at=? WHERE id=? AND dismissed IS NULL", (value, identifier))
            if not result.rowcount:
                raise TemplateError(404, "Notification not found.")

    def inbox(self, offset=0):
        with self.scheduler._db() as db:
            revision, prefs = self._preferences(db)
            rows = db.execute("""SELECT * FROM notifications WHERE dismissed IS NULL
                ORDER BY read_at IS NOT NULL,priority DESC,created DESC,rowid DESC LIMIT 41 OFFSET ?""", (offset,)).fetchall()
        items = []
        with self.apps._db() as db:
            for row in rows[:40]:
                kind, target = row["kind"], row["target"]
                title = _LABELS[kind]
                link = ("#recruitment-email" if kind == "reply" else "#application-batches" if kind == "intervention" else
                        "#interviews-and-deadlines" if kind in {"deadline", "interview", "assessment"} else "#applications")
                detail = json.loads(row["data"])
                job = None
                if kind in {"strong_match", "job_deadline"}:
                    link = "#job-discovery"
                    try:
                        job = self.workspace.jobs.get(target)
                    except JobError:
                        pass
                elif target:
                    application = db.execute("SELECT job_id FROM applications WHERE id=?", (target,)).fetchone()
                    job, _ = self.apps._job(application) if application else (None, [])
                if job and job.details.title:
                    title += " · " + job.details.title
                items.append({"id": row["id"], "kind": kind, "title": title, "priority": row["priority"],
                              "created": iso(row["created"]), "read": row["read_at"] is not None,
                              "link": link if kind not in {"daily", "weekly"} else None, "detail": detail})
        return {"revision": revision, "preferences": prefs, "unread": self.unread(), "items": items, "more": len(rows) > 40}


def briefing_router(service, authorize):
    router = APIRouter(prefix="/api/briefings", dependencies=[Depends(authorize)])

    @router.get("")
    def inbox(offset: int = 0):
        if not 0 <= offset <= 100_000:
            raise TemplateError(422, "Invalid notification page.")
        return service.inbox(offset)

    @router.post("/open")
    def opening(command: Visit):
        return service.opening(command)

    @router.get("/home")
    def homepage(timezone: str = "UTC"):
        try:
            command = BriefingZone(timezone=timezone)
        except ValueError:
            raise TemplateError(422, "Choose a valid time zone.") from None
        return service.home(command)

    @router.post("/refresh")
    async def refresh():
        await service.refresh(service._guard, service.scheduler)
        return service.inbox()

    @router.put("/preferences")
    def preferences(command: Change):
        service.save(command)
        return service.inbox()

    @router.post("/notifications/{identifier}")
    def update(identifier: str, command: Update):
        service.update(identifier, command)
        return {"saved": True}

    return router
