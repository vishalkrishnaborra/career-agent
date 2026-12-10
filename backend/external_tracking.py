"""Local import and read-only tracking of applications submitted elsewhere."""

import http.client
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from lxml import etree, html
from pydantic import AwareDatetime, Field, StrictBool, field_validator

from backend.application_analytics import record_submission_context
from backend.applications import ApplicationStart
from backend.browser_inspection import InspectionBlocked, check_captcha, fetch_application
from backend.execution import AuditEvent
from backend.job_models import ManualJob, canonical_job_url, safe_job_url
from backend.live_applications import scope_key
from backend.resume_tailoring import RenderDecision
from backend.resume_templates import TemplateError, TemplateModel

Outcome = Literal["submitted", "acknowledged", "interview", "assessment", "offer", "rejected"]
_TERMINAL = {"offer", "rejected"}
_STATUSES = {
    "submitted": "submitted", "application received": "acknowledged", "received": "acknowledged",
    "under review": "acknowledged", "interview scheduled": "interview",
    "assessment requested": "assessment", "offer extended": "offer", "rejected": "rejected",
    "not selected": "rejected",
}
_UNKNOWN = {"login", "captcha", "restricted", "restricted_network", "manual_only", "manual_navigation",
            "expired", "unavailable", "unsupported", "ambiguous_status", "conflicting_status", "mfa"}


def now():
    return datetime.now(UTC)


def _url(value):
    if value and (not safe_job_url(value) or not value.isascii()):
        raise ValueError("Enter a valid HTTPS link.")
    return value


def public_job_url(value):
    url = urlsplit(value)
    if url.query or url.fragment or re.search(r"(?:^|/)(?:status|application-status|track|tracking)(?:/|$)", url.path, re.I):
        raise ValueError("Use a public job URL without tracking parameters.")
    return value


def public_status_url(value):
    url = urlsplit(value)
    return (not url.query and not url.fragment
            and bool(re.fullmatch(r"/(?:(?:careers|applications?)/)?(?:status|application-status)/?", url.path)))


class ExternalImport(TemplateModel):
    job_id: UUID | None = None
    job_url: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=150)
    company: str | None = Field(default=None, max_length=150)
    career_id: UUID | None = None
    submitted_at: AwareDatetime
    status: Outcome = "submitted"
    status_url: str | None = Field(default=None, max_length=2048)
    resume: RenderDecision | None = None
    reference: str | None = Field(default=None, min_length=10, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    fetch_details: StrictBool = False
    monitor: StrictBool = False
    confirmed: StrictBool

    @field_validator("job_url")
    @classmethod
    def safe_public_job(cls, value):
        return public_job_url(_url(value)) if value else None

    @field_validator("status_url")
    @classmethod
    def safe_status(cls, value):
        return _url(value)


class TrackingData(TemplateModel):
    status_url: str | None = None
    resume: RenderDecision | None = None
    reference: str | None = None


class TrackingUpdate(TemplateModel):
    status: Outcome
    confirmed: StrictBool


class TrackingMonitor(TemplateModel):
    enabled: StrictBool


def job_details(source):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    check_captcha(root)
    for script in root.xpath('//script[@type="application/ld+json"]/text()')[:8]:
        try:
            payload = json.loads(script)
        except (ValueError, RecursionError):
            continue
        candidates = payload.get("@graph", [payload]) if isinstance(payload, dict) else payload
        if not isinstance(candidates, list):
            continue
        for item in candidates[:20]:
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            employer = item.get("hiringOrganization")
            details = {key: " ".join(value.split())[:150] for key, value in {
                "title": item.get("title"), "company": employer.get("name") if isinstance(employer, dict) else None,
            }.items() if isinstance(value, str) and value.strip()}
            if isinstance(item.get("validThrough"), str):
                try:
                    deadline = datetime.fromisoformat(item["validThrough"])
                    if deadline.tzinfo:
                        details["deadline"] = deadline
                except ValueError:
                    pass
            return details
    return {}


def portal_status(source):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    check_captcha(root)
    if root.xpath('//input[@type="password"]'):
        raise InspectionBlocked("login")
    if root.xpath('//input[@autocomplete="one-time-code"]'):
        raise InspectionBlocked("mfa")
    for node in root.xpath("//script|//style|//template|//*[@hidden or @aria-hidden='true']"):
        if node.getparent() is not None:
            node.drop_tree()
    # Require an explicit status label, not a keyword in general page copy.
    blocks = [" ".join(node.text_content().split())
              for node in root.xpath("//p|//li|//tr|//dd|//div[not(*)]")][:200]
    values = [match[1] for block in blocks if (match := re.fullmatch(r"application status\s*:\s*(.{1,80})", block, re.I))]
    for node in root.xpath("//dt[following-sibling::*[1][self::dd]]")[:25]:
        if node.text_content().strip().casefold().rstrip(":") == "application status":
            values.append(node.getnext().text_content().strip())
    mapped = {_STATUSES.get(item.strip().casefold()) for item in values}
    if len(mapped) != 1 or None in mapped:
        raise InspectionBlocked("ambiguous_status")
    return mapped.pop()


class ExternalTracking:
    def __init__(self, apps, supervisor):
        self.apps, self.supervisor = apps, supervisor

    def permit(self):
        policy, stopped = self.supervisor.policy()
        if stopped or not policy.allow_workspace_reads:
            raise TemplateError(403, "Supervisor controls block external tracking.")

    @staticmethod
    def _event(db, identifier, status, source, at):
        if status != "submitted":
            db.execute("""INSERT INTO external_application_events
                SELECT ?,?,?,?,? WHERE NOT EXISTS (
                    SELECT 1 FROM external_application_events WHERE application_id=? AND kind=?
                )""", (str(uuid4()), identifier, status, at.isoformat(), source, identifier, status))

    def import_submission(self, command):
        self.permit()
        at = now()
        submitted = command.submitted_at.astimezone(UTC)
        if not command.confirmed:
            raise TemplateError(403, "Confirm that you submitted this application.")
        if submitted > at or (command.job_id and command.job_url):
            raise TemplateError(422, "Provide a past submission date and one job selection.")
        if not (command.job_id or command.job_url or (command.status_url and command.title)):
            raise TemplateError(422, "Choose a job, enter a public job URL, or add a status link and role title.")
        permitted = bool(command.status_url and public_status_url(command.status_url))
        if command.monitor and not permitted:
            raise TemplateError(422, "Automatic checks require a public status URL without a private path or query.")
        with self.apps._db(write=True) as db:
            key = self.apps.vault.fingerprint(b"tracking-link\0" + command.status_url.encode(),
                       encrypted_data_exists=lambda: self.apps._has_data(db)) if command.status_url else None
            linked = db.execute("SELECT application_id FROM external_applications WHERE link_key=?", (key,)).fetchone() if key else None
        details, issue = {}, None
        if command.job_url and command.fetch_details:
            try:
                details = job_details(fetch_application(command.job_url, self.permit))
            except (InspectionBlocked, OSError, http.client.HTTPException, etree.Error):
                issue = "job_details_unavailable"
        jobs = self.apps.workspace.jobs
        existing_job = None
        if command.job_url:
            canonical = canonical_job_url(command.job_url)
            with jobs._connection() as db:
                existing_job = db.execute("""SELECT DISTINCT job_id FROM job_observations
                    WHERE post_key=? OR apply_key=? ORDER BY job_id LIMIT 2""", (canonical, canonical)).fetchall()
            if len(existing_job) > 1:
                raise TemplateError(409, "This URL matches multiple jobs. Select the intended job.")
        if command.job_id:
            job_id = command.job_id
        elif existing_job:
            job_id = existing_job[0]["job_id"]
        elif linked and not command.job_url:
            return self.view(linked["application_id"])
        else:
            job = jobs.manual(ManualJob(posting_url=command.job_url, title=command.title or details.get("title"),
                                        company=command.company or details.get("company"), deadline=details.get("deadline")))
            job_id = job.id
        if linked:
            with self.apps._db() as db:
                row, _ = self.apps._application(db, linked["application_id"])
                job, _ = self.apps._job(row)
            if not job or str(job.id) != str(job_id):
                raise TemplateError(409, "This tracking link already belongs to another application.")
            return self.view(linked["application_id"])
        if command.resume:
            with self.apps.tailoring._db() as drafts:
                row = self.apps.tailoring._draft(drafts, command.resume.draft_id)
                if row["job_id"] != str(job_id):
                    raise TemplateError(409, "The submitted resume belongs to another job.")
                self.apps.tailoring._render_row(drafts, row, command.resume.version, command.resume.render_id)
        record = self.apps.create(ApplicationStart(job_id=job_id, career_id=command.career_id))
        identifier = record["id"]
        self.permit()
        with self.apps._db(write=True) as db:
            row, data = self.apps._application(db, identifier)
            existing = db.execute("SELECT * FROM external_applications WHERE application_id=?", (identifier,)).fetchone()
            if existing:
                if key and existing["link_key"] and existing["link_key"] != key:
                    raise TemplateError(409, "An external application is already recorded for this job.")
                if key and not existing["link_key"]:
                    saved = self.apps._open(db, "external", identifier, existing["revision"], existing["data"], TrackingData)
                    revision = existing["revision"] + 1
                    data = self.apps._seal(db, "external", identifier, revision, saved.model_copy(update={
                        "status_url": command.status_url, "reference": command.reference or saved.reference,
                    }))
                    db.execute("""UPDATE external_applications SET link_key=?,revision=?,data=?,monitor=?,next_check=?,issue=?
                        WHERE application_id=?""", (key, revision, data, int(command.monitor),
                        at.isoformat() if command.monitor else None, None if command.monitor else "manual_only", identifier))
            else:
                if key and db.execute("SELECT 1 FROM external_applications WHERE link_key=?", (key,)).fetchone():
                    raise TemplateError(409, "This tracking link already belongs to another application.")
                prior = db.execute("SELECT * FROM application_executions WHERE application_id=?", (identifier,)).fetchone()
                if prior and prior["request_id"]:
                    if prior["status"] not in ("submitted", "uncertain"):
                        raise TemplateError(409, "Reconcile the existing submission attempt before importing.")
                    if prior["status"] == "submitted" and db.execute(
                        "SELECT 1 FROM application_dispatch_days WHERE request_id=?", (prior["request_id"],),
                    ).fetchone():
                        raise TemplateError(409, "FRIDAY already recorded this submission.")
                    if prior["status"] == "uncertain":
                        db.execute("UPDATE application_executions SET status='submitted',updated=? WHERE application_id=?",
                                   (submitted.isoformat(), identifier))
                else:
                    job, aliases = self.apps._job(row)
                    keys = [scope_key(value) for value in [str(job.id), *aliases]]
                    existing_destination = job.details.application_url or job.details.posting_url or str(job.id)
                    destination = scope_key(existing_destination)
                    canonical_destination = scope_key(canonical_job_url(existing_destination) or existing_destination)
                    if db.execute(f"""SELECT 1 FROM application_executions WHERE request_id IS NOT NULL AND
                        (destination_key IN (?,?) OR job_key IN ({','.join('?' for _ in keys)}))""",
                                  (destination, canonical_destination, *keys)).fetchone():
                        raise TemplateError(409, "Another application already records this submission.")
                    db.execute("""INSERT INTO application_executions VALUES (?,?,?,?,'submitted',NULL,?)
                        ON CONFLICT(application_id) DO UPDATE SET destination_key=excluded.destination_key,
                        job_key=excluded.job_key,request_id=excluded.request_id,status='submitted',updated=excluded.updated""",
                               (identifier, destination, keys[0], str(uuid4()), submitted.isoformat()))
                if not db.execute("SELECT 1 FROM application_outcome_context WHERE application_id=?", (identifier,)).fetchone():
                    record_submission_context(self.apps, db, row, data.model_copy(update={"resume": command.resume}),
                                              used_resume=bool(command.resume))
                secured = self.apps._seal(db, "external", identifier, 1,
                                          TrackingData(status_url=command.status_url, resume=command.resume,
                                                       reference=command.reference))
                if command.status_url and not command.monitor:
                    issue = issue or "manual_only"
                db.execute("INSERT INTO external_applications VALUES (?,?,1,?,?,NULL,?,?)",
                           (identifier, key, int(command.monitor), at.isoformat() if command.monitor else None, issue, secured))
                self._event(db, identifier, command.status, "manual", at)
        if not existing:
            self.supervisor.append_event(AuditEvent(event="application_manual_submission_recorded", agent="application",
                                                    workflow_id=identifier))
        return self.view(identifier)

    def view(self, identifier):
        with self.apps._db() as db:
            row = db.execute("""SELECT x.*,e.updated AS submitted_at FROM external_applications x
                JOIN application_executions e USING(application_id) WHERE x.application_id=?""", (str(identifier),)).fetchone()
            if not row:
                raise TemplateError(404, "External application tracking was not found.")
            data = self.apps._open(db, "external", row["application_id"], row["revision"], row["data"], TrackingData)
            status = self.apps._recruitment(db, row["application_id"])
            issue = db.execute("SELECT issue FROM external_tracking_issues WHERE application_id=?",
                               (str(identifier),)).fetchone()["issue"]
            return {"id": row["application_id"], "submitted_at": row["submitted_at"], "resume": data.resume,
                    "status": status["kind"] if status else "submitted", "checked": row["checked"],
                    "next_check": row["next_check"], "monitor": bool(row["monitor"]),
                    "has_status_link": bool(data.status_url),
                    "can_monitor": bool(data.status_url and public_status_url(data.status_url)), "intervention": issue}

    def update(self, identifier, command):
        self.permit()
        if not command.confirmed:
            raise TemplateError(403, "Confirm the observed application status.")
        with self.apps._db(write=True) as db:
            if not db.execute("SELECT 1 FROM external_applications WHERE application_id=?", (str(identifier),)).fetchone():
                raise TemplateError(404, "External application tracking was not found.")
            current = self.apps._recruitment(db, str(identifier))
            if current and current["kind"] in _TERMINAL and current["kind"] != command.status:
                raise TemplateError(409, "Review the conflicting terminal outcome before changing this status.")
            self._event(db, str(identifier), command.status, "manual", now())
            db.execute("UPDATE external_applications SET issue=NULL WHERE application_id=?", (str(identifier),))
        return self.view(identifier)

    def monitor(self, identifier, command):
        if command.enabled:
            self.permit()
        with self.apps._db(write=True) as db:
            row = db.execute("SELECT * FROM external_applications WHERE application_id=?", (str(identifier),)).fetchone()
            if not row:
                raise TemplateError(404, "External application tracking was not found.")
            data = self.apps._open(db, "external", row["application_id"], row["revision"], row["data"], TrackingData)
            if command.enabled and not (data.status_url and public_status_url(data.status_url)):
                raise TemplateError(422, "Automatic checks require a permitted public status URL.")
            db.execute("UPDATE external_applications SET monitor=?,next_check=? WHERE application_id=?",
                       (int(command.enabled), now().isoformat() if command.enabled else None, str(identifier)))
        return self.view(identifier)

    def check_due(self, guard, at):
        guard()
        with self.apps._db() as db:
            rows = db.execute("""SELECT * FROM external_applications WHERE monitor=1 AND next_check<=?
                ORDER BY next_check,application_id LIMIT 3""", (at.isoformat(),)).fetchall()
        for row in rows:
            guard()
            identifier = row["application_id"]
            lease = (at + timedelta(minutes=5)).isoformat()
            with self.apps._db(write=True) as db:
                claimed = db.execute("""UPDATE external_applications SET next_check=? WHERE application_id=?
                    AND monitor=1 AND next_check=? RETURNING revision""",
                    (lease, identifier, row["next_check"])).fetchone()
                if not claimed:
                    continue
                data = self.apps._open(db, "external", identifier, row["revision"], row["data"], TrackingData)
            status, issue = None, None
            try:
                if not data.status_url or not public_status_url(data.status_url):
                    raise InspectionBlocked("manual_only")

                def still_allowed():
                    guard()
                    with self.apps._db() as db:
                        if not db.execute("""SELECT 1 FROM external_applications WHERE application_id=?
                                AND revision=? AND monitor=1 AND next_check=?""", (identifier, row["revision"], lease)).fetchone():
                            raise InspectionBlocked("manual_only")

                status = portal_status(fetch_application(data.status_url, still_allowed))
            except InspectionBlocked as error:
                issue = str(error) if str(error) in _UNKNOWN else "unavailable"
            except (OSError, http.client.HTTPException, etree.Error):
                issue = "unavailable"
            guard()
            with self.apps._db(write=True) as db:
                if not db.execute("""SELECT 1 FROM external_applications WHERE application_id=?
                        AND revision=? AND monitor=1 AND next_check=?""", (identifier, row["revision"], lease)).fetchone():
                    continue
                previous = self.apps._recruitment(db, identifier)
                if status and previous and previous["kind"] in _TERMINAL and status != previous["kind"]:
                    issue = "conflicting_status"
                if status and not issue:
                    self._event(db, identifier, status, "portal", at)
                paused = issue in {"captcha", "login", "mfa", "restricted", "restricted_network", "manual_only",
                                   "manual_navigation", "expired", "conflicting_status"}
                db.execute("UPDATE external_applications SET checked=?,issue=?,monitor=?,next_check=? WHERE application_id=?",
                           (at.isoformat(), issue, int(not paused),
                            None if paused else (at + timedelta(hours=24)).isoformat(), identifier))
        return len(rows)
