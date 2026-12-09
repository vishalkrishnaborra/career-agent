"""Application interviews and explicitly approved changes to a private calendar."""

import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends
from pydantic import Field, field_validator

from backend.gmail import ClientSettings, GmailAgent, MailRecord
from backend.job_matching import listing_requirements
from backend.job_models import safe_job_url
from backend.provider_http import read_json
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard

EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
Kind = Literal["interview", "assessment", "deadline"]
Action = Literal["save", "cancel"]
_FIELDS = {"experience": ("title", "accomplishments"), "project": ("summary", "technologies"), "skill": ("name",)}


def utc(value, zone):
    """Resolve a reviewed wall time, rejecting DST gaps and ambiguous folds."""
    try:
        tz = ZoneInfo(zone)
        if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?", value):
            raise ValueError
        local = datetime.fromisoformat(value)
    except (ValueError, ZoneInfoNotFoundError):
        raise TemplateError(422, "Enter a complete date and time and a valid IANA timezone.") from None
    if local.tzinfo:
        return local.astimezone(UTC)
    choices = {instant for fold in (0, 1)
               if (instant := local.replace(tzinfo=tz, fold=fold).astimezone(UTC)).astimezone(tz).replace(tzinfo=None) == local}
    if len(choices) != 1:
        raise TemplateError(422, "This local time is skipped or repeated by daylight saving. Enter the exact time with its UTC offset.")
    return choices.pop()


class EventInput(TemplateModel):
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    start: str = Field(max_length=35)
    end: str = Field(max_length=35)
    timezone: str = Field(min_length=1, max_length=80)
    meeting_link: str | None = Field(default=None, max_length=1000)
    reminders: list[int] = Field(default_factory=list, max_length=5)

    @field_validator("title")
    @classmethod
    def title_text(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Enter a printable title.")
        return value.strip()

    @field_validator("meeting_link")
    @classmethod
    def validate_link(cls, value):
        if value and (not value.startswith("https://") or not safe_job_url(value)):
            raise ValueError("Enter a valid HTTPS meeting link.")
        return value or None

    @field_validator("reminders")
    @classmethod
    def reminder_minutes(cls, values):
        if len(set(values)) != len(values) or any(not 0 <= value <= 40_320 for value in values):
            raise ValueError("Use up to five distinct reminders from 0 to 40320 minutes.")
        return sorted(values)


class Start(EventInput):
    application_id: UUID
    source: str | None = Field(default=None, max_length=64)


class Edit(EventInput, VersionGuard):
    pass


class Event(TemplateModel):
    kind: Kind
    title: str
    start: datetime
    end: datetime
    timezone: str
    meeting_link: str | None
    reminders: list[int]


class Published(TemplateModel):
    account: str
    etag: str
    event: Event
    marker: str


class Attempt(TemplateModel):
    action: Action
    account: str
    marker: str


class State(TemplateModel):
    event: Event
    published: Published | None = None
    attempt: Attempt | None = None


class Preview(VersionGuard):
    action: Action


class Apply(Preview):
    approval: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: Literal[True]


def _event(command):
    start, end = (utc(value, command.timezone) for value in (command.start, command.end))
    if not start < end or (end - start).total_seconds() > 7 * 86_400:
        raise TemplateError(422, "End must follow start by no more than seven days.")
    return Event(**command.model_dump(include={"kind", "title", "timezone", "meeting_link", "reminders"}), start=start, end=end)


def _body(event, marker):
    return {"summary": event.title, "description": event.meeting_link or "",
            "start": {"dateTime": event.start.isoformat(), "timeZone": event.timezone},
            "end": {"dateTime": event.end.isoformat(), "timeZone": event.timezone},
            "visibility": "private",
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": n} for n in event.reminders]},
            "extendedProperties": {"private": {"fridayReview": marker}}}


def _etag(payload):
    tag = payload.get("etag") if isinstance(payload, dict) else None
    return tag if isinstance(tag, str) and re.fullmatch(r'"[!-!#-~]{1,180}"', tag) else None


def _marker(payload):
    properties = (payload or {}).get("extendedProperties")
    private = properties.get("private") if isinstance(properties, dict) else None
    return private.get("fridayReview") if isinstance(private, dict) else None


def _matches(payload, event_id, event, marker):
    if (not isinstance(payload, dict) or payload.get("id") != event_id or not _etag(payload)
            or _marker(payload) != marker or payload.get("status") == "cancelled"
            or payload.get("attendees") or payload.get("recurrence")
            or payload.get("summary") != event.title or (payload.get("description") or "") != (event.meeting_link or "")
            or payload.get("visibility") != "private"):
        return False
    try:
        for key, expected in (("start", event.start), ("end", event.end)):
            value = datetime.fromisoformat(payload[key]["dateTime"])
            if value.tzinfo is None or value != expected:
                return False
        reminders = payload["reminders"]
        overrides = reminders.get("overrides", [])
        return (reminders.get("useDefault") is False and all(item["method"] == "popup" for item in overrides)
                and sorted(item["minutes"] for item in overrides) == event.reminders)
    except (KeyError, TypeError, AttributeError, ValueError):
        return False


class Interviews:
    def __init__(self, apps, policy, gmail, sender):
        self.apps, self.policy, self.gmail, self.sender = apps, policy, gmail, sender
        self.oauth = GmailAgent(apps, lambda: policy()[1], calendar=True)

    def guard(self):
        policy, stopped = self.policy()
        if stopped or not policy.allow_workspace_reads:
            raise TemplateError(409, "Supervisor controls currently block this calendar action.")

    def recover(self):
        with self.apps._db(write=True) as db:
            db.execute("UPDATE interviews SET status='uncertain' WHERE status='dispatching'")

    def _load(self, db, identifier, expected=None):
        row = db.execute("SELECT * FROM interviews WHERE id=?", (str(identifier),)).fetchone()
        if not row:
            raise TemplateError(404, "Interview record not found.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "Open the current interview revision.")
        return row, self.apps._open(db, "interview", row["id"], row["version"], row["data"], State)

    def _write(self, db, row, state, status, *, revision=None, fingerprint=None):
        version = revision or row["version"]
        data = self.apps._seal(db, "interview", row["id"], version, state)
        db.execute("""UPDATE interviews SET version=?,data=?,status=?,fingerprint=? WHERE id=?""",
                   (version, data, status, fingerprint if fingerprint is not None else row["fingerprint"], row["id"]))

    def _duplicate(self, db, application, event, skip=None):
        for row in db.execute("SELECT id FROM interviews WHERE application_id=? AND status<>'cancelled'", (application,)):
            if row["id"] == skip:
                continue
            _, state = self._load(db, row["id"])
            options = [state.event] + ([state.published.event] if state.published else [])
            if any(item.kind == event.kind and item.start == event.start for item in options):
                raise TemplateError(409, "An event for this application already has that type and start time.")
        return sha256(f"{application}:{event.kind}:{event.start.isoformat()}".encode()).hexdigest()

    def create(self, command):
        self.guard()
        event, identifier, application = _event(command), str(uuid4()), str(command.application_id)
        with self.apps._db(write=True) as db:
            self.apps._application(db, application)
            if command.source:
                source = db.execute("SELECT application_id,decision,kind FROM recruitment_mail WHERE id=?", (command.source,)).fetchone()
                if not source or source["application_id"] != application or source["decision"] not in {"automatic", "confirmed"}:
                    raise TemplateError(409, "Match this recruitment email to the application first.")
                if db.execute("SELECT 1 FROM interviews WHERE source=? AND source_kind=?", (command.source, event.kind)).fetchone():
                    raise TemplateError(409, "This email already has an event of that type. Edit the existing event.")
            fingerprint = self._duplicate(db, application, event)
            data = self.apps._seal(db, "interview", identifier, 1, State(event=event))
            db.execute("INSERT INTO interviews VALUES (?,?,?,?,1,'draft',?,?)",
                       (identifier, application, command.source, event.kind if command.source else None, fingerprint, data))
        return self.detail(identifier)

    def edit(self, identifier, command):
        self.guard()
        event = _event(command)
        with self.apps._db(write=True) as db:
            row, state = self._load(db, identifier, command.expected_version)
            if row["status"] in {"dispatching", "uncertain", "cancelled"}:
                raise TemplateError(409, "Resolve the existing calendar action before editing.")
            if row["source_kind"] and row["source_kind"] != event.kind:
                raise TemplateError(409, "Keep the event type linked to this email. Create another event for a different type.")
            fingerprint = self._duplicate(db, row["application_id"], event, row["id"])
            state.event = event
            self._write(db, row, state, "draft", revision=row["version"] + 1, fingerprint=fingerprint)
        return self.detail(identifier)

    def detail(self, identifier):
        with self.apps._db() as db:
            row, state = self._load(db, identifier)
            return self._view(row, state)

    def discard(self, identifier, expected):
        self.guard()
        with self.apps._db(write=True) as db:
            row, state = self._load(db, identifier, expected)
            if row["status"] != "draft" or state.published:
                raise TemplateError(409, "Only an unpublished local draft can be dismissed.")
            self._write(db, row, state, "cancelled", revision=row["version"] + 1, fingerprint=row["id"])
        return self.detail(identifier)

    @staticmethod
    def _view(row, state):
        return {"id": row["id"], "application_id": row["application_id"], "source": row["source"],
                "version": row["version"], "status": row["status"], "event": state.event,
                "published": state.published.event if state.published else None}

    def summary(self):
        with self.apps._db() as db:
            return {"calendar_records": db.execute("SELECT count(*) FROM interviews WHERE status <> 'cancelled'").fetchone()[0]}

    def upcoming(self, applications):
        if not applications:
            return {}
        after = datetime.now(UTC)
        upcoming = {}
        with self.apps._db() as db:
            for row in db.execute(f"""SELECT * FROM interviews WHERE status<>'cancelled'
                                      AND application_id IN ({','.join('?' for _ in applications)})""", applications):
                state = self.apps._open(db, "interview", row["id"], row["version"], row["data"], State)
                event = state.published.event if state.published else state.event
                current = upcoming.get(row["application_id"])
                if event.start >= after and (current is None or event.start < current["at"]):
                    upcoming[row["application_id"]] = {"kind": event.kind, "at": event.start}
        return upcoming

    def dashboard(self):
        with self.apps._db() as db:
            rows = list(db.execute("SELECT id FROM interviews ORDER BY rowid DESC LIMIT 200"))
            items = [self._view(*self._load(db, row["id"])) for row in rows]
            sources = []
            for row in db.execute("""SELECT m.id,m.data FROM recruitment_mail m
                                     WHERE m.data IS NOT NULL AND m.decision <> 'dismissed'
                                     ORDER BY m.received DESC LIMIT 200"""):
                record = self.apps._open(db, "recruitment", row["id"], 1, row["data"], MailRecord)
                kinds = {record.kind} & {"interview", "assessment"}
                if any(date.get("kind") == "deadline" for date in record.dates):
                    kinds.add("deadline")
                used = {item["source_kind"] for item in db.execute("SELECT source_kind FROM interviews WHERE source=?", (row["id"],))}
                if kinds - used:
                    sources.append({"id": row["id"], "kind": record.kind, "dates": record.dates, "subject": record.subject,
                                    "application_id": record.application_id, "meeting_link": record.meeting_link,
                                    "available_types": sorted(kinds - used)})
                if len(sources) == 30:
                    break
        return {"items": sorted(items, key=lambda item: item["event"].start), "sources": sources}

    def brief(self, application_id):
        self.guard()
        with self.apps._db() as db:
            row, _ = self.apps._application(db, application_id)
            job, _ = self.apps._job(row)
        if not job:
            raise TemplateError(404, "The application job is unavailable.")
        details = job.details
        profile = self.apps.profiles.get_profile(include_evidence=True)
        facts = self.apps.knowledge.resume_facts(profile, _FIELDS) if profile else []
        description = details.description or ""
        requirements = listing_requirements(details).requirements
        focus = " ".join([details.title or "", *(requirements.required_skills or []), *requirements.preferred_skills])
        terms = set(re.findall(r"[\w+#.-]{3,}", (focus + " " + description).casefold()))
        ranked = sorted(((len(terms.intersection(re.findall(r"[\w+#.-]{3,}", fact["text"].casefold()))), fact)
                         for fact in facts if fact["category"] != "summary"), key=lambda pair: -pair[0])
        employers = self.apps.workspace.jobs.employers()
        employer = next((item for item in employers if details.company and item.name.casefold() == details.company.casefold()), None)
        return {"role": details.title, "employer": details.company, "description": description[:5000],
                "industries": employer.industries if employer else [], "posting": details.posting_url,
                "evidence": [fact for score, fact in ranked if score][:6],
                "prompts": ["Prepare an example of work relevant to the role.", "Identify questions about the team and interview format."]}

    def _approval(self, row, state, action, account):
        return sha256(f"{row['id']}:{row['version']}:{action}:{account}:{state.model_dump_json()}".encode()).hexdigest()

    def _eligible(self, row, state, action, account):
        if row["status"] in {"dispatching", "uncertain", "cancelled"}:
            raise TemplateError(409, "Resolve the previous calendar action first.")
        if state.published and state.published.account != account:
            raise TemplateError(409, "Reconnect the calendar used for this event.")
        if action == "cancel" and not state.published:
            raise TemplateError(409, "Only a previously scheduled event can be cancelled.")
        if action == "save" and state.event.end <= datetime.now(UTC):
            raise TemplateError(409, "This time window has already ended.")

    async def _access(self, client):
        self.guard()
        grant = self.oauth.connection()
        if not grant or not grant.refresh_token or not grant.account:
            raise TemplateError(409, "Connect Google Calendar first.")
        for mail in (self.gmail.connection(), self.sender.connection()):
            if mail and mail.client_id == grant.client_id:
                raise TemplateError(409, "Use a Calendar OAuth client separate from Gmail.")
        headers, refresh = await self.oauth._token(client, grant, grant_type="refresh_token", refresh_token=grant.refresh_token)
        if refresh:
            grant.refresh_token = refresh
            self.oauth._save(grant)
        return grant, headers

    async def _conflicts(self, client, headers, state, event_id):
        event = state.event
        params = {"timeMin": event.start.isoformat(), "timeMax": event.end.isoformat(), "singleEvents": "true",
                  "fields": "nextPageToken,items(id,status,transparency)", "maxResults": 100}
        count = 0
        for _ in range(8):
            result = await self.oauth._request(client, "GET", EVENTS, headers=headers, params=params)
            if not isinstance(result, dict) or not isinstance(result.get("items", []), list):
                raise TemplateError(502, "Calendar availability could not be verified.")
            count += sum(item.get("status") != "cancelled" and item.get("transparency") != "transparent"
                         and not (state.published and item.get("id") == event_id) for item in result.get("items", []))
            if not result.get("nextPageToken"):
                return count
            if not isinstance(result["nextPageToken"], str) or len(result["nextPageToken"]) > 4096:
                break
            params["pageToken"] = result["nextPageToken"]
        raise TemplateError(503, "Calendar availability could not be checked completely.")

    async def preview(self, identifier, command):
        async with self.oauth._lock, self.oauth._client() as client:
            grant, headers = await self._access(client)
            with self.apps._db() as db:
                row, state = self._load(db, identifier, command.expected_version)
                self._eligible(row, state, command.action, grant.account)
                approval = self._approval(row, state, command.action, grant.account)
            conflicts = await self._conflicts(client, headers, state, UUID(str(identifier)).hex) if command.action == "save" else 0
            return {"approval": approval, "conflicts": conflicts, "calendar": grant.address,
                    "action": command.action, "event": state.published.event if command.action == "cancel" else state.event}

    async def apply(self, identifier, command):
        event_id = UUID(str(identifier)).hex
        url = EVENTS + "/" + event_id
        async with self.oauth._lock, self.oauth._client() as client:
            grant, headers = await self._access(client)
            with self.apps._db() as db:
                row, state = self._load(db, identifier, command.expected_version)
                self._eligible(row, state, command.action, grant.account)
                approval = self._approval(row, state, command.action, grant.account)
            if approval != command.approval:
                raise TemplateError(409, "Review the current calendar preview first.")
            if state.published:
                remote = await self.oauth._request(client, "GET", url, headers=headers,
                    params={"fields": "id,etag,status,attendees,attendeesOmitted,extendedProperties,eventType,recurrence"})
                if (not remote or _etag(remote) != state.published.etag or _marker(remote) != state.published.marker
                        or remote.get("status") == "cancelled" or remote.get("attendees") or remote.get("attendeesOmitted")
                        or remote.get("recurrence") or remote.get("eventType", "default") != "default"):
                    raise TemplateError(409, "The calendar event changed externally. Review it in Google Calendar.")
                headers["If-Match"] = state.published.etag
            if command.action == "save" and await self._conflicts(client, {"Authorization": headers["Authorization"]}, state, event_id):
                raise TemplateError(409, "This event overlaps a busy time on your primary calendar.")
            method = "DELETE" if command.action == "cancel" else "PATCH" if state.published else "POST"
            payload = {} if method == "DELETE" else {"json": _body(state.event, approval)}
            if method == "POST":
                payload["json"]["id"] = event_id
            with self.apps._db(write=True) as db:
                self.guard()
                row, current = self._load(db, identifier, command.expected_version)
                self._eligible(row, current, command.action, grant.account)
                if self._approval(row, current, command.action, grant.account) != approval:
                    raise TemplateError(409, "The calendar preview changed.")
                state.attempt = Attempt(action=command.action, account=grant.account, marker=approval)
                self._write(db, row, state, "dispatching")
            status, remote = "uncertain", None
            try:
                self.guard()
                async with client.stream(method, EVENTS if method == "POST" else url, headers=headers,
                                         params={"sendUpdates": "none"}, **payload) as response:
                    if method == "DELETE" and response.status_code == 204:
                        status = "cancelled"
                    elif response.is_success:
                        remote = await read_json(response, 65536)
                        if _matches(remote, event_id, state.event, approval):
                            status = "scheduled"
                    elif response.status_code in {400, 401, 403, 412, 429}:
                        status = "draft"
            except (httpx.HTTPError, ValueError, TypeError, AttributeError, TemplateError):
                pass
            finally:
                self._finish(row, state, status, remote)
        return self.detail(identifier)

    def _finish(self, row, state, status, remote):
        if status == "scheduled":
            state.published = Published(account=state.attempt.account, etag=_etag(remote),
                                        event=state.event, marker=state.attempt.marker)
        if status == "cancelled":
            state.published = None
        if status != "uncertain":
            state.attempt = None
        with self.apps._db(write=True) as db:
            current, _ = self._load(db, row["id"], row["version"])
            self._write(db, current, state, status, revision=row["version"] + 1 if status != "uncertain" else None,
                        fingerprint=row["id"] if status == "cancelled" else None)
        self.oauth._audit(status)

    async def reconcile(self, identifier, expected):
        event_id = UUID(str(identifier)).hex
        async with self.oauth._lock, self.oauth._client() as client:
            self.guard()
            with self.apps._db() as db:
                row, state = self._load(db, identifier, expected)
                if row["status"] != "uncertain" or not state.attempt:
                    raise TemplateError(409, "This calendar action does not need reconciliation.")
            grant, headers = await self._access(client)
            if grant.account != state.attempt.account:
                raise TemplateError(409, "Reconnect the calendar used for this action.")
            remote = await self.oauth._request(client, "GET", EVENTS + "/" + event_id, headers=headers)
            if state.attempt.action == "cancel" and (remote is None or remote.get("status") == "cancelled"):
                self._finish(row, state, "cancelled", remote)
            elif state.attempt.action == "save" and _matches(remote, event_id, state.event, state.attempt.marker):
                self._finish(row, state, "scheduled", remote)
        return self.detail(identifier)


def calendar_router(service, authorize):
    router = APIRouter(prefix="/api/communications", dependencies=[Depends(authorize)])

    @router.get("/calendar")
    def calendar():
        connection = service.oauth.connection()
        return {"configured": bool(connection), "connected": bool(connection and connection.refresh_token),
                "account": connection.address if connection and connection.refresh_token else None}

    @router.put("/calendar")
    async def configure(settings: ClientSettings):
        service.guard()
        if any(item and item.client_id == settings.client_id for item in (service.gmail.connection(), service.sender.connection())):
            raise TemplateError(409, "Configure a separate Calendar OAuth client.")
        await service.oauth.configure(settings)
        return calendar()

    @router.post("/calendar/authorize")
    async def start_oauth():
        service.guard()
        return await service.oauth.start()

    @router.delete("/calendar")
    async def disconnect():
        await service.oauth.disconnect()
        return calendar()

    @router.get("/interviews")
    def dashboard():
        return service.dashboard()

    @router.get("/interviews/brief/{application_id}")
    def brief(application_id: UUID):
        return service.brief(application_id)

    @router.post("/interviews", status_code=201)
    def create(command: Start):
        return service.create(command)

    @router.put("/interviews/{identifier}")
    def edit(identifier: UUID, command: Edit):
        return service.edit(identifier, command)

    @router.post("/interviews/{identifier}/preview")
    async def preview(identifier: UUID, command: Preview):
        return await service.preview(identifier, command)

    @router.post("/interviews/{identifier}/apply")
    async def apply(identifier: UUID, command: Apply):
        return await service.apply(identifier, command)

    @router.post("/interviews/{identifier}/reconcile")
    async def reconcile(identifier: UUID, command: VersionGuard):
        return await service.reconcile(identifier, command.expected_version)

    @router.post("/interviews/{identifier}/discard")
    def discard(identifier: UUID, command: VersionGuard):
        return service.discard(identifier, command.expected_version)

    return router
