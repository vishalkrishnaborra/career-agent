"""Dispatch explicitly authorized contract and native form submissions."""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import monotonic
from urllib.parse import urljoin, urlsplit
from uuid import UUID, uuid4

from lxml import etree, html
from pydantic import Field, StrictBool, ValidationError

from backend.application_analytics import record_submission_context

from backend.browser_fill import _single_value
from backend.browser_compatibility import origin, render_public_form, require_native_policy
from backend.browser_inspection import (
    BrowserTarget, InspectionBlocked, fetch_application, inspection_url, permitted_destination, pinned_request, public_address,
    snapshot,
)
from backend.execution import AuditEvent
from backend.resume_templates import TemplateError, TemplateModel
from backend.vault import VaultError

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
TYPES = {"text", "email", "tel", "url", "number", "date", "textarea", "select-one", "radio", "checkbox", "file"}
MAX_BYTES = 16_000_000


class LiveReview(BrowserTarget):
    permitted: StrictBool


class LiveSubmit(BrowserTarget):
    review_id: UUID
    authorize: StrictBool
    transfer: StrictBool = False


class NativeRule(TemplateModel):
    action: str | None = Field(default=None, max_length=2048)
    confirmation_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    confirmation_text: str = Field(min_length=5, max_length=180)


class ReviewedPayload(BrowserTarget):
    source_hash: str
    payload_hash: str
    fields: list[dict]
    answer_hash: str
    document_hashes: dict[str, str]
    items: list[dict]
    unresolved: list[dict]
    native: NativeRule | None = None
    dynamic: bool = False


class DispatchDeferred(TemplateError):
    pass


class DailyLimitReached(DispatchDeferred):
    pass


def configured_limit(name, default, maximum):
    try:
        return min(maximum, max(1, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


def scope_key(text):
    return sha256(text.encode()).hexdigest()


def portal_fields(source, url=None, native=None):
    root = html.document_fromstring(source, parser=html.HTMLParser(no_network=True))
    forms = root.xpath("//form")
    prohibited = root.xpath("//base | //iframe | //*[@form or @formaction or @formmethod or @formtarget or @formenctype "
                            "or @formnovalidate or @data-sitekey]")
    if len(forms) != 1 or prohibited:
        raise InspectionBlocked("unsupported_portal")
    form = forms[0]
    if re.search(r"\b(?:by submitting|by clicking.{0,16}submit|terms of (?:use|service)|privacy policy|"
                 r"i (?:agree|consent|certify|attest))\b",
                 " ".join(" ".join(form.itertext()).split()), re.I):
        raise InspectionBlocked("unsupported_portal")
    if (form.get("method", "").lower(), form.get("enctype", "").lower()) != ("post", "multipart/form-data"):
        raise InspectionBlocked("unsupported_portal")
    if native:
        destination = native.action or url
        if (inspection_url(destination) != destination or origin(url) != origin(destination) or
                urljoin(url, form.get("action") or url) != destination or
                form.get("target", "_self") not in ("", "_self") or
                form.get("onsubmit") is not None or form.get("novalidate") is not None or
                form.xpath(".//button[@name and (not(@type) or @type='submit')]") or
                root.xpath("//*[@id=$name]", name=native.confirmation_id)):
            raise InspectionBlocked("unsupported_portal")
    elif form.get("data-friday-application") != "1" or form.get("action") != "":
        raise InspectionBlocked("unsupported_portal")
    fields = {}
    for control in form.xpath(".//input | .//select | .//textarea"):
        kind = control.tag
        if kind == "input":
            kind = control.get("type", "text").lower()
            if kind in ("button", "submit", "reset"):
                if control.get("name"):
                    raise InspectionBlocked("unsupported_portal")
                continue
        if kind == "select":
            if control.get("multiple") is not None:
                raise InspectionBlocked("unsupported_portal")
            kind = "select-one"
            for option in control.xpath(".//option"):
                label = " ".join(option.text_content().split())
                if not native and (option.get("value", label) != label or option.get("label", label) != label):
                    raise InspectionBlocked("unsupported_portal")
        name = control.get("name", "")
        if (kind not in TYPES or not NAME.fullmatch(name) or control.get("disabled") is not None
                or control.get("readonly") is not None or control.get("checked") is not None):
            raise InspectionBlocked("unsupported_portal")
        if kind == "checkbox" and control.get("value", "on") != "on":
            raise InspectionBlocked("unsupported_portal")
        if kind == "radio" and not native and control.get("value") not in ("yes", "no"):
            raise InspectionBlocked("unsupported_portal")
        if name in fields and (kind != "radio" or fields[name][0] != "radio"):
            raise InspectionBlocked("unsupported_portal")
        previous = fields.get(name, (kind, False, []))
        options = []
        if kind == "radio":
            options = previous[2] + [control.get("value", "on")]
        elif kind == "select-one":
            for option in control.xpath(".//option[not(@disabled) and not(@hidden)]"):
                if option.getparent().get("disabled") is None:
                    text = " ".join(option.text_content().split())
                    options.append((option.get("label", text), option.get("value", text)))
        fields[name] = (kind, previous[1] or control.get("required") is not None, options)
    return fields


def multipart(answers, documents):
    boundary = uuid4().hex
    pieces = []
    for name, value in answers:
        pieces.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        pieces.append(value.encode())
        pieces.append(b"\r\n")
    for name, kind, content in documents:
        filename = "resume.pdf" if kind == "resume" else "cover-letter.pdf"
        pieces.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                      "Content-Type: application/pdf\r\n\r\n".encode())
        pieces.extend((content, b"\r\n"))
    pieces.append(f"--{boundary}--\r\n".encode())
    if sum(map(len, pieces)) > MAX_BYTES:
        raise TemplateError(409, "The reviewed submission exceeds the portal upload limit.")
    return b"".join(pieces), f"multipart/form-data; boundary={boundary}"


def post_portal(url, payload, content_type, request_id, permit):
    parts = urlsplit(inspection_url(url))
    address = public_address(parts.hostname)
    path = parts.path + ("?" + parts.query if parts.query else "")
    return pinned_request(parts.hostname, address, path, monotonic() + 20, body=payload,
                          content_type=content_type, permit=permit, request_id=request_id)


def post_native(url, payload, content_type, request_id, permit):
    # The second robots check is anonymous. The dispatch seal runs only before the POST.
    parts, address = permitted_destination(url, lambda: None, monotonic() + 12)
    path = parts.path + ("?" + parts.query if parts.query else "")
    return pinned_request(parts.hostname, address, path, monotonic() + 20, body=payload,
                          content_type=content_type, permit=permit, request_id=request_id, native=True)


def native_outcome(response, rule):
    status, media, payload = response
    if status in (200, 201) and media == "text/html" and payload:
        try:
            root = html.document_fromstring(payload, parser=html.HTMLParser(no_network=True))
            matches = root.xpath("//*[@id=$name and not(ancestor-or-self::*[@hidden or @aria-hidden='true' or "
                                 "@style or self::template or self::script or self::noscript])]", name=rule.confirmation_id)
            if (len(matches) == 1 and not root.xpath("//form | //iframe | //*[@data-sitekey or @id='challenge-form']") and
                    " ".join(matches[0].text_content().split()) == rule.confirmation_text):
                return "submitted", None
        except (etree.Error, ValueError):
            pass
    return "uncertain", None


def outcome(response, request_id):
    status, media, payload = response
    if media == "application/json":
        try:
            data = json.loads(payload)
            if isinstance(data, dict) and data.get("request_id") == request_id:
                if status == 201 and set(data) == {"request_id", "receipt_id"}:
                    return "submitted", str(UUID(data["receipt_id"]))
                if status == 422 and data == {"status": "rejected", "request_id": request_id}:
                    return "failed", None
        except (ValueError, TypeError, AttributeError, RecursionError):
            pass
    return "uncertain", None


class LiveApplications:
    def __init__(self, browser):
        self.browser = browser
        self.applications = browser.applications
        self.review = None
        self.active = {}
        self.lock = asyncio.Lock()
        self.daily_limit = configured_limit("FRIDAY_APPLICATION_DAILY_LIMIT", 10, 100)
        self.concurrency = configured_limit("FRIDAY_APPLICATION_CONCURRENCY", 2, 4)
        self.slots = asyncio.Semaphore(self.concurrency)
        self.origins = frozenset(item.strip() for item in os.getenv("FRIDAY_LIVE_APPLICATION_ORIGINS", "").split(",") if item.strip())
        self.native_rules = {}
        try:
            entries = json.loads(os.getenv("FRIDAY_NATIVE_APPLICATIONS", "{}"))
            for page, value in entries.items():
                rule = NativeRule.model_validate(value)
                destination = rule.action or page
                if inspection_url(page) == page and inspection_url(destination) == destination and origin(page) == origin(destination):
                    self.native_rules[page] = rule
        except (ValidationError, ValueError, AttributeError, InspectionBlocked):
            self.native_rules = {}

    def recover(self):
        with self.applications._db(write=True) as db:
            db.execute("UPDATE application_executions SET status='uncertain', updated=? WHERE status='dispatching'",
                       (self.browser._now(),))

    def status(self, application):
        with self.applications._db() as db:
            self.applications._application(db, application)
            row = db.execute("SELECT status, receipt, updated FROM application_executions WHERE application_id=?",
                             (str(application),)).fetchone()
        return dict(row) if row else None

    def _manual(self, application):
        with self.applications._db(write=True) as db:
            db.execute("INSERT INTO application_executions (application_id,status,updated) VALUES (?,'manual_intervention',?) "
                       "ON CONFLICT(application_id) DO NOTHING", (str(application), self.browser._now()))

    def _guard(self, application, version, url):
        self.browser._check_target(application, version, url)
        parts = urlsplit(inspection_url(url))
        if f"https://{parts.hostname}" not in self.origins and url not in self.native_rules:
            raise InspectionBlocked("unsupported_portal")

    def _snapshot(self, application, command):
        current = self.browser.preview
        if not current or not self.browser.live_fields or current[:3] != (
                application, command.expected_version, command.expected_link):
            raise TemplateError(409, "Open a current filled preview first.")
        return current[4], self.browser.live_fields

    def _plan(self, application, command, source, fields, *, reviewed=None):
        native = reviewed.native if reviewed else self.native_rules.get(command.expected_link)
        definitions = portal_fields(source, command.expected_link, native)
        by_name = {field["name"]: field for field in fields}
        if (len(fields) != len(by_name) or set(definitions) != set(by_name) or
                any(field["type"] != definitions[name][0] or field["mapping"] == "manual" for name, field in by_name.items())):
            raise InspectionBlocked("unsupported_portal")
        values = self.applications.map_browser_fields(application, command.expected_version,
                                                       [field.copy() for field in fields], resolve_values=True)
        filled, digest, attached = self.browser.fill_scope or ((), None, {})
        if reviewed is not None:
            filled = [field for field in fields if field["fill_status"] == "filled"]
            digest = bytes.fromhex(reviewed.answer_hash)
            attached = {kind: bytes.fromhex(value) for kind, value in reviewed.document_hashes.items()}
        if self.browser._answer_digest(filled, values) != digest:
            raise TemplateError(409, "A prepared answer changed. Refresh the filled preview.")
        answers, documents, display, unresolved = [], [], [], []
        for name, (kind, required, options) in definitions.items():
            field = by_name[name]
            label = field["label"]
            value = _single_value(field, values.get(field["control"])) if field["control"] in values else None
            if field["fill_status"] == "attached":
                doc_kind = field["document_kind"]
                status, pdf = self.applications.browser_document(application, command.expected_version, doc_kind)
                if status != "approved" or sha256(pdf).digest() != attached.get(doc_kind):
                    raise TemplateError(409, "A prepared document approval changed. Refresh the filled preview.")
                documents.append((name, doc_kind, pdf))
                display.append({"label": label, "file": "resume.pdf" if doc_kind == "resume" else "cover-letter.pdf",
                                "sha256": sha256(pdf).hexdigest()})
                continue
            if field["fill_status"] == "filled" and value is not None:
                wire = value
                if kind == "radio":
                    desired = "yes" if value is True else "no" if value is False else value.lower()
                    ordered = [member["label"].lower() for member in field["members"]]
                    if (len(options) != len(ordered) or ordered.count(desired) != 1 or
                            (not native and (options != ordered or set(options) != {"yes", "no"}))):
                        raise InspectionBlocked("unsupported_portal")
                    wire = options[ordered.index(desired)]
                elif kind == "checkbox":
                    if value is True:
                        answers.append((name, "on"))
                    display.append({"label": label, "value": value})
                    continue
                elif kind == "select-one":
                    expected = "yes" if value is True else "no" if value is False else " ".join(value.lower().split())
                    matches = [wire for label, wire in options if label.lower() == expected]
                    if len(matches) != 1:
                        raise InspectionBlocked("unsupported_portal")
                    wire = matches[0]
                answers.append((name, wire))
                display.append({"label": label, "value": value})
                continue
            unresolved.append({"label": label, "required": required or field["required"]})
        signature = sha256(json.dumps([answers, [(name, kind, sha256(data).hexdigest()) for name, kind, data in documents],
                                       unresolved, display], ensure_ascii=False).encode()).digest()
        return signature, answers, documents, display, unresolved

    async def stage(self, application, command):
        if not command.permitted:
            raise TemplateError(403, "Confirm the portal permits live automation.")
        async with self.lock:
            previous = self.status(application)
            if previous and previous["status"] != "manual_intervention":
                raise TemplateError(409, "A previous attempt must be reconciled before any further submission.")
            try:
                self._guard(application, command.expected_version, command.expected_link)
                source, fields = self._snapshot(application, command)
                native = self.native_rules.get(command.expected_link)
                if native:
                    def permit():
                        self._guard(application, command.expected_version, command.expected_link)

                    current, policies = await asyncio.to_thread(fetch_application, command.expected_link, permit, with_policy=True)
                    require_native_policy(current, policies, command.expected_link, native.action or command.expected_link)
                    if not self.browser.rendered_source and current != source:
                        raise TemplateError(409, "The portal form changed. Start a fresh inspection and review.")
                plan = await asyncio.to_thread(self._plan, application, command, source, fields)
            except (InspectionBlocked, etree.Error, OSError, http.client.HTTPException):
                self._manual(application)
                return {"status": "manual_intervention"}
            if not self.browser.preview or self.browser.live_fields is not fields or self.browser.preview[4] != source:
                raise TemplateError(409, "The filled preview changed. Open a fresh review.")
            session = self.browser.current
            signature, _, _, display, unresolved = plan
            identifier = uuid4()
            _, answer_hash, doc_hashes = self.browser.fill_scope
            payload = ReviewedPayload(expected_version=command.expected_version, expected_link=command.expected_link,
                                      source_hash=sha256(source).hexdigest(), payload_hash=signature.hex(),
                                      fields=fields, answer_hash=answer_hash.hex(),
                                      document_hashes={key: value.hex() for key, value in doc_hashes.items()},
                                      items=display, unresolved=unresolved,
                                      native=self.native_rules.get(command.expected_link), dynamic=self.browser.rendered_source)
            self.review = (identifier, application, session, self.browser.preview, payload, monotonic() + 180)
            return {"status": "review", "review_id": str(identifier),
                    "destination": (payload.native.action if payload.native else None) or command.expected_link,
                    "requires_transfer": bool(payload.native),
                    "items": display, "unresolved": unresolved, "can_submit": bool(display) and not any(item["required"] for item in unresolved)}

    def _reservation_keys(self, db, application, command):
        row, _ = self.applications._application(db, application, command.expected_version)
        job, aliases = self.applications._job(row)
        if not job:
            raise TemplateError(409, "The selected listing is unavailable.")
        keys = [scope_key(item) for item in (job.id, *aliases)]
        holders = ",".join("?" for _ in keys)
        destination = scope_key(command.expected_link)
        if db.execute(f"SELECT 1 FROM application_executions WHERE request_id IS NOT NULL AND "
                      f"(application_id=? OR destination_key=? OR job_key IN ({holders}))",
                      (str(application), destination, *keys)).fetchone():
            raise TemplateError(409, "This application already has a submission attempt.")
        return destination, keys[0]

    def _claim(self, application, command, request_id, *, used_resume=False):
        with self.applications._db(write=True) as db:
            destination, job_key = self._reservation_keys(db, application, command)
            day = datetime.now(UTC).date().isoformat()
            used = db.execute("""SELECT (SELECT COUNT(*) FROM application_dispatch_days WHERE day=?) +
                (SELECT COUNT(*) FROM application_executions e WHERE substr(e.updated,1,10)=? AND e.request_id IS NOT NULL
                 AND NOT EXISTS(SELECT 1 FROM application_dispatch_days d WHERE d.request_id=e.request_id)
                 AND NOT EXISTS(SELECT 1 FROM application_batch_items i WHERE i.application_id=e.application_id
                                AND i.reason='user_confirmed'))""", (day, day)).fetchone()[0]
            if used >= self.daily_limit:
                raise DailyLimitReached(409, "The UTC daily application limit has been reached.")
            db.execute("INSERT INTO application_dispatch_days VALUES (?,?)", (request_id, day))
            db.execute("INSERT INTO application_executions VALUES (?,?,?,?,'dispatching',NULL,?) "
                       "ON CONFLICT(application_id) DO UPDATE SET destination_key=excluded.destination_key,"
                       "job_key=excluded.job_key,request_id=excluded.request_id,status='dispatching',updated=excluded.updated",
                       (str(application), destination, job_key, request_id, self.browser._now()))
            row, data = self.applications._application(db, application, command.expected_version)
            record_submission_context(self.applications, db, row, data, used_resume=used_resume)

    def cancel(self, application):
        active = self.active.get(application)
        if active:
            active.set()
        if self.review and self.review[1] == application:
            self.review = None
        return self.status(application)

    def _finish(self, application, request_id, status, receipt):
        with self.applications._db(write=True) as db:
            db.execute("UPDATE application_executions SET status=?,receipt=?,updated=? WHERE application_id=? AND request_id=?",
                       (status, receipt, self.browser._now(), str(application), request_id))
        self.browser.supervisor.append_event(AuditEvent(event="application_dispatch_finished", workflow_id=request_id,
                                                        agent="application", tool_status="succeeded" if status == "submitted" else "failed"))

    def reviewed_payload(self, application, review_id):
        review = self.review
        if (not review or review[:3] != (review_id, application, self.browser.current)
                or review[5] < monotonic() or self.browser.preview is not review[3]):
            raise TemplateError(409, "Prepare and review a current submission.")
        return review

    async def submit(self, application, command):
        if not command.authorize:
            raise TemplateError(403, "Authorize submission of the exact reviewed application.")
        async with self.lock:
            review = self.reviewed_payload(application, command.review_id)
            payload = review[4]
            if payload.native and not command.transfer:
                raise TemplateError(403, "Explicitly authorize transfer to the employer.")
            if (command.expected_version, command.expected_link) != (payload.expected_version, payload.expected_link):
                raise TemplateError(409, "The submission target changed.")
            self.review = None
        return await self.execute(application, payload, lambda: self.browser.preview is not review[3])

    async def execute(self, application, payload, stopped):
        if application in self.active:
            raise TemplateError(409, "This application already has an active dispatch.")
        cancel = self.active[application] = Event()
        try:
            async with self.slots:
                return await self._execute(application, payload, stopped, cancel)
        finally:
            self.active.pop(application, None)

    async def _execute(self, application, payload, stopped, cancel):
        version, url = payload.expected_version, payload.expected_link
        dispatched = Event()
        claimed = False
        request_id = str(uuid4())
        final_status, receipt = "failed", None
        try:
            def guard():
                if cancel.is_set() or stopped():
                    raise DispatchDeferred(409, "Application dispatch was paused.")
                self._guard(application, version, url)
                if self.native_rules.get(url) != payload.native:
                    raise InspectionBlocked("stale_review")

            action = (payload.native.action or url) if payload.native else None
            if payload.dynamic:
                fresh = await render_public_form(url, guard, action=action)
            elif action:
                fresh, policies = await asyncio.to_thread(fetch_application, url, guard, with_policy=True)
                require_native_policy(fresh, policies, url, action)
            else:
                fresh = await asyncio.to_thread(fetch_application, url, guard)
            snapshot(fresh)
            if sha256(fresh).hexdigest() != payload.source_hash:
                raise TemplateError(409, "The portal form changed. Start a fresh inspection and review.")
            signature, answers, documents, display, unresolved = await asyncio.to_thread(
                self._plan, application, payload, fresh, payload.fields, reviewed=payload)
            if signature.hex() != payload.payload_hash or not display or any(field["required"] for field in unresolved):
                raise TemplateError(409, "The reviewed answers, approvals, or required fields changed.")
            body, content_type = multipart(answers, documents)
            guard()
            self._claim(application, payload, request_id,
                        used_resume=any(kind == "resume" for _, kind, _ in documents))
            claimed = True
            self.browser.supervisor.append_event(AuditEvent(event="application_dispatch_authorized", workflow_id=request_id,
                                                            agent="application", approval="approved"))

            def permit():
                guard()
                current = self._plan(application, payload, fresh, payload.fields, reviewed=payload)
                if current[0] != signature:
                    raise InspectionBlocked("stale_review")
                guard()
                dispatched.set()

            if payload.native:
                response = await asyncio.to_thread(post_native, payload.native.action or url, body, content_type, request_id, permit)
                final_status, receipt = native_outcome(response, payload.native)
            else:
                response = await asyncio.to_thread(post_portal, url, body, content_type, request_id, permit)
                final_status, receipt = outcome(response, request_id)
        except asyncio.CancelledError:
            cancel.set()
            final_status = "uncertain" if dispatched.is_set() else "failed"
            raise
        except (InspectionBlocked, OSError, ValueError, http.client.HTTPException, VaultError, etree.Error) as error:
            if not claimed:
                if isinstance(error, InspectionBlocked) and str(error) == "captcha":
                    self._manual(application)
                    return {"status": "manual_intervention", "reason": "captcha"}
                raise TemplateError(409, "The portal or submission scope is unavailable. No submission was sent.") from None
            final_status = "uncertain" if dispatched.is_set() else "failed"
        except TemplateError:
            if not claimed:
                raise
            final_status = "uncertain" if dispatched.is_set() else "failed"
        except Exception:
            if dispatched.is_set():
                final_status = "uncertain"
            raise
        finally:
            if claimed:
                self._finish(application, request_id, final_status, receipt)
        return self.status(application)
