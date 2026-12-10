"""Versioned recruiter messages, follow-up reminders, and approved delivery."""

import asyncio
import base64
import re
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import Field, field_validator

from fastapi import APIRouter, Depends

from backend.gmail import ClientSettings, GMAIL, GmailAgent, MailRecord
from backend.learning import Scope as LearningScope
from backend.provider_http import read_json
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard

_EMAIL = re.compile(r"[A-Za-z0-9_+.!#$%&'*=/^\x60{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_FACTS = {"experience": ("title", "accomplishments"), "project": ("summary", "technologies"),
          "skill": ("name",), "achievement": ("details",)}


def now():
    return datetime.now(UTC)


def valid_email(value):
    return bool(_EMAIL.fullmatch(value) and len(value) <= 254)


def _one_line(value):
    return " ".join(value.split())


class DraftRequest(TemplateModel):
    application_id: UUID
    channel: Literal["gmail", "linkedin"]
    kind: Literal["outreach", "follow_up"]
    recipient: str = Field(min_length=1, max_length=254)
    name: str = Field(default="", max_length=100)
    evidence_id: str | None = Field(default=None, max_length=80)

    @field_validator("recipient", "name")
    @classmethod
    def clean(cls, value):
        if any(not char.isprintable() for char in value):
            raise ValueError("Use printable text.")
        return _one_line(value)


class DraftEdit(VersionGuard):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=3000)

    @field_validator("subject")
    @classmethod
    def subject_header(cls, value):
        if not value.strip() or any(not char.isprintable() for char in value):
            raise ValueError("Enter a single readable subject line.")
        return value.strip()

    @field_validator("body")
    @classmethod
    def plain_text(cls, value):
        if not value.strip() or any(not char.isprintable() and char not in "\n\t" for char in value):
            raise ValueError("Enter readable plain text.")
        return value.strip()


class Message(TemplateModel):
    channel: Literal["gmail", "linkedin"]
    recipient: str
    subject: str
    body: str
    fact: str | None = None
    evidence_id: str | None = None
    role: str
    employer: str


class ConversationSettings(TemplateModel):
    interval_days: int = Field(strict=True, ge=1, le=90)
    closed: bool
    snooze_days: int = Field(default=0, strict=True, ge=0, le=90)


class Approval(TemplateModel):
    account: str | None
    address: str | None
    fingerprint: str


class ApprovalRequest(VersionGuard):
    confirmed: Literal[True]
    sender: str | None = Field(default=None, max_length=254)


class Receipt(TemplateModel):
    account: str
    gmail_id: str | None = None


class Outreach:
    def __init__(self, gmail, policy_state):
        self.gmail, self.apps, self.policy_state = gmail, gmail.apps, policy_state
        self.sender = GmailAgent(gmail.apps, gmail.stopped, sending=True)
        self.lock = asyncio.Lock()

    def recover(self):
        with self.apps._db(write=True) as db:
            count = db.execute("UPDATE outreach_messages SET status='uncertain' WHERE status='dispatching'").rowcount
        if count:
            self.sender._audit("recovered", count)

    def guard(self):
        settings, stopped = self.policy_state()
        if stopped or not settings.allow_workspace_reads:
            raise TemplateError(409, "Supervisor controls currently block this communication action.")

    def _mailbox(self):
        read, send = self.gmail.connection(), self.sender.connection()
        if (not read or not read.refresh_token or not send or not send.refresh_token or read.account != send.account
                or read.client_id == send.client_id):
            raise TemplateError(409, "Connect separate Gmail clients for reading and sending in the same mailbox.")
        return read, send

    def _context(self, db, application_id):
        row, _ = self.apps._application(db, application_id)
        job, _ = self.apps._job(row)
        if not job or not job.details.title or not job.details.company:
            raise TemplateError(409, "This application needs a saved employer and role.")
        execution = db.execute("SELECT status,updated FROM application_executions WHERE application_id=?", (str(application_id),)).fetchone()
        return job.details, execution["updated"] if execution and execution["status"] == "submitted" else None

    def available_facts(self):
        profile = self.apps.profiles.get_profile(include_evidence=True)
        if not profile:
            return []
        return [row for row in self.apps.knowledge.resume_facts(profile, _FACTS)
                if row["category"] != "summary" and len(_one_line(row["text"])) <= 220]

    def _state(self, db, identifier, expected=None):
        row = db.execute("SELECT * FROM outreach_messages WHERE id=?", (str(identifier),)).fetchone()
        if not row:
            raise TemplateError(404, "Outreach message not found.")
        if expected is not None and row["version"] != expected:
            raise TemplateError(409, "Open the current message revision.")
        version = db.execute("SELECT data FROM outreach_versions WHERE id=? AND version=?", (row["id"], row["version"])).fetchone()
        return row, self.apps._open(db, "outreach", row["id"], row["version"], version["data"], Message)

    def _write(self, db, identifier, version, message):
        data = self.apps._seal(db, "outreach", identifier, version, message)
        db.execute("INSERT INTO outreach_versions VALUES (?,?,?,?)", (identifier, version, now().isoformat(), data))

    def _conversation(self, db, identifier, submitted):
        row = db.execute("SELECT * FROM outreach_conversations WHERE application_id=?", (identifier,)).fetchone()
        linked = db.execute("""SELECT 1 FROM (
            SELECT application_id,kind FROM recruitment_mail
            UNION ALL SELECT application_id,kind FROM external_application_events
        ) WHERE application_id=? AND kind IN ('offer','rejected','interview','assessment') LIMIT 1""", (identifier,)).fetchone()
        reason = ("Conversation closed" if row and row["closed"] else "Reply received" if row and row["reply_at"] else
                  "Recruitment update received" if linked else None)
        if not reason:
            pending = db.execute("""SELECT id,data FROM recruitment_mail WHERE decision='pending'
                AND kind IN ('offer','rejected','interview','assessment')""")
            for item in pending:
                incoming = self.apps._open(db, "recruitment", item["id"], 1, item["data"], MailRecord)
                if identifier in incoming.candidates:
                    reason = "Review the possible recruitment update"
                    break
        last = db.execute("""SELECT MAX(updated) FROM outreach_messages WHERE application_id=?
                            AND status IN ('sent','manual_sent')""", (identifier,)).fetchone()[0]
        interval = row["interval_days"] if row else 7
        anchor = max(filter(None, (last, submitted)), default=None)
        due = (datetime.fromisoformat(anchor) + timedelta(days=interval)).isoformat() if anchor else None
        snoozed = row["snoozed_until"] if row else None
        due = max(filter(None, (snoozed, due)), default=None) if due else None
        if db.execute("""SELECT 1 FROM outreach_messages WHERE application_id=? AND
                      status IN ('dispatching','uncertain') LIMIT 1""", (identifier,)).fetchone():
            reason = reason or "Resolve the previous delivery first"
        pending_draft = db.execute("SELECT 1 FROM outreach_messages WHERE application_id=? AND status IN ('draft','approved') LIMIT 1",
                                   (identifier,)).fetchone()
        return {"interval_days": interval, "closed": bool(row and row["closed"]), "snoozed_until": snoozed,
                "reason": reason, "due_at": due if not reason else None,
                "reminder_due": bool(not reason and not pending_draft and due and due <= now().isoformat())}

    def settings(self, identifier, command):
        self.guard()
        with self.apps._db(write=True) as db:
            self._context(db, identifier)
            snoozed = (now() + timedelta(days=command.snooze_days)).isoformat() if command.snooze_days else None
            db.execute("""INSERT INTO outreach_conversations(application_id,interval_days,closed,snoozed_until)
                        VALUES (?,?,?,?) ON CONFLICT(application_id) DO UPDATE SET interval_days=excluded.interval_days,
                        closed=excluded.closed,snoozed_until=excluded.snoozed_until""",
                       (str(identifier), command.interval_days, command.closed, snoozed))

    def create(self, command):
        self.guard()
        if not command.recipient or (command.channel == "gmail" and not valid_email(command.recipient)):
            raise TemplateError(422, "Enter one confirmed recipient for this channel.")
        identifier = str(uuid4())
        app_id = str(command.application_id)
        with self.apps._db(write=True) as db:
            job, submitted = self._context(db, app_id)
            state = self._conversation(db, app_id, submitted)
            if state["reason"]:
                raise TemplateError(409, state["reason"] + ".")
            if db.execute("SELECT 1 FROM outreach_messages WHERE application_id=? AND status IN ('draft','approved')",
                          (app_id,)).fetchone():
                raise TemplateError(409, "Review or discard the existing draft first.")
            prior = db.execute("""SELECT id FROM outreach_messages WHERE application_id=?
                               AND status IN ('sent','manual_sent') ORDER BY updated DESC LIMIT 1""", (app_id,)).fetchone()
            if command.kind == "outreach" and prior:
                raise TemplateError(409, "This conversation already has outreach. Use its follow-up reminder.")
            if command.kind == "follow_up":
                if not submitted and not prior:
                    raise TemplateError(409, "A follow-up requires a recorded application submission or previous outreach.")
                if not submitted:
                    _, last = self._state(db, prior["id"])
                    if last.channel != command.channel or last.recipient.casefold() != command.recipient.casefold():
                        raise TemplateError(409, "Use the previous contact and channel for this follow-up.")
                if not state["reminder_due"]:
                    raise TemplateError(409, "The follow-up is not due yet.")
            role, employer = _one_line(job.title), _one_line(job.company)
            facts = self.available_facts()
            if command.evidence_id:
                facts = [item for item in facts if item["entry_id"] == command.evidence_id]
                if not facts:
                    raise TemplateError(409, "This professional evidence is no longer confirmed.")
            terms = set(re.findall(r"[\w+#.-]{3,}", role.casefold()))
            ranked = [(len(terms & set(re.findall(r"[\w+#.-]{3,}", item["text"].casefold()))), index, item)
                      for index, item in enumerate(facts)]
            best = max(ranked, key=lambda item: (item[0], -item[1]), default=None)
            evidence = best[2] if best and (best[0] or command.evidence_id) else None
            fact = _one_line(evidence["text"]) if evidence else None
            greeting = f"Hi {command.name}," if command.name else "Hello,"
            if command.kind == "outreach":
                intro = f"I'm reaching out about the {role} role at {employer}."
            elif submitted:
                intro = f"I'm following up on my application for the {role} role at {employer}."
            else:
                intro = f"I'm following up on my earlier message about the {role} role at {employer}."
            closing = ("Would you be open to sharing the next step?" if command.channel == "linkedin" else
                       "I'd appreciate any guidance on next steps. Thank you for your time.")
            learning = getattr(self.apps, "learning", None)
            if learning:
                _, application = self.apps._application(db, app_id)
                if learning.effective("message_style", application.career_id, "communication") == "concise":
                    closing = "Thank you for your time."
            parts = [greeting, intro]
            if fact:
                if evidence["field"] in {"name", "technologies"}:
                    parts.append(f"My profile lists {fact} among my relevant skills.")
                elif evidence["field"] == "title":
                    parts.append(f"My experience includes the role of {fact}.")
                else:
                    parts.append(fact)
            parts.append(closing)
            signatures = self.apps.profiles.confirmed_application_values(("personal.full_name",), authorized=True)
            if name := signatures.get("personal.full_name"):
                parts.append(_one_line(name))
            message = Message(channel=command.channel, recipient=command.recipient,
                              subject=(f"Following up on {role}" if command.kind == "follow_up" else f"Interest in {role}")[:200],
                              body="\n\n".join(parts), fact=fact, evidence_id=evidence["entry_id"] if evidence else None,
                              role=role, employer=employer)
            db.execute("INSERT OR IGNORE INTO outreach_conversations(application_id,interval_days) VALUES (?,7)", (app_id,))
            db.execute("""INSERT INTO outreach_messages(id,application_id,kind,version,status,updated)
                          VALUES (?,?,?,1,'draft',?)""", (identifier, app_id, command.kind, now().isoformat()))
            self._write(db, identifier, 1, message)
        return self.detail(identifier)

    def detail(self, identifier):
        with self.apps._db() as db:
            row, message = self._state(db, identifier)
            versions = [{"version": r["version"], "created": r["created"],
                         **self.apps._open(db, "outreach", row["id"], r["version"], r["data"], Message).model_dump()}
                        for r in db.execute("SELECT * FROM outreach_versions WHERE id=? ORDER BY version DESC", (row["id"],))]
        return {"id": row["id"], "application_id": row["application_id"], "version": row["version"], "kind": row["kind"],
                "status": row["status"], "updated": row["updated"], **message.model_dump(), "versions": versions}

    def listing(self, identifier):
        with self.apps._db() as db:
            _, submitted = self._context(db, identifier)
            conversation = self._conversation(db, str(identifier), submitted)
            rows = [dict(r) for r in db.execute("""SELECT id,version,kind,status,updated FROM outreach_messages
                    WHERE application_id=? ORDER BY updated DESC,id""", (str(identifier),))]
        return {"conversation": conversation, "items": rows}

    def overview(self):
        with self.apps._db() as db:
            rows = list(db.execute("""SELECT c.application_id,a.job_id,e.status,e.updated FROM outreach_conversations c
                JOIN applications a ON a.id=c.application_id LEFT JOIN application_executions e ON e.application_id=a.id
                UNION
                SELECT a.id,a.job_id,e.status,e.updated FROM applications a JOIN application_executions e
                ON e.application_id=a.id AND e.status='submitted'"""))
            due = []
            for row in rows:
                state = self._conversation(db, row["application_id"], row["updated"] if row["status"] == "submitted" else None)
                if state["reminder_due"]:
                    due.append((row, state["due_at"]))
            pending = [dict(r) for r in db.execute("""SELECT id,application_id,status FROM outreach_messages
                WHERE status IN ('draft','approved') ORDER BY updated DESC LIMIT 50""")]
            pending_count = db.execute("SELECT count(*) FROM outreach_messages WHERE status IN ('draft','approved')").fetchone()[0]
        reminders = []
        for row, due_at in due[:50]:
            job, _ = self.apps._job(row)
            if job:
                reminders.append({"id": row["application_id"], "title": job.details.title, "company": job.details.company, "due_at": due_at})
        return {"due": len(due), "drafts": pending_count, "reminders": reminders, "pending": pending}

    def has_activity(self):
        with self.apps._db() as db:
            return bool(db.execute("""SELECT EXISTS(SELECT 1 FROM outreach_messages)
                OR EXISTS(SELECT 1 FROM application_executions WHERE status='submitted')""").fetchone()[0])

    def edit(self, identifier, change):
        self.guard()
        with self.apps._db(write=True) as db:
            row, message = self._state(db, identifier, change.expected_version)
            if row["status"] not in {"draft", "approved"}:
                raise TemplateError(409, "Only pending outreach can be edited.")
            version = row["version"] + 1
            amended = message.model_copy(update={"subject": change.subject, "body": change.body})
            self._write(db, row["id"], version, amended)
            db.execute("""UPDATE outreach_messages SET version=?,status='draft',approval=NULL,updated=?
                       WHERE id=?""", (version, now().isoformat(), row["id"]))
            _, application = self.apps._application(db, row["application_id"])
        learning = getattr(self.apps, "learning", None)
        before, after = len(message.body.strip()), len(amended.body.strip())
        if learning and abs(before - after) >= max(12, before / 5):
            learning.capture(LearningScope(career_id=application.career_id, task="communication", setting="message_style"),
                             "concise" if after < before else "balanced", "message_edit", f"{identifier}:{version}")
        return self.detail(identifier)

    def discard(self, identifier, expected):
        self.guard()
        with self.apps._db(write=True) as db:
            row, _ = self._state(db, identifier, expected)
            if row["status"] not in {"draft", "approved"}:
                raise TemplateError(409, "This message cannot be discarded.")
            db.execute("UPDATE outreach_messages SET status='discarded',approval=NULL,updated=? WHERE id=?",
                       (now().isoformat(), row["id"]))

    def _verify(self, db, row, message):
        self.guard()
        job, submitted = self._context(db, row["application_id"])
        if (_one_line(job.title), _one_line(job.company)) != (message.role, message.employer):
            raise TemplateError(409, "The target role or employer changed. Create a new draft.")
        if message.fact and not any(item["entry_id"] == message.evidence_id and _one_line(item["text"]) == message.fact
                                    for item in self.available_facts()):
            raise TemplateError(409, "The draft's confirmed evidence changed. Create a new draft.")
        state = self._conversation(db, row["application_id"], submitted)
        if state["reason"]:
            raise TemplateError(409, state["reason"] + ".")
        if row["kind"] == "follow_up" and (not state["due_at"] or state["due_at"] > now().isoformat()):
            raise TemplateError(409, "The follow-up is not due yet.")

    def approve(self, identifier, expected, sender):
        with self.apps._db(write=True) as db:
            row, message = self._state(db, identifier, expected)
            if row["status"] not in {"draft", "approved"}:
                raise TemplateError(409, "This message can no longer be approved.")
            self._verify(db, row, message)
            if message.channel == "gmail" and not sender:
                raise TemplateError(409, "Connect the separate Gmail send grant first.")
            approval = Approval(account=sender.account if sender and message.channel == "gmail" else None,
                                address=sender.address if sender and message.channel == "gmail" else None,
                                fingerprint=self._approval_digest(row, message))
            data = self.apps._seal(db, "outreach_approval", row["id"], expected, approval)
            db.execute("UPDATE outreach_messages SET status='approved',approval=?,updated=? WHERE id=?",
                       (data, now().isoformat(), row["id"]))
        self.sender._audit("message_approved")
        return self.detail(identifier)

    @staticmethod
    def _fingerprint(row, message):
        parts = (row["application_id"], message.channel, message.recipient, message.subject, message.body)
        normalized = tuple(_one_line(part).casefold() for part in parts)
        return sha256(repr(normalized).encode()).hexdigest()

    @staticmethod
    def _approval_digest(row, message):
        return sha256((row["application_id"] + "\n" + message.model_dump_json()).encode()).hexdigest()

    def _reserve(self, identifier, expected, account, *, address=None, manual=False):
        with self.apps._db(write=True) as db:
            row, message = self._state(db, identifier, expected)
            if row["status"] != "approved" or (message.channel == "linkedin") != manual:
                raise TemplateError(409, "Approve the current message for this channel first.")
            self._verify(db, row, message)
            claim = self.apps._open(db, "outreach_approval", row["id"], expected, row["approval"], Approval)
            if claim.account != account or claim.address != address or claim.fingerprint != self._approval_digest(row, message):
                raise TemplateError(409, "The reviewed message or sender changed. Approve it again.")
            fingerprint = self._fingerprint(row, message)
            if db.execute("SELECT 1 FROM outreach_messages WHERE fingerprint=?", (fingerprint,)).fetchone():
                raise TemplateError(409, "This message already has a recorded delivery attempt.")
            reply_key = sha256(f"{account}:{_message_id(row['id'])}".encode()).hexdigest() if account else None
            evidence = self.apps._seal(db, "outreach_receipt", row["id"], expected, Receipt(account=account)) if account else None
            status = "manual_sent" if manual else "dispatching"
            db.execute("""UPDATE outreach_messages SET status=?,fingerprint=?,reply_key=?,delivery=?,updated=? WHERE id=?""",
                       (status, fingerprint, reply_key, evidence, now().isoformat(), row["id"]))
            return message

    def manual_sent(self, identifier, expected):
        self._reserve(identifier, expected, None, manual=True)
        self.sender._audit("linkedin_recorded")
        return self.detail(identifier)

    def _finalize(self, identifier, expected, status, receipt, *, require="dispatching"):
        with self.apps._db(write=True) as db:
            data = self.apps._seal(db, "outreach_receipt", str(identifier), expected, receipt)
            db.execute("""UPDATE outreach_messages SET status=?,delivery=?,updated=?
                       WHERE id=? AND version=? AND status=?""",
                       (status, data, now().isoformat(), str(identifier), expected, require))
        self.sender._audit(status)

    async def dispatch(self, identifier, expected):
        self.guard()
        async with self.lock, self.gmail._lock, self.sender._lock:
            read, sender = self._mailbox()
            with self.apps._db() as db:
                row, draft = self._state(db, identifier, expected)
                if row["status"] != "approved" or draft.channel != "gmail":
                    raise TemplateError(409, "Approve the current Gmail draft before sending.")
                self._verify(db, row, draft)
                if row["kind"] == "follow_up" and (not read.synced_at or
                        now() - datetime.fromisoformat(read.synced_at) > timedelta(minutes=15)):
                    raise TemplateError(409, "Finish a Gmail inbox sync before sending this follow-up.")
            if not sender.address or not valid_email(sender.address):
                raise TemplateError(409, "Reconnect the verified Gmail sender.")
            async with self.sender._client() as client:
                headers, refresh = await self.sender._token(client, sender, grant_type="refresh_token",
                                                             refresh_token=sender.refresh_token)
                if refresh:
                    sender.refresh_token = refresh
                    self.sender._save(sender)
                raw = _mime(draft, sender.address, identifier)
                self._reserve(identifier, expected, sender.account, address=sender.address)
                receipt = Receipt(account=sender.account)
                status = "uncertain"
                try:
                    self.guard()
                    async with client.stream("POST", GMAIL + "/messages/send", headers=headers, json={"raw": raw}) as response:
                        if response.status_code in {400, 401, 403, 429}:
                            status = "failed"
                        elif response.is_success:
                            result = await read_json(response, 32_768)
                            if isinstance(result, dict) and _valid_id(result.get("id")):
                                status, receipt.gmail_id = "sent", result["id"]
                except asyncio.CancelledError:
                    raise
                except (httpx.HTTPError, TimeoutError, ValueError, TemplateError):
                    # Once a send is reserved, a missing or ambiguous receipt never permits another attempt.
                    pass
                finally:
                    self._finalize(identifier, expected, status, receipt)
        return self.detail(identifier)

    async def reconcile(self, identifier, expected):
        self.guard()
        async with self.lock, self.gmail._lock:
            read = self.gmail.connection()
            with self.apps._db() as db:
                row, _ = self._state(db, identifier, expected)
                if row["status"] != "uncertain":
                    raise TemplateError(409, "Only uncertain Gmail sends need reconciliation.")
                receipt = self.apps._open(db, "outreach_receipt", row["id"], expected, row["delivery"], Receipt)
            if not read or not read.refresh_token or read.account != receipt.account:
                raise TemplateError(409, "Reconnect the original read-only Gmail mailbox.")
            message_id = _message_id(str(identifier))
            async with self.gmail._client() as client:
                headers, refresh = await self.gmail._token(client, read, grant_type="refresh_token", refresh_token=read.refresh_token)
                if refresh:
                    read.refresh_token = refresh
                    self.gmail._save(read)
                listing = await self.gmail._request(client, "GET", GMAIL + "/messages", headers=headers,
                                                    params={"labelIds": "SENT", "q": "rfc822msgid:" + message_id, "maxResults": 2})
                matches = (listing or {}).get("messages", [])
                if len(matches) == 1 and not listing.get("nextPageToken") and _valid_id(matches[0].get("id")):
                    gmail_id = matches[0]["id"]
                    result = await self.gmail._request(client, "GET", GMAIL + "/messages/" + gmail_id, headers=headers,
                                             params={"format": "metadata", "metadataHeaders": "Message-ID"})
                    if result and "SENT" in result.get("labelIds", []) and any(
                        header.get("name", "").casefold() == "message-id" and header.get("value", "").strip() == f"<{message_id}>"
                        for header in result.get("payload", {}).get("headers", [])
                    ):
                        receipt.gmail_id = gmail_id
                        self._finalize(identifier, expected, "sent", receipt, require="uncertain")
                        return self.detail(identifier)
        self.sender._audit("still_uncertain")
        return self.detail(identifier)


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)


def _message_id(identifier):
    return UUID(str(identifier)).hex + "@friday.invalid"


def _mime(message, sender, identifier):
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = sender
    mail["To"] = message.recipient
    mail["Subject"] = message.subject
    mail["Message-ID"] = f"<{_message_id(identifier)}>"
    mail["Date"] = now()
    mail.set_content(message.body)
    return base64.urlsafe_b64encode(mail.as_bytes()).decode("ascii")


def outreach_router(outreach, authorize):
    router = APIRouter(prefix="/api/communications", dependencies=[Depends(authorize)])

    @router.get("/gmail/send")
    def send_status():
        read, send = outreach.gmail.connection(), outreach.sender.connection()
        connected = bool(read and read.refresh_token and send and send.refresh_token and read.account == send.account
                         and read.client_id != send.client_id)
        return {"configured": bool(send), "granted": bool(send and send.refresh_token),
                "connected": connected, "sender": send.address if connected else None}

    @router.put("/gmail/send")
    async def configure_send(settings: ClientSettings):
        outreach.guard()
        async with outreach.gmail._lock:
            read = outreach.gmail.connection()
            if not read or not read.refresh_token or read.client_id == settings.client_id:
                raise TemplateError(409, "Connect read-only Gmail first and configure a distinct send OAuth client.")
            await outreach.sender.configure(settings)
        return send_status()

    @router.post("/gmail/send/authorize")
    async def authorize_send():
        outreach.guard()
        return await outreach.sender.start()

    @router.delete("/gmail/send")
    async def disconnect_send():
        await outreach.sender.disconnect()
        return send_status()

    @router.get("/outreach")
    def reminders():
        return outreach.overview()

    @router.get("/outreach/application/{application_id}")
    def application(application_id: UUID):
        return outreach.listing(application_id)

    @router.put("/outreach/application/{application_id}")
    def settings(application_id: UUID, command: ConversationSettings):
        outreach.settings(application_id, command)
        return outreach.listing(application_id)

    @router.post("/outreach", status_code=201)
    def create(command: DraftRequest):
        return outreach.create(command)

    @router.get("/outreach/{identifier}")
    def detail(identifier: UUID):
        return outreach.detail(identifier)

    @router.put("/outreach/{identifier}")
    def edit(identifier: UUID, command: DraftEdit):
        return outreach.edit(identifier, command)

    @router.post("/outreach/{identifier}/approve")
    def approve(identifier: UUID, command: ApprovalRequest):
        sender = None
        if command.sender is not None:
            _, grant = outreach._mailbox()
            if grant.address != command.sender:
                raise TemplateError(409, "Review the current Gmail sender.")
            sender = grant
        return outreach.approve(identifier, command.expected_version, sender)

    @router.post("/outreach/{identifier}/discard")
    def discard(identifier: UUID, command: VersionGuard):
        outreach.discard(identifier, command.expected_version)
        return outreach.detail(identifier)

    @router.post("/outreach/{identifier}/manual-sent")
    def manual_sent(identifier: UUID, command: ApprovalRequest):
        return outreach.manual_sent(identifier, command.expected_version)

    @router.post("/outreach/{identifier}/send")
    async def dispatch(identifier: UUID, command: VersionGuard):
        return await outreach.dispatch(identifier, command.expected_version)

    @router.post("/outreach/{identifier}/reconcile")
    async def reconcile(identifier: UUID, command: VersionGuard):
        return await outreach.reconcile(identifier, command.expected_version)

    return router
