"""Persist exact per-job reviews and run authorized applications independently."""
import asyncio
from threading import Event
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import Field, StrictBool

from backend.execution import AuditEvent
from backend.browser_inspection import BrowserTarget, PLATFORMS
from backend.applications import application_link
from backend.application_analytics import record_submission_context
from backend.live_applications import DailyLimitReached, DispatchDeferred, ReviewedPayload
from backend.resume_templates import TemplateError, TemplateModel
from backend.vault import VaultError

MAX_ITEMS = 30


class BatchItem(TemplateModel):
    application_id: UUID
    review_id: UUID | None = None


class BatchSelection(TemplateModel):
    application_id: UUID
    revision: int = Field(strict=True, ge=1)


class BatchApproval(TemplateModel):
    items: list[BatchSelection] = Field(min_length=1, max_length=MAX_ITEMS)
    authorize: StrictBool
    transfer: StrictBool = False


class BatchScope(TemplateModel):
    reviewed: ReviewedPayload
    authorized: bool = False


class ManualSubmission(BrowserTarget):
    confirmed: StrictBool


class ApplicationBatches:
    def __init__(self, live):
        self.live = live
        self.applications = live.applications
        self.tasks = {}
        self.stops = {}
        self.item_stops = {}

    def _audit(self, batch, stage):
        self.live.browser.supervisor.append_event(AuditEvent(
            event=stage, workflow_id=str(batch), agent="application",
        ))

    def recover(self):
        with self.applications._db(write=True) as db:
            db.execute("""UPDATE application_batches SET status='draft' WHERE status='running' AND EXISTS (
                SELECT 1 FROM application_batch_items i WHERE i.batch_id=application_batches.id AND i.reason='worker_dispatch'
            )""")
            db.execute("""UPDATE application_batch_items SET status=COALESCE(
                        (SELECT e.status FROM application_executions e WHERE e.application_id=application_batch_items.application_id
                         AND e.request_id IS NOT NULL), 'queued'), reason='interrupted'
                        WHERE status='running'""")
            db.execute("UPDATE application_batches SET status='paused' WHERE status='running'")

    def _batch(self, db, batch):
        row = db.execute("SELECT * FROM application_batches WHERE id=?", (str(batch),)).fetchone()
        if row is None:
            raise TemplateError(404, "Application batch not found.")
        return row

    def create(self):
        batch = str(uuid4())
        with self.applications._db(write=True) as db:
            db.execute("INSERT INTO application_batches VALUES (?,?,'draft')", (batch, self.live.browser._now()))
        return self.status(batch)

    def index(self):
        with self.applications._db() as db:
            rows = db.execute("SELECT * FROM application_batches ORDER BY created DESC LIMIT 30")
            pending = list(db.execute("""
                SELECT b.id, COUNT(*) AS count FROM application_batches b
                JOIN application_batch_items i ON i.batch_id=b.id
                WHERE i.status='pending_review' AND b.status IN ('draft','paused','completed')
                  AND NOT EXISTS (SELECT 1 FROM application_executions e
                                  WHERE e.application_id=i.application_id AND e.request_id IS NOT NULL)
                GROUP BY b.id ORDER BY b.created DESC LIMIT 30
            """))
            return {"batches": [dict(row) for row in rows], "pending_reviews": [dict(row) for row in pending],
                    "daily_limit": self.live.daily_limit, "concurrency": self.live.concurrency}

    def status(self, batch):
        with self.applications._db() as db:
            header = dict(self._batch(db, batch))
            items = [dict(row) for row in db.execute("""
                SELECT i.application_id, i.revision,
                       CASE WHEN e.request_id IS NOT NULL THEN e.status ELSE i.status END AS status,
                       i.reason, e.receipt
                FROM application_batch_items i LEFT JOIN application_executions e USING (application_id)
                WHERE batch_id=? ORDER BY i.rowid
            """, (str(batch),))]
            for item in items:
                try:
                    row, data = self.applications._application(db, item["application_id"])
                    summary = self.applications._summary(row, data)
                    item.update(title=summary["title"], company=summary["company"])
                except (TemplateError, VaultError):
                    item.update(title=None, company=None)
        return {**header, "items": items}

    @staticmethod
    def _binding(batch, application):
        return f"{batch}:{application}"

    def _scope(self, db, batch, row):
        return self.applications._open(db, "batch", self._binding(batch, row["application_id"]),
                                       row["revision"], row["scope"], BatchScope)

    def _item(self, db, batch, application):
        row = db.execute("SELECT * FROM application_batch_items WHERE batch_id=? AND application_id=?",
                         (str(batch), str(application))).fetchone()
        if row is None:
            raise TemplateError(404, "Application is missing from the batch.")
        return row

    def item(self, batch, application):
        with self.applications._db() as db:
            row = self._item(db, batch, application)
            scope = self._scope(db, batch, row) if row["scope"] else None
        detail = self.applications.detail(application)
        documents = detail["documents"]
        host = urlsplit(detail["application_link"] or "").hostname
        platform = PLATFORMS.get(host, ("other", ""))[0]
        coverage = "automated" if scope and row["status"] != "manual_intervention" else "assisted" if host else "unsupported"
        return {"application_id": str(application), "job_id": detail["job_id"], "version": detail["version"],
                "application_link": detail["application_link"],
                "platform": platform, "coverage": coverage,
                "documents": documents, "concerns": detail["concerns"], "questions": detail["questions"],
                "review": {"destination": (scope.reviewed.native.action if scope.reviewed.native else None) or scope.reviewed.expected_link,
                           "requires_transfer": bool(scope.reviewed.native), "items": scope.reviewed.items,
                           "unresolved": scope.reviewed.unresolved} if scope else None}

    def add(self, batch, command):
        review = self.live.reviewed_payload(command.application_id, command.review_id) if command.review_id else None
        if review and (not review[4].items or any(field["required"] for field in review[4].unresolved)):
            raise TemplateError(409, "Resolve required fields before saving a submission review.")
        with self.applications._db(write=True) as db:
            header = self._batch(db, batch)
            if header["status"] in ("running", "cancelled"):
                raise TemplateError(409, "Pause the batch before updating its items.")
            application = str(command.application_id)
            self.applications._application(db, application, review[4].expected_version if review else None)
            if db.execute("SELECT 1 FROM application_executions WHERE application_id=? AND request_id IS NOT NULL",
                          (application,)).fetchone():
                raise TemplateError(409, "This application already has a submission attempt.")
            old = db.execute("SELECT revision FROM application_batch_items WHERE batch_id=? AND application_id=?",
                             (str(batch), application)).fetchone()
            if old is None and db.execute("SELECT COUNT(*) FROM application_batch_items WHERE batch_id=?",
                                          (str(batch),)).fetchone()[0] >= MAX_ITEMS:
                raise TemplateError(409, "This batch is full.")
            revision = old["revision"] + 1 if old else 1
            scope = self.applications._seal(db, "batch", self._binding(batch, application), revision,
                                            BatchScope(reviewed=review[4])) if review else None
            db.execute("""INSERT INTO application_batch_items VALUES (?,?,?,?,?,?)
                       ON CONFLICT(batch_id, application_id) DO UPDATE SET revision=excluded.revision,
                         status=excluded.status, reason=excluded.reason, scope=excluded.scope""",
                       (str(batch), application, revision, "pending_review" if review else "manual_intervention",
                        None if review else "manual", scope))
            db.execute("UPDATE application_batches SET status='paused' WHERE id=? AND status='completed'", (str(batch),))
        return self.status(batch)

    def authorize(self, batch, command):
        if not command.authorize:
            raise TemplateError(403, "Explicitly authorize the selected reviews.")
        if len({item.application_id for item in command.items}) != len(command.items):
            raise TemplateError(422, "Select each application once.")
        self._permit()
        with self.applications._db(write=True) as db:
            if self._batch(db, batch)["status"] in ("running", "cancelled"):
                raise TemplateError(409, "Pause the batch before authorizing applications.")
            for item in command.items:
                row = self._item(db, batch, item.application_id)
                if row["status"] != "pending_review" or row["revision"] != item.revision:
                    raise TemplateError(409, "A selected review changed. Reload and review it again.")
                scope = self._scope(db, batch, row)
                if scope.reviewed.native and not command.transfer:
                    raise TemplateError(403, "Explicitly authorize transfer for the selected employer forms.")
                self.applications._application(db, item.application_id, scope.reviewed.expected_version)
                scope.authorized = True
                revision = row["revision"] + 1
                sealed = self.applications._seal(db, "batch", self._binding(batch, item.application_id), revision, scope)
                db.execute("UPDATE application_batch_items SET revision=?,scope=?,status='queued',reason=NULL "
                           "WHERE batch_id=? AND application_id=?", (revision, sealed, str(batch), str(item.application_id)))
        self._audit(batch, "application_batch_authorized")
        return self.status(batch)

    def _permit(self):
        policy, stopped = self.live.browser.supervisor.policy()
        if stopped or not policy.allow_workspace_reads:
            raise TemplateError(403, "Supervisor policy has paused application execution.")

    def start(self, batch, *, application=None):
        self._permit()
        batch = str(batch)
        if batch in self.tasks:
            raise TemplateError(409, "This batch is already running.")
        with self.applications._db(write=True) as db:
            if self._batch(db, batch)["status"] in ("cancelled", "running"):
                raise TemplateError(409, "This batch cannot be resumed.")
            if not db.execute("SELECT 1 FROM application_batch_items WHERE batch_id=? AND status='queued'", (batch,)).fetchone():
                raise TemplateError(409, "Authorize at least one pending review.")
            if application:
                db.execute("UPDATE application_batch_items SET reason='worker_dispatch' "
                           "WHERE batch_id=? AND application_id=? AND status='queued'", (batch, application))
            db.execute("UPDATE application_batches SET status='running' WHERE id=?", (batch,))
        stop = self.stops[batch] = Event()
        self.tasks[batch] = asyncio.create_task(self._run(batch, stop, application))
        self._audit(batch, "application_batch_started")
        return self.status(batch)

    def dispatch_job(self, job_id):
        self._permit()
        job, aliases = self.applications.workspace.jobs.identity(str(job_id))
        identifiers = [str(job.id), *aliases]
        with self.applications._db() as db:
            rows = db.execute(f"""SELECT b.id, b.status AS batch_status, i.application_id, i.status, i.reason,
                e.status AS outcome FROM application_batch_items i JOIN application_batches b ON b.id=i.batch_id
                JOIN applications a ON a.id=i.application_id
                LEFT JOIN application_executions e ON e.application_id=a.id AND e.request_id IS NOT NULL
                WHERE a.job_id IN ({','.join('?' for _ in identifiers)}) AND b.status<>'cancelled'
                ORDER BY b.created DESC""", identifiers).fetchall()
        if not rows:
            return "needs_review"
        queued = [row for row in rows if row["status"] in ("queued", "running")]
        if len(queued) > 1:
            return "needs_review"
        row = queued[0] if queued else rows[0]
        result = row["outcome"] or row["status"]
        if result == "submitted":
            return "succeeded"
        if result in ("failed", "uncertain", "cancelled", "manual_intervention"):
            return row["reason"] if row["reason"] == "captcha" else result
        if result in ("running", "dispatching") or (result == "queued" and row["batch_status"] == "running"):
            return "running"
        if result != "queued":
            return "needs_review"
        if row["batch_status"] != "draft":
            return "paused"
        if self.tasks or self.live.active:
            return "busy"
        self.start(row["id"], application=row["application_id"])
        return "running"

    def stop(self, batch, *, cancel=False):
        batch = str(batch)
        if event := self.stops.get(batch):
            event.set()
        with self.applications._db(write=True) as db:
            self._batch(db, batch)
            db.execute("UPDATE application_batches SET status=? WHERE id=? AND status NOT IN ('completed','cancelled')",
                       ("cancelled" if cancel else "paused", batch))
            if cancel:
                db.execute("UPDATE application_batch_items SET status='cancelled',reason='cancelled' WHERE batch_id=? "
                           "AND status IN ('queued','pending_review')", (batch,))
        self._audit(batch, "application_batch_cancelled" if cancel else "application_batch_paused")
        return self.status(batch)

    def cancel_item(self, batch, application):
        key = (str(batch), application)
        if event := self.item_stops.get(key):
            event.set()
        with self.applications._db(write=True) as db:
            row = self._item(db, batch, application)
            if row["status"] in ("queued", "pending_review", "manual_intervention", "running"):
                db.execute("UPDATE application_batch_items SET status='cancelled',reason='cancelled' "
                           "WHERE batch_id=? AND application_id=?", (str(batch), str(application)))
        self._audit(batch, "application_batch_item_cancelled")
        return self.status(batch)

    def record_manual_submission(self, batch, application, command):
        if not command.confirmed:
            raise TemplateError(403, "Confirm that you submitted this application manually.")
        with self.applications._db(write=True) as db:
            item = self._item(db, batch, application)
            if item["status"] != "manual_intervention":
                raise TemplateError(409, "This application is outside the manual queue.")
            row, data = self.applications._application(db, application, command.expected_version)
            job, _ = self.applications._job(row)
            if application_link(job) != command.expected_link:
                raise TemplateError(409, "The selected destination changed.")
            destination, job_key = self.live._reservation_keys(db, application, command)
            db.execute("""INSERT INTO application_executions VALUES (?,?,?,?,'submitted',NULL,?)
                       ON CONFLICT(application_id) DO UPDATE SET destination_key=excluded.destination_key,
                       job_key=excluded.job_key,request_id=excluded.request_id,status='submitted',updated=excluded.updated""",
                       (str(application), destination, job_key, str(uuid4()), self.live.browser._now()))
            record_submission_context(self.applications, db, row, data)
            db.execute("UPDATE application_batch_items SET status='submitted',reason='user_confirmed' WHERE batch_id=? "
                       "AND application_id=?", (str(batch), str(application)))
        self._audit(batch, "application_manual_submission_recorded")
        return self.status(batch)

    def _next(self, batch, application=None):
        with self.applications._db(write=True) as db:
            if self._batch(db, batch)["status"] != "running":
                return None
            db.execute("""UPDATE application_batch_items SET status=(
                           SELECT e.status FROM application_executions e WHERE e.application_id=application_batch_items.application_id)
                           WHERE batch_id=? AND status='queued' AND EXISTS(
                             SELECT 1 FROM application_executions e WHERE e.application_id=application_batch_items.application_id
                             AND e.request_id IS NOT NULL)""", (batch,))
            row = db.execute("""SELECT * FROM application_batch_items WHERE batch_id=? AND status='queued'
                             AND (? IS NULL OR application_id=?) ORDER BY rowid LIMIT 1""",
                             (batch, application, application)).fetchone()
            if row:
                db.execute("UPDATE application_batch_items SET status='running',reason=? WHERE batch_id=? AND application_id=?",
                           ("worker_dispatch" if application else None, batch, row["application_id"]))
            return row

    async def _worker(self, batch, stop, target=None):
        while not stop.is_set():
            try:
                self._permit()
            except TemplateError:
                stop.set()
                return
            row = self._next(batch, target)
            if row is None:
                return
            application = UUID(row["application_id"])
            key = (batch, application)
            item_stop = self.item_stops[key] = Event()
            status, reason = "manual_intervention", "refresh_review"
            try:
                with self.applications._db() as db:
                    scope = self._scope(db, batch, row)
                if scope.authorized:
                    result = await self.live.execute(application, scope.reviewed, lambda: stop.is_set() or item_stop.is_set())
                    status, reason = result["status"], result.get("reason")
            except DailyLimitReached:
                status, reason = "queued", "daily_limit"
                return
            except DispatchDeferred:
                if item_stop.is_set():
                    status, reason = "cancelled", "cancelled"
                else:
                    status, reason = "queued", "dispatch_paused"
                    stop.set()
            except (TemplateError, VaultError):
                policy, emergency = self.live.browser.supervisor.policy()
                if stop.is_set() or emergency or not policy.allow_workspace_reads:
                    status, reason = "queued", "dispatch_paused"
                    stop.set()
            except asyncio.CancelledError:
                status, reason = "queued", "interrupted"
                raise
            except Exception:
                status, reason = "failed", "execution_error"
            finally:
                self.item_stops.pop(key, None)
                with self.applications._db(write=True) as db:
                    if status == "queued" and self._batch(db, batch)["status"] == "cancelled":
                        status, reason = "cancelled", "cancelled"
                    db.execute("UPDATE application_batch_items SET status=?, reason=? WHERE batch_id=? AND application_id=?",
                               (status, reason, batch, str(application)))

    async def _run(self, batch, stop, application=None):
        try:
            await asyncio.gather(*(self._worker(batch, stop, application)
                                   for _ in range(1 if application else self.live.concurrency)))
        finally:
            with self.applications._db(write=True) as db:
                pending = db.execute("SELECT 1 FROM application_batch_items WHERE batch_id=? AND status='queued'",
                                     (batch,)).fetchone()
                if stop.is_set() or (pending and not application):
                    status = "paused"
                else:
                    status = "draft" if pending else "completed"
                db.execute("UPDATE application_batches SET status=? WHERE id=? AND status='running'", (status, batch))
            self.tasks.pop(batch, None)
            self.stops.pop(batch, None)

    async def close(self):
        tasks = list(self.tasks.values())
        for event in self.stops.values():
            event.set()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
