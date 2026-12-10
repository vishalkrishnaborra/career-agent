"""Local Gmail connection and recruitment synchronization."""

import asyncio
import base64
import logging
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from pydantic import Field, SecretStr

from backend.provider_http import read_json
from backend.job_sources import _retry_seconds
from backend.recruitment import analyze_mail
from backend.external_tracking import TrackingData
from backend.resume_templates import TemplateError, TemplateModel

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
CALLBACK = "http://127.0.0.1:8000/api/communications/gmail/callback"
SEND_CALLBACK = CALLBACK.replace("/callback", "/send/callback")
SEND_SCOPE = "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/gmail.send"
CALENDAR_SCOPE = "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/calendar.events.owned"
CALENDAR_CALLBACK = CALLBACK.replace("/gmail/callback", "/calendar/callback")
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
BATCH = 24
_SEARCH = "newer_than:90d -in:sent -in:drafts {application interview assessment recruiter recruiting offer hiring internship}"


class ClientSettings(TemplateModel):
    client_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+\.apps\.googleusercontent\.com$", max_length=255)
    client_secret: SecretStr


class Connection(TemplateModel):
    client_id: str
    client_secret: str
    refresh_token: str | None = None
    account: str | None = None
    history_id: str | None = None
    baseline: str | None = None
    page: str | None = None
    address: str | None = None
    synced_at: str | None = None


class Review(TemplateModel):
    application_id: UUID | None = None


class MailRecord(TemplateModel):
    kind: str
    subject: str
    received: str
    candidates: list[str]
    application_id: str | None
    dates: list[dict]
    action: str | None
    decision: str
    meeting_link: str | None = None


class _ExpiredPage(Exception):
    pass


class GoogleCooldown(TemplateError):
    def __init__(self, retry_after, fallback=60):
        self.retry_after = _retry_seconds(retry_after) if retry_after else fallback
        super().__init__(503, "Google rate-limited the request. Try again later.")


class _OAuthLogFilter(logging.Filter):
    def filter(self, record):
        return not any(path in record.getMessage() for path in ("/api/communications/gmail/callback",
                                                               "/api/communications/gmail/send/callback",
                                                               "/api/communications/calendar/callback"))


class GmailAgent:
    def __init__(self, applications, stopped, *, transport=None, sending=False, calendar=False):
        self.apps, self.stopped, self.transport = applications, stopped, transport
        self.sending = sending
        self._table = "gmail_send_connection" if sending else "gmail_connection"
        self._binding = "gmail_send" if sending else "gmail"
        self._scope, self._callback = (SEND_SCOPE, SEND_CALLBACK) if sending else (SCOPE, CALLBACK)
        self.calendar = calendar
        if calendar:
            self._table, self._binding = "calendar_connection", "calendar"
            self._scope, self._callback = CALENDAR_SCOPE, CALENDAR_CALLBACK
        self._lock = asyncio.Lock()
        self._flow = None

    def connection(self):
        with self.apps._db() as db:
            row = db.execute(f"SELECT data FROM {self._table} WHERE singleton=1").fetchone()
            return self.apps._open(db, self._binding, "connection", 1, row["data"], Connection) if row else None

    def _save(self, connection):
        with self.apps._db(write=True) as db:
            data = self.apps._seal(db, self._binding, "connection", 1, connection)
            db.execute(f"INSERT OR REPLACE INTO {self._table} VALUES (1, ?)", (data,))

    def _audit(self, event, count=0):
        if self.sending:
            event = "send_" + event
        if self.calendar:
            event = "calendar_" + event
        with self.apps._db(write=True) as db:
            db.execute("INSERT INTO gmail_audit(at,event,count) VALUES (?,?,?)",
                       (datetime.now(UTC).isoformat(), event, count))
            db.execute("DELETE FROM gmail_audit WHERE id <= (SELECT max(id)-200 FROM gmail_audit)")

    async def configure(self, settings):
        secret = settings.client_secret.get_secret_value()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{8,255}", secret):
            raise TemplateError(422, "Enter a valid OAuth client secret.")
        async with self._lock:
            current = self.connection()
            if current and current.refresh_token:
                raise TemplateError(409, "Disconnect the current Google grant before changing the OAuth client.")
            self._flow = None
            self._save(Connection(client_id=settings.client_id, client_secret=secret))
            self._audit("configured")

    async def start(self):
        async with self._lock:
            connection = self.connection()
            if not connection or connection.refresh_token:
                raise TemplateError(409, "Configure a disconnected Google OAuth client first.")
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            self._flow = (state, verifier, time.monotonic() + 600)
            challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
            return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": connection.client_id, "redirect_uri": self._callback, "response_type": "code",
                "scope": self._scope, "access_type": "offline", "prompt": "consent", "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256", "include_granted_scopes": "false",
            })}

    def _client(self):
        return httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False, timeout=10)

    async def _request(self, client, method, url, *, continuation=False, **kwargs):
        if self.stopped():
            raise TemplateError(409, "Emergency stop is engaged.")
        try:
            async with client.stream(method, url, **kwargs) as response:
                if response.status_code == 400 and continuation:
                    raise _ExpiredPage
                if response.status_code == 404 and method == "GET":
                    return None
                if response.status_code == 429 or response.status_code == 403 and response.headers.get("Retry-After"):
                    raise GoogleCooldown(response.headers.get("Retry-After"))
                if response.status_code == 403:
                    failure = await read_json(response, 32768)
                    error = failure.get("error") if isinstance(failure, dict) else None
                    entries = error.get("errors") if isinstance(error, dict) else None
                    reasons = {item.get("reason") for item in entries if isinstance(item, dict)
                               and isinstance(item.get("reason"), str)} if isinstance(entries, list) else set()
                    if reasons & {"dailyLimitExceeded", "quotaExceeded"}:
                        at = datetime.now(UTC)
                        tomorrow = at.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                        raise GoogleCooldown(None, (tomorrow - at).total_seconds())
                    if reasons & {"rateLimitExceeded", "userRateLimitExceeded"}:
                        raise GoogleCooldown(None, 900)
                    raise TemplateError(503, "Google denied or rate-limited the request. Check access or try later.")
                if not response.is_success:
                    raise TemplateError(409 if response.status_code in (400, 401) else 502,
                                        "Google rejected the request. Check the connection before retrying.")
                payload = await read_json(response, 2_097_152)
                if not isinstance(payload, dict):
                    raise TemplateError(502, "Google returned an unsupported response.")
                return payload
        except httpx.HTTPError:
            raise TemplateError(503, "Google could not be reached securely.") from None

    async def _token(self, client, connection, **grant):
        reply = await self._request(client, "POST", TOKEN_URL, data={
            "client_id": connection.client_id, "client_secret": connection.client_secret, **grant,
        })
        access = reply.get("access_token")
        scopes = reply.get("scope")
        granted = {part if part != "email" else "https://www.googleapis.com/auth/userinfo.email"
                   for part in scopes.split()} if isinstance(scopes, str) else set()
        refresh = reply.get("refresh_token")
        if (not isinstance(access, str) or not re.fullmatch(r"[!-~]{10,8192}", access)
                or str(reply.get("token_type", "")).casefold() != "bearer"
                or (granted != set(self._scope.split()) and (scopes is not None or grant["grant_type"] == "authorization_code"))
                or (refresh is not None and (not isinstance(refresh, str) or not re.fullmatch(r"[!-~]{10,8192}", refresh)))):
            raise TemplateError(409, "Google did not grant exactly the requested OAuth access.")
        return {"Authorization": "Bearer " + access}, refresh

    async def finish(self, state, code, *, expected_mailbox=None):
        async with self._lock:
            flow = self._flow
            if not flow or flow[2] <= time.monotonic() or not secrets.compare_digest(state.encode(), flow[0].encode()):
                raise TemplateError(409, "Authorization expired. Start again in FRIDAY.")
            self._flow = None
            if not code or len(code) > 4096:
                raise TemplateError(409, "Google authorization was cancelled or denied.")
            connection = self.connection()
            async with self._client() as client:
                headers, refresh = await self._token(client, connection, grant_type="authorization_code", code=code,
                                                     code_verifier=flow[1], redirect_uri=self._callback)
                profile = await self._request(client, "GET", USERINFO if self.sending or self.calendar else GMAIL + "/profile", headers=headers)
            profile = profile or {}
            email = profile.get("email" if self.sending or self.calendar else "emailAddress")
            if not refresh or not isinstance(email, str) or not email or len(email) > 320:
                raise TemplateError(409, "Google did not return a durable Gmail grant.")
            connection.refresh_token = refresh
            connection.account = sha256(email.casefold().encode()).hexdigest()
            if self.sending:
                if profile.get("email_verified") is not True or connection.account != expected_mailbox:
                    raise TemplateError(409, "Authorize sending for the same verified mailbox used for reading.")
                connection.address = email
            if self.calendar:
                if profile.get("email_verified") is not True or not isinstance(profile.get("sub"), str) or not profile["sub"]:
                    raise TemplateError(409, "Google did not verify the calendar account.")
                connection.account = sha256(profile["sub"].encode()).hexdigest()
                connection.address = email
            self._save(connection)
            self._audit("connected")

    async def disconnect(self):
        async with self._lock:
            self._flow = None
            connection = self.connection()
            if connection:
                self._save(Connection(client_id=connection.client_id, client_secret=connection.client_secret))
                self._audit("disconnected")

    def status(self):
        connection = self.connection()
        with self.apps._db() as db:
            audit = [dict(row) for row in db.execute("SELECT at,event,count FROM gmail_audit ORDER BY id DESC LIMIT 15")]
        return {"configured": bool(connection), "connected": bool(connection and connection.refresh_token),
                "syncing": self._lock.locked(), "audit": audit}

    def recruitment_summary(self):
        with self.apps._db() as db:
            counts = dict(db.execute("SELECT decision,count(*) FROM recruitment_mail WHERE data IS NOT NULL GROUP BY decision").fetchall())
        return {"pending": counts.get("pending", 0),
                "matched": counts.get("confirmed", 0) + counts.get("automatic", 0)}

    def _applications(self):
        with self.apps._db() as db:
            rows = list(db.execute("""SELECT a.id,a.job_id,a.created,e.status,e.receipt,e.updated,x.revision,x.data
                FROM applications a LEFT JOIN application_executions e ON a.id=e.application_id
                LEFT JOIN external_applications x ON x.application_id=a.id"""))
            references = {row["id"]: self.apps._open(db, "external", row["id"], row["revision"], row["data"],
                                                    TrackingData).reference for row in rows if row["data"]}
        candidates = []
        for row in rows:
            job, _ = self.apps._job(row)
            if job:
                candidates.append({"id": row["id"], "title": job.details.title, "company": job.details.company,
                                   "link": job.details.posting_url or job.details.application_url, "created": row["created"],
                                   "submitted": row["updated"] if row["status"] == "submitted" else None,
                                   "receipt": row["receipt"] or references.get(row["id"])})
        return candidates

    def _record(self, identifier, report, *, message=None, account=None):
        with self.apps._db(write=True) as db:
            if report:
                data = self.apps._seal(db, "recruitment", identifier, 1, MailRecord(**report))
                db.execute("INSERT OR IGNORE INTO recruitment_mail VALUES (?,?,?,?,?,?)", (
                    identifier, report["received"], report["application_id"], report["kind"], report["decision"], data))
            else:
                db.execute("INSERT OR IGNORE INTO recruitment_mail(id) VALUES (?)", (identifier,))
            if message and account and not set(message.get("labelIds", [])) & {"SENT", "DRAFT", "SPAM", "TRASH"}:
                refs = " ".join(header["value"][:4096] for header in (message.get("payload") or {}).get("headers", [])[:100]
                                if header.get("name", "").casefold() in {"in-reply-to", "references"}
                                and isinstance(header.get("value"), str))
                keys = [sha256(f"{account}:{ref}".encode()).hexdigest()
                        for ref in sorted(set(re.findall(r"<([a-f0-9]{32}@friday\.invalid)>", refs)))][:30]
                if keys:
                    placeholders = ",".join("?" for _ in keys)
                    matches = db.execute(f"SELECT DISTINCT application_id FROM outreach_messages WHERE reply_key IN ({placeholders})", keys).fetchall()
                    db.executemany("UPDATE outreach_conversations SET reply_at=COALESCE(reply_at,?) WHERE application_id=?",
                                   [(datetime.now(UTC).isoformat(), row["application_id"]) for row in matches])
                    if len(matches) == 1:
                        try:
                            received = datetime.fromtimestamp(int(message["internalDate"]) / 1000, UTC).isoformat()
                        except (KeyError, ValueError, TypeError, OverflowError, OSError):
                            received = None
                        if received:
                            db.execute("INSERT OR IGNORE INTO recruitment_replies VALUES (?,?,?)",
                                       (identifier, matches[0]["application_id"], received))

    async def sync(self, *, guard=lambda: None):
        if self._lock.locked():
            raise TemplateError(409, "A Gmail operation is already running.")
        async with self._lock:
            guard()
            connection = self.connection()
            if not connection or not connection.refresh_token:
                raise TemplateError(409, "Connect Gmail before synchronizing.")
            connection.synced_at = None
            self._save(connection)
            processed = found = 0
            try:
                async with asyncio.timeout(60), self._client() as client:
                    headers, refresh = await self._token(client, connection, grant_type="refresh_token",
                                                         refresh_token=connection.refresh_token)
                    if refresh and refresh != connection.refresh_token:
                        connection.refresh_token = refresh
                        self._save(connection)

                    async def get(path, params=None):
                        guard()
                        return await self._request(client, "GET", GMAIL + path, headers=headers, params=params,
                                                   continuation=bool(params and params.get("pageToken")))

                    async def page():
                        params = {"maxResults": 20}
                        if connection.page:
                            params["pageToken"] = connection.page
                        if connection.history_id:
                            return await get("/history", {**params, "startHistoryId": connection.history_id,
                                                          "historyTypes": "messageAdded"})
                        if not connection.baseline:
                            profile = await get("/profile") or {}
                            connection.baseline = _history_id(profile.get("historyId"))
                            self._save(connection)
                        return await get("/messages", {**params, "q": _SEARCH})

                    try:
                        listing = await page()
                    except _ExpiredPage:
                        self._audit("page_expired")
                        connection.page = None
                        self._save(connection)
                        listing = await page()
                    if listing is None and connection.history_id:
                        self._audit("history_expired")
                        connection.history_id = connection.baseline = connection.page = None
                        self._save(connection)
                        listing = await page()
                    if listing is None:
                        raise TemplateError(502, "Gmail listings are unavailable.")
                    if connection.history_id:
                        messages = [entry["message"] for item in listing.get("history", [])
                                    for entry in item.get("messagesAdded", [])]
                    else:
                        messages = listing.get("messages", [])
                    if any(not isinstance(m.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", m["id"])
                           for m in messages):
                        raise TemplateError(502, "Gmail returned invalid message identifiers.")
                    candidates = self._applications()
                    remaining = False
                    for message_id in dict.fromkeys(m["id"] for m in messages):
                        identifier = sha256(f"{connection.account}:{message_id}".encode()).hexdigest()
                        with self.apps._db() as db:
                            seen = db.execute("SELECT 1 FROM recruitment_mail WHERE id=?", (identifier,)).fetchone()
                        if seen:
                            continue
                        if processed == BATCH:
                            remaining = True
                            break
                        message = await get("/messages/" + message_id, {"format": "full"})
                        guard()
                        if self.stopped():
                            raise TemplateError(409, "Emergency stop is engaged.")
                        report = analyze_mail(message, candidates) if message else None
                        self._record(identifier, report, message=message, account=connection.account)
                        processed += 1
                        found += bool(report)
                    next_page = listing.get("nextPageToken")
                    if next_page is not None and (not isinstance(next_page, str) or len(next_page) > 4096):
                        raise TemplateError(502, "Gmail returned an invalid continuation.")
                    if not remaining:
                        guard()
                        connection.page = next_page
                        if not next_page:
                            if connection.history_id:
                                connection.synced_at = datetime.now(UTC).isoformat()
                            connection.history_id = (_history_id(listing.get("historyId")) if connection.history_id
                                                     else connection.baseline)
                            connection.baseline = None
                        self._save(connection)
                    self._audit("synchronized", found)
                    return {"processed": processed, "recruitment": found, "more": remaining or bool(next_page)}
            except TimeoutError:
                self._audit("sync_interrupted", found)
                raise TemplateError(503, "Gmail synchronization timed out. Saved results will be reused.") from None
            except (TypeError, KeyError, AttributeError):
                self._audit("sync_interrupted", found)
                raise TemplateError(502, "Gmail returned an unsupported response.") from None
            except TemplateError:
                self._audit("sync_interrupted", found)
                raise

    def queue(self, offset):
        with self.apps._db() as db:
            rows = list(db.execute("""SELECT id,data FROM recruitment_mail WHERE data IS NOT NULL
                ORDER BY decision <> 'pending',received DESC,id LIMIT 21 OFFSET ?""", (offset,)))
            items = [{"id": row["id"], **self.apps._open(db, "recruitment", row["id"], 1, row["data"], MailRecord).model_dump()}
                     for row in rows[:20]]
        return {"items": items, "more": len(rows) > 20}

    def review(self, identifier, decision):
        with self.apps._db(write=True) as db:
            row = db.execute("SELECT data,decision FROM recruitment_mail WHERE id=?", (identifier,)).fetchone()
            if not row or row["decision"] != "pending":
                raise TemplateError(409, "This email no longer needs review.")
            record = self.apps._open(db, "recruitment", identifier, 1, row["data"], MailRecord)
            if decision.application_id:
                self.apps._application(db, decision.application_id)
            record.application_id = str(decision.application_id) if decision.application_id else None
            record.decision = "confirmed" if record.application_id else "dismissed"
            data = self.apps._seal(db, "recruitment", identifier, 1, record)
            db.execute("UPDATE recruitment_mail SET application_id=?,decision=?,data=? WHERE id=?",
                       (record.application_id, record.decision, data, identifier))
        self._audit("reviewed")


def _history_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,32}", value):
        raise TemplateError(502, "Gmail returned an invalid synchronization cursor.")
    return value


def gmail_router(agent, authorize, outreach=None, calendar=None):
    router = APIRouter(prefix="/api/communications")
    private = APIRouter(dependencies=[Depends(authorize)])
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _OAuthLogFilter) for item in logger.filters):
        logger.addFilter(_OAuthLogFilter())

    async def complete(request, target, **options):
        product = "Google Calendar" if target.calendar else "Gmail"
        try:
            values = request.query_params
            if any(len(values.getlist(key)) > 1 for key in ("state", "code", "error")):
                raise TemplateError(409, "Invalid authorization response.")
            await target.finish(values.get("state", ""), "" if "error" in values else values.get("code", ""), **options)
        except TemplateError as error:
            return PlainTextResponse(f"{product} authorization did not finish. Return to FRIDAY to retry.",
                                     status_code=error.status, headers={"Referrer-Policy": "no-referrer"})
        return PlainTextResponse(f"{product} is connected. Close this tab and refresh connection status in FRIDAY.",
                                 headers={"Referrer-Policy": "no-referrer"})

    @router.get("/gmail/callback")
    async def callback(request: Request):
        return await complete(request, agent)

    if outreach:
        @router.get("/gmail/send/callback")
        async def send_callback(request: Request):
            async with agent._lock:
                read = agent.connection()
                send = outreach.sender.connection()
                return await complete(request, outreach.sender,
                                      expected_mailbox=read.account if read and read.refresh_token and send
                                      and read.client_id != send.client_id else None)

    if calendar:
        @router.get("/calendar/callback")
        async def calendar_callback(request: Request):
            return await complete(request, calendar.oauth)

    @private.get("/gmail")
    def status():
        return agent.status()

    @private.put("/gmail")
    async def configure(settings: ClientSettings):
        await agent.configure(settings)
        return agent.status()

    @private.post("/gmail/authorize")
    async def start():
        return await agent.start()

    @private.delete("/gmail")
    async def disconnect():
        await agent.disconnect()
        return agent.status()

    @private.post("/gmail/sync")
    async def sync():
        return await agent.sync()

    @private.get("/review")
    def queue(offset: int = 0):
        if not 0 <= offset <= 100_000:
            raise TemplateError(422, "Invalid review offset.")
        return agent.queue(offset)

    @private.put("/review/{identifier}")
    def review(identifier: str, decision: Review):
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise TemplateError(422, "Invalid recruitment record.")
        agent.review(identifier, decision)
        return {"saved": True}

    router.include_router(private)
    return router
