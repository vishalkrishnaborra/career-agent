from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Callable, Iterator
from uuid import uuid4

import httpx

from backend.job_models import (
    BoardReference, Disposition, EmployerInput, EmployerView, OpportunitySearch, board_from_public_link,
    JobData, JobError, JobStatus, JobSummary, JobView, ManualJob, Observation,
    RefreshResult, RefreshStatus, SourceInput, SourceUpdate, SourceView, canonical_job_url, internship_listing,
)
from backend.job_sources import CAREER_FEEDS, REQUEST_TIMEOUT, SOURCES, SourceFailure

_REFRESH_TIMEOUT = 25
_REFRESH_INTERVAL = 60
_HOST_INTERVAL = 1
_MANUAL_SOURCE = "manual"
_STATUS_SQL = "CASE WHEN expires_at <= ? THEN 'expired' ELSE status END"
_DIRECTORY = Path(__file__).resolve().parents[1] / "config" / "employers.json"
_HEALTH_MESSAGES = {
    "partial": "Some listings could not be verified. Previously seen jobs were kept. Check the source and retry after cooldown.",
    "rate_limited": "The provider asked FRIDAY to slow down. Wait until the next refresh time.",
    "unavailable": "Check that the board identifier and region are current, then retry. Use manual import if the feed has moved.",
    "restricted": "The provider denied access. Confirm permission or use manual import.",
    "invalid": "The source format was unexpected. Check the board or repository identifier and use manual import if the format changed.",
    "timeout": "The source did not respond in time. Retry after cooldown.",
    "paused": "Enable the source and its employer, and clear the emergency stop before retrying.",
}


def _time(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, UTC) if value is not None else None


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _fingerprint(job: JobData) -> str | None:
    if not job.company or not job.title or not job.locations or not job.description:
        return None
    description = _normalized(job.description)
    if len(description) < 80:
        return None
    match = [_normalized(job.company), _normalized(job.title), sorted({_normalized(name) for name in job.locations}), description]
    return sha256(json.dumps(match, ensure_ascii=False).encode()).hexdigest()


def _same_role(first: JobData, second: JobData) -> bool:
    return bool(
        first.title and first.company and second.title and second.company
        and _normalized(first.title) == _normalized(second.title)
        and _normalized(first.company) == _normalized(second.company)
        and (
            not first.locations or not second.locations
            or {_normalized(value) for value in first.locations} == {_normalized(value) for value in second.locations}
        )
    )


class JobStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "jobs.sqlite3"
        self.directory = {
            entry.id: entry for entry in map(EmployerView.model_validate, json.loads(_DIRECTORY.read_text(encoding="utf-8")))
        }

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=2)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS discovery_sources (
                        id TEXT PRIMARY KEY, provider TEXT NOT NULL, board TEXT NOT NULL COLLATE NOCASE,
                        region TEXT NOT NULL, company TEXT NOT NULL, employer_group TEXT NOT NULL,
                        enabled INTEGER NOT NULL, status TEXT NOT NULL, owner TEXT, lease_until REAL,
                        last_checked REAL, last_complete REAL, next_allowed REAL,
                        etag TEXT, modified TEXT, UNIQUE(provider, region, board)
                    );
                    CREATE TABLE IF NOT EXISTS discovery_hosts (
                        host TEXT PRIMARY KEY, next_allowed REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS discovery_employers (
                        id TEXT PRIMARY KEY, enabled INTEGER NOT NULL, data TEXT
                    );
                    CREATE TABLE IF NOT EXISTS job_match_settings (
                        id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS jobs (
                        id TEXT PRIMARY KEY, status TEXT NOT NULL, expires_at REAL,
                        last_seen REAL NOT NULL, data TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_aliases (
                        id TEXT PRIMARY KEY, job_id TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS job_aliases_target ON job_aliases(job_id);
                    CREATE TABLE IF NOT EXISTS job_observations (
                        reference TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                        source_id TEXT NOT NULL, provider TEXT NOT NULL, external_id TEXT NOT NULL,
                        post_key TEXT, apply_key TEXT, fingerprint TEXT, data TEXT NOT NULL,
                        active INTEGER NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                        last_changed REAL NOT NULL, scan TEXT, UNIQUE(source_id, external_id)
                    );
                    CREATE INDEX IF NOT EXISTS job_observations_group ON job_observations(job_id);
                    CREATE INDEX IF NOT EXISTS job_observations_post ON job_observations(post_key);
                    CREATE INDEX IF NOT EXISTS job_observations_apply ON job_observations(apply_key);
                    CREATE INDEX IF NOT EXISTS job_observations_match ON job_observations(fingerprint);
                    CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(last_seen DESC, id);
                    CREATE INDEX IF NOT EXISTS job_observations_source_job ON job_observations(source_id, job_id);
                    CREATE TABLE IF NOT EXISTS job_dispositions (
                        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
                        state TEXT NOT NULL CHECK(state IN ('shortlisted','dismissed')),
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_saved_searches (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, data TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_shortlist_activity (
                        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
                        first_shortlisted REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_view_preferences (
                        id INTEGER PRIMARY KEY CHECK(id = 1), data TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS job_career_searches (
                        career_id TEXT PRIMARY KEY, data TEXT NOT NULL
                    );
                """)
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()
            finally:
                # sqlite3's transaction context does not close the connection.
                db.close()
        except (OSError, sqlite3.Error):
            raise JobError(503, "Job storage is unavailable.") from None

    @staticmethod
    def _source(db, source_id: str):
        row = db.execute("SELECT * FROM discovery_sources WHERE id = ?", (source_id,)).fetchone()
        if row is None:
            raise JobError(404, "Job source not found.")
        return row

    @staticmethod
    def _source_view(row) -> SourceView:
        status = row["status"]
        if status == "running" and row["lease_until"] <= time.time():
            status = "unavailable"
        return SourceView(
            **{key: row[key] for key in ("id", "provider", "board", "company", "employer_group", "region")},
            enabled=bool(row["enabled"]), status=status, last_checked=_time(row["last_checked"]),
            last_complete=_time(row["last_complete"]), next_allowed=_time(row["next_allowed"]),
            message=_HEALTH_MESSAGES.get(status),
        )

    def _employers(self, db) -> dict[str, EmployerView]:
        entries = self.directory.copy()
        for row in db.execute("SELECT id, enabled, data FROM discovery_employers"):
            entry = EmployerView.model_validate_json(row["data"]) if row["data"] else entries.get(row["id"])
            if entry:
                entries[entry.id] = entry.model_copy(update={"enabled": bool(row["enabled"])})
        return entries

    def employers(self) -> list[EmployerView]:
        with self._connection() as db:
            return sorted(self._employers(db).values(), key=lambda entry: entry.name.casefold())

    def board_candidates(self, employer_id: str) -> list[BoardReference]:
        with self._connection() as db:
            employer = self._employers(db).get(employer_id)
            if not employer or not employer.enabled:
                raise JobError(404, "Enabled employer not found.")
            rows = db.execute("""SELECT json_extract(data,'$.details.posting_url'),json_extract(data,'$.details.application_url')
                FROM jobs WHERE status<>'expired' AND json_extract(data,'$.details.company')=? COLLATE NOCASE
                ORDER BY last_seen DESC LIMIT 100""", (employer.name,))
            candidates = list(employer.boards)
            for link in [employer.career_url, *(link for row in rows for link in row)]:
                board = board_from_public_link(link)
                if board:
                    candidates.append(board)
            unique = {}
            for board in candidates:
                unique.setdefault((board.provider, board.region, board.board.casefold()), board)
            return list(unique.values())[:10]

    def add_employer(self, employer: EmployerInput) -> EmployerView:
        entry = EmployerView(id=uuid4().hex, **employer.model_dump())
        with self._connection(write=True) as db:
            entries = self._employers(db)
            if any(_normalized(item.name) == _normalized(entry.name) for item in entries.values()):
                raise JobError(409, "An employer with that name is already in the directory.")
            db.execute("INSERT INTO discovery_employers VALUES (?, 1, ?)", (entry.id, entry.model_dump_json()))
        return entry

    def set_employer_enabled(self, employer_id: str, enabled: bool) -> EmployerView:
        with self._connection(write=True) as db:
            employer = self._employers(db).get(employer_id)
            if employer is None:
                raise JobError(404, "Employer not found.")
            db.execute("""
                INSERT INTO discovery_employers VALUES (?, ?, NULL)
                ON CONFLICT(id) DO UPDATE SET enabled = excluded.enabled
            """, (employer_id, enabled))
            return employer.model_copy(update={"enabled": enabled})

    def _employer_enabled(self, db, row) -> bool:
        for employer in self._employers(db).values():
            if employer.enabled:
                continue
            if _normalized(employer.name) == _normalized(row["company"]) or any(
                board.provider == row["provider"] and board.region == row["region"]
                and board.board.casefold() == row["board"].casefold() for board in employer.boards
            ):
                return False
        return True

    def add_source(self, source: SourceInput) -> SourceView:
        if source.provider == "career_rss" and source.board not in CAREER_FEEDS:
            raise JobError(422, "Choose a supported employer feed from the directory.")
        source_id = str(uuid4())
        with self._connection(write=True) as db:
            existing = db.execute(
                "SELECT id FROM discovery_sources WHERE provider = ? AND region = ? AND board = ?",
                (source.provider, source.region, source.board),
            ).fetchone()
            if existing:
                raise JobError(409, "That job board is already configured.")
            db.execute("""
                INSERT INTO discovery_sources
                    (id, provider, board, company, employer_group, region, enabled, status)
                VALUES (?, ?, ?, ?, ?, ?, 1, 'never')
            """, (source_id, source.provider, source.board, source.company, source.employer_group, source.region))
            return self._source_view(self._source(db, source_id))

    def sources(self) -> list[SourceView]:
        with self._connection() as db:
            return [self._source_view(row) for row in db.execute(
                "SELECT * FROM discovery_sources ORDER BY company COLLATE NOCASE, provider, board"
            )]

    def recent_source_postings(self, source_id, since):
        with self._connection() as db:
            rows = db.execute("""SELECT data FROM job_observations WHERE source_id=? AND last_seen>=?
                ORDER BY last_seen DESC LIMIT 500""", (source_id, since))
            return [JobData.model_validate_json(row["data"]) for row in rows]

    def update_source(self, source_id: str, changes: SourceUpdate) -> SourceView:
        with self._connection(write=True) as db:
            row = self._source(db, source_id)
            company = changes.company or row["company"]
            if company != row["company"]:
                db.execute("UPDATE discovery_sources SET etag = NULL, modified = NULL WHERE id = ?", (source_id,))
            db.execute("""
                UPDATE discovery_sources SET enabled = ?, company = ?, employer_group = ?
                WHERE id = ?
            """, (changes.enabled, company, changes.employer_group or row["employer_group"], source_id))
            return self._source_view(self._source(db, source_id))

    def claim(self, source_id: str) -> tuple[SourceView, str, dict[str, str]]:
        with self._connection(write=True) as db:
            row = self._source(db, source_id)
            now = time.time()
            if not row["enabled"]:
                raise JobError(409, "Enable this source before refreshing it.")
            if not self._employer_enabled(db, row):
                raise JobError(409, "Enable the employer before refreshing this source.")
            if row["lease_until"] is not None and row["lease_until"] > now:
                raise JobError(409, "This source is already refreshing.")
            if row["next_allowed"] is not None and row["next_allowed"] > now:
                raise JobError(429, "This source is cooling down. Try again after its next refresh time.")
            source = self._source_view(row)
            host = SOURCES[source.provider].host(source)
            host_row = db.execute("SELECT next_allowed FROM discovery_hosts WHERE host = ?", (host,)).fetchone()
            if host_row and host_row["next_allowed"] > now + _HOST_INTERVAL:
                raise JobError(429, "The provider is cooling down. Try again later.")
            owner = uuid4().hex
            db.execute("""
                UPDATE discovery_sources SET status = 'running', owner = ?, lease_until = ? WHERE id = ?
            """, (owner, now + _REFRESH_TIMEOUT + 5, source_id))
            validators = {name: row[key] for name, key in (
                ("If-None-Match", "etag"), ("If-Modified-Since", "modified"),
            ) if row[key] is not None}
            return source, owner, validators

    def pace(self, source_id: str, owner: str, host: str) -> float:
        with self._connection(write=True) as db:
            row = self._source(db, source_id)
            now = time.time()
            if not row["enabled"] or row["owner"] != owner or row["lease_until"] <= now or not self._employer_enabled(db, row):
                raise SourceFailure("paused")
            host_row = db.execute("SELECT next_allowed FROM discovery_hosts WHERE host = ?", (host,)).fetchone()
            if host_row and host_row["next_allowed"] > now:
                wait = host_row["next_allowed"] - now
                if wait > _HOST_INTERVAL:
                    raise SourceFailure("rate_limited", wait)
                return wait
            db.execute("INSERT OR REPLACE INTO discovery_hosts VALUES (?, ?)", (host, now + _HOST_INTERVAL))
            return 0

    @staticmethod
    def _upsert(db, source_id: str, provider: str, external_id: str, job: JobData, now: float, scan: str):
        existing = db.execute(
            "SELECT * FROM job_observations WHERE source_id = ? AND external_id = ?",
            (source_id, external_id),
        ).fetchone()
        post_key = canonical_job_url(job.posting_url)
        apply_key = canonical_job_url(job.application_url)
        fingerprint = _fingerprint(job)
        candidates = db.execute("""
            SELECT job_id, post_key, apply_key, fingerprint, source_id, data FROM job_observations
            WHERE post_key IN (?, ?) OR apply_key IN (?, ?)
                OR (fingerprint = ? AND source_id <> ?)
            ORDER BY job_id
        """, (post_key, apply_key, post_key, apply_key, fingerprint, source_id)).fetchall()
        matches = list(dict.fromkeys(
            row["job_id"] for row in candidates
            if (post_key is not None and post_key == row["post_key"])
            or (fingerprint is not None and fingerprint == row["fingerprint"] and source_id != row["source_id"])
            or ((post_key is None or row["post_key"] is None) and _same_role(job, JobData.model_validate_json(row["data"])))
        ))
        added = not existing and not matches
        if existing:
            job_id = existing["job_id"]
        elif matches:
            job_id = matches[0]
        else:
            job_id = str(uuid4())
            db.execute("INSERT INTO jobs VALUES (?, 'unknown', NULL, ?, '{}')", (job_id, now))
        for duplicate in matches:
            if duplicate != job_id:
                db.execute("UPDATE job_observations SET job_id = ? WHERE job_id = ?", (job_id, duplicate))
                db.execute("""
                    INSERT INTO job_shortlist_activity SELECT ?, MIN(first_shortlisted) FROM (
                        SELECT first_shortlisted FROM job_shortlist_activity WHERE job_id IN (?,?)
                        UNION ALL SELECT updated_at FROM job_dispositions WHERE job_id IN (?,?) AND state='shortlisted'
                    ) HAVING COUNT(*) > 0
                    ON CONFLICT(job_id) DO UPDATE SET first_shortlisted=MIN(first_shortlisted, excluded.first_shortlisted)
                """, (job_id, job_id, duplicate, job_id, duplicate))
                db.execute("""
                    INSERT INTO job_dispositions(job_id, state, updated_at)
                    SELECT ?, state, updated_at FROM job_dispositions WHERE job_id = ?
                    ON CONFLICT(job_id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at
                    WHERE excluded.updated_at >= job_dispositions.updated_at
                """, (job_id, duplicate))
                db.execute("UPDATE job_aliases SET job_id = ? WHERE job_id = ?", (job_id, duplicate))
                db.execute("INSERT INTO job_aliases VALUES (?, ?)", (duplicate, job_id))
                db.execute("DELETE FROM jobs WHERE id = ?", (duplicate,))
        data = job.model_dump_json()
        changed = existing is None or existing["data"] != data or not existing["active"]
        db.execute("""
            INSERT INTO job_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(source_id, external_id) DO UPDATE SET
                post_key = excluded.post_key, apply_key = excluded.apply_key, fingerprint = excluded.fingerprint,
                data = excluded.data, active = 1, last_seen = excluded.last_seen,
                last_changed = excluded.last_changed, scan = excluded.scan
        """, (
            existing["reference"] if existing else str(uuid4()), job_id, source_id, provider, external_id,
            post_key, apply_key, fingerprint, data, existing["first_seen"] if existing else now, now,
            now if changed else existing["last_changed"], scan,
        ))
        return job_id, added, changed and not added

    @staticmethod
    def _rebuild(db, job_id: str, now: float) -> None:
        rows = db.execute("""
            SELECT * FROM job_observations WHERE job_id = ?
            ORDER BY CASE WHEN active = 0 THEN 4 WHEN source_id LIKE 'cloud:%' THEN 3 WHEN provider = 'manual' THEN 2
                WHEN provider IN ('github', 'career_rss') THEN 1 ELSE 0 END,
                last_changed DESC, reference
        """, (job_id,)).fetchall()
        if not rows:
            return
        fields, field_sources, provenance = {}, {}, []
        ats = False
        local_manual = False
        local_ats = False
        deadlines, manual_deadlines = [], []
        for row in rows:
            details = JobData.model_validate_json(row["data"])
            deadline = details.deadline.timestamp() if details.deadline else None
            if row["provider"] in ("manual", "career_rss"):
                manual_deadlines.append(deadline)
                local_manual = local_manual or not row["source_id"].startswith("cloud:")
            else:
                ats = True
                local_ats = local_ats or not row["source_id"].startswith("cloud:")
                if row["active"]:
                    deadlines.append(deadline)
            for key, value in details.model_dump(mode="json").items():
                if value not in (None, "", []) and key not in fields:
                    fields[key], field_sources[key] = value, row["reference"]
            provenance.append(Observation(
                **{key: row[key] for key in ("reference", "provider", "source_id", "external_id")},
                active=bool(row["active"]),
                first_seen=_time(row["first_seen"]), last_seen=_time(row["last_seen"]),
                last_changed=_time(row["last_changed"]), posting_url=details.posting_url,
                application_url=details.application_url,
            ))
        base = ("open" if deadlines else "expired") if ats else "unknown"
        if not deadlines and local_manual and not local_ats:
            base = "unknown"
        dates = deadlines if ats else manual_deadlines
        expires = max(dates) if dates and None not in dates else None
        view = JobView(
            id=job_id, details=JobData.model_validate(fields),
            status="expired" if expires is not None and expires <= now else base,
            observations=provenance, field_sources=field_sources,
        )
        db.execute("UPDATE jobs SET status = ?, expires_at = ?, last_seen = ?, data = ? WHERE id = ?", (
            base, expires, max(row["last_seen"] for row in rows), view.model_dump_json(), job_id,
        ))

    def manual(self, job: ManualJob) -> JobView:
        normalized = JobData.model_validate(job.model_dump(exclude={"platform"}))
        url = canonical_job_url(job.posting_url) or canonical_job_url(job.application_url)
        exclude = {"requirements"} if normalized.requirements is None else None
        key = sha256((url or normalized.model_dump_json(exclude=exclude)).encode()).hexdigest()
        now = time.time()
        with self._connection(write=True) as db:
            source = f"{_MANUAL_SOURCE}:{job.platform}" if job.platform else _MANUAL_SOURCE
            job_id, _, _ = self._upsert(db, source, "manual", key, normalized, now, uuid4().hex)
            self._rebuild(db, job_id, now)
            return self._job(db, job_id, now)

    def finish(self, source: SourceView, owner: str, posts: list[tuple[str, JobData]], *,
               status: RefreshStatus, skipped: int, etag=None, modified=None, retry_after: float = 0,
               summary_only: bool = False) -> RefreshResult:
        with self._connection(write=True) as db:
            row = self._source(db, source.id)
            now = time.time()
            if row["owner"] != owner or row["lease_until"] <= now:
                return RefreshResult(source=self._source_view(row))
            if not row["enabled"] or row["company"] != source.company or not self._employer_enabled(db, row):
                status, posts = "paused", []
            if retry_after:
                host = SOURCES[source.provider].host(source)
                db.execute("""
                    INSERT INTO discovery_hosts VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET
                        next_allowed = MAX(next_allowed, excluded.next_allowed)
                """, (host, now + retry_after))
            affected = set()
            added = updated = closed = 0
            prior = {item["external_id"]: item["data"] for item in db.execute(
                "SELECT external_id,data FROM job_observations WHERE source_id=?", (source.id,)
            )} if summary_only else {}
            for external_id, job in posts:
                if external_id in prior:
                    previous = JobData.model_validate_json(prior[external_id])
                    job = JobData.model_validate({**previous.model_dump(), **job.model_dump(exclude_none=True, exclude_defaults=True)})
                group, new, change = self._upsert(db, source.id, source.provider, external_id, job, now, owner)
                affected.add(group)
                added += int(new)
                updated += int(change)
            if status == "complete" and source.provider != "career_rss":
                missing = db.execute("""
                    UPDATE job_observations SET active = 0, last_changed = ?
                    WHERE source_id = ? AND active = 1 AND scan <> ? RETURNING job_id
                """, (now, source.id, owner)).fetchall()
                closed = len(missing)
                affected.update(item["job_id"] for item in missing)
            for job_id in affected:
                self._rebuild(db, job_id, now)
            db.execute("""
                UPDATE discovery_sources SET
                    status = ?, owner = NULL, lease_until = NULL, last_checked = ?, next_allowed = ?,
                    last_complete = CASE WHEN ? THEN ? ELSE last_complete END,
                    etag = ?, modified = ? WHERE id = ?
            """, (
                status, now, now + max(86400 if source.provider == "github" else _REFRESH_INTERVAL, retry_after),
                status in ("complete", "unchanged"), now,
                row["etag"] if status == "unchanged" else etag if status == "complete" else None,
                row["modified"] if status == "unchanged" else modified if status == "complete" else None,
                source.id,
            ))
            return RefreshResult(
                source=self._source_view(self._source(db, source.id)), received=len(posts),
                added=added, updated=updated, closed=closed, skipped=skipped,
            )

    @staticmethod
    def _job(db, job_id: str, now: float) -> JobView:
        row = db.execute(f"SELECT data, {_STATUS_SQL} AS effective FROM jobs WHERE id = ?", (now, job_id)).fetchone()
        if row is None:
            raise JobError(404, "Job not found.")
        result = JobView.model_validate_json(row["data"])
        result.status = row["effective"]
        return result

    def get(self, job_id: str) -> JobView:
        with self._connection() as db:
            return self._job(db, job_id, time.time())

    def identity(self, job_id: str) -> tuple[JobView, list[str]]:
        """Resolve a listing and its previously merged identifiers in one read."""
        with self._connection() as db:
            db.execute("BEGIN")
            alias = db.execute("SELECT job_id FROM job_aliases WHERE id = ?", (job_id,)).fetchone()
            job = self._job(db, alias["job_id"] if alias else job_id, time.time())
            aliases = [row["id"] for row in db.execute("SELECT id FROM job_aliases WHERE job_id = ?", (job.id,))]
            return job, aliases

    def browse(self, limit: int, offset: int, status: JobStatus | None) -> list[JobSummary]:
        with self._connection() as db:
            rows = db.execute(f"""
                SELECT * FROM (
                    SELECT id, data, last_seen, {_STATUS_SQL} AS effective FROM jobs
                ) WHERE (? IS NULL OR effective = ?) ORDER BY last_seen DESC, id LIMIT ? OFFSET ?
            """, (time.time(), status, status, limit, offset)).fetchall()
        summaries = []
        for row in rows:
            details = JobView.model_validate_json(row["data"])
            summaries.append(JobSummary(
                id=row["id"], title=details.details.title, company=details.details.company,
                locations=details.details.locations, status=row["effective"], last_seen=_time(row["last_seen"]),
                observation_count=len(details.observations),
            ))
        return summaries

    def catalogue(self) -> dict[str, int]:
        with self._connection() as db:
            result = dict.fromkeys(("open", "unknown", "expired"), 0)
            result.update(dict(db.execute(f"SELECT {_STATUS_SQL} AS effective, COUNT(*) FROM jobs GROUP BY effective", (time.time(),))))
            result["enabled_sources"] = db.execute("SELECT COUNT(*) FROM discovery_sources WHERE enabled = 1").fetchone()[0]
            return result

    def matching_settings(self) -> str | None:
        with self._connection() as db:
            row = db.execute("SELECT data FROM job_match_settings WHERE id = 1").fetchone()
            return row["data"] if row else None

    def save_matching_settings(self, data: str) -> None:
        with self._connection(write=True) as db:
            db.execute("INSERT OR REPLACE INTO job_match_settings VALUES (1, ?)", (data,))

    def matching_candidates(self, timestamp: float, *, include_expired: bool, recent_limit: int = -1):
        with self._connection() as db:
            yield from db.execute(f"""
                SELECT id, json_extract(data, '$.details') AS details, {_STATUS_SQL} AS effective
                FROM jobs WHERE ? OR ({_STATUS_SQL}) <> 'expired'
                ORDER BY last_seen DESC, id LIMIT ?
            """, (timestamp, include_expired, timestamp, recent_limit))

    def discovered_count(self, start, end):
        with self._connection() as db:
            return db.execute("""SELECT COUNT(*) FROM (SELECT job_id FROM job_observations WHERE provider <> 'manual'
                GROUP BY job_id HAVING MIN(first_seen) >= ? AND MIN(first_seen) < ?)""", (start, end)).fetchone()[0]

    def opportunity_candidates(self, timestamp: float, search: OpportunitySearch, *,
                               ids: tuple[str, ...] = (), window: tuple[int, int] | None = None,
                               discovery_window: tuple[float, float] | None = None):
        predicates, parameters = [], [timestamp]
        def within(clause, *values):
            predicates.append(clause)
            parameters.extend(values)

        if ids:
            within(f"j.id IN ({','.join('?' for _ in ids)})", *ids)
        if discovery_window:
            within("""j.id IN (SELECT job_id FROM job_observations WHERE provider <> 'manual'
                GROUP BY job_id HAVING MIN(first_seen) >= ? AND MIN(first_seen) < ?)""", *discovery_window)
        if search.status:
            within(f"({_STATUS_SQL}) = ?", timestamp, search.status)
        if search.view == "active":
            within("d.state IS NOT 'dismissed'")
            if search.status is None and search.eligibility != "ineligible":
                within(f"({_STATUS_SQL}) <> 'expired'", timestamp)
        elif search.view != "all":
            within("d.state = ?", search.view)
        if search.source_id:
            within("EXISTS (SELECT 1 FROM job_observations o WHERE o.job_id = j.id AND o.source_id = ?)", str(search.source_id))
        if search.location:
            location = _normalized(search.location)
            within("""(instr(normalize(json_extract(j.data, '$.details.locations')), ?) > 0
                OR instr(normalize(json_extract(j.data, '$.details.requirements.countries')), ?) > 0)""", location, location)
        for field, value in (("company", search.company), ("employment_type", search.employment_type)):
            if field == "employment_type" and _normalized(value) in {"intern", "internship"}:
                within("is_internship(json_extract(j.data, '$.details.employment_type'), json_extract(j.data, '$.details.title'))")
            elif value:
                within(f"instr(normalize(json_extract(j.data, '$.details.{field}')), ?) > 0", _normalized(value))
        if search.workplace:
            within("json_extract(j.data, '$.details.workplace_type') = ?", search.workplace)
        document = " || ' ' || ".join(
            f"coalesce(json_extract(j.data, '$.details.{field}'), '')"
            for field in ("title", "company", "locations", "description")
        )
        words = tuple(dict.fromkeys(_normalized(search.query).split()))
        if words:
            within(f"has_keywords({document})")
        where = " AND ".join(predicates) or "1"
        with self._connection() as db:
            db.create_function("normalize", 1, lambda value: _normalized(value or ""), deterministic=True)
            db.create_function("is_internship", 2, internship_listing, deterministic=True)
            def has_keywords(value: str) -> bool:
                normalized = _normalized(value)
                return all(word in normalized for word in words)
            db.create_function("has_keywords", 1, has_keywords, deterministic=True)
            if window is not None:
                limit, offset = window
                # Rank-independent sorts page job IDs in SQLite before loading match inputs.
                order = "normalize(json_extract(j.data, '$.details.title')), j.id" if search.sort == "title" else "j.last_seen DESC, j.id"
                db.execute("BEGIN")
                total = db.execute(
                    f"SELECT count(*) FROM jobs j LEFT JOIN job_dispositions d ON d.job_id = j.id WHERE {where}",
                    parameters[1:],
                ).fetchone()[0]
                rows = db.execute(f"""
                    SELECT j.id, json_extract(j.data, '$.details') AS details, {_STATUS_SQL} AS effective,
                           j.last_seen, coalesce(d.state, 'new') AS disposition
                    FROM jobs j LEFT JOIN job_dispositions d ON d.job_id = j.id
                    WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?
                """, [*parameters, limit, offset])
                yield total
                yield from rows
                return
            rows = db.execute(f"""
                SELECT j.id, json_extract(j.data, '$.details') AS details, {_STATUS_SQL} AS effective,
                       j.last_seen, coalesce(d.state, 'new') AS disposition
                FROM jobs j LEFT JOIN job_dispositions d ON d.job_id = j.id
                WHERE {where}
            """, parameters)
            yield from rows

    def dispositions(self, ids: list[str], state: Disposition) -> int:
        with self._connection(write=True) as db:
            placeholders = ",".join("?" for _ in ids)
            existing = [row[0] for row in db.execute(f"SELECT id FROM jobs WHERE id IN ({placeholders})", ids)]
            db.executemany("""INSERT OR IGNORE INTO job_shortlist_activity
                SELECT job_id,updated_at FROM job_dispositions WHERE job_id=? AND state='shortlisted'""",
                           [(job_id,) for job_id in existing])
            if state == "new":
                db.executemany("DELETE FROM job_dispositions WHERE job_id = ?", [(job_id,) for job_id in existing])
            else:
                now = time.time()
                db.executemany("""
                    INSERT INTO job_dispositions VALUES (?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at
                """, [(job_id, state, now) for job_id in existing])
                if state == "shortlisted":
                    db.executemany("INSERT OR IGNORE INTO job_shortlist_activity VALUES (?,?)",
                                   [(job_id, now) for job_id in existing])
            return len(existing)

    def is_shortlisted(self, job_id: str) -> bool:
        with self._connection() as db:
            return db.execute(
                "SELECT 1 FROM job_dispositions WHERE job_id = ? AND state = 'shortlisted'", (job_id,),
            ).fetchone() is not None

    def opportunity_preferences(self, search: OpportunitySearch | None = None, *, career_id=None) -> OpportunitySearch:
        with self._connection(write=search is not None) as db:
            if career_id:
                if search is not None:
                    db.execute("INSERT OR REPLACE INTO job_career_searches VALUES (?,?)", (str(career_id), search.model_dump_json()))
                    return search
                scoped = db.execute("SELECT data FROM job_career_searches WHERE career_id=?", (str(career_id),)).fetchone()
                if scoped:
                    return OpportunitySearch.model_validate_json(scoped["data"])
            if search is not None:
                db.execute("INSERT OR REPLACE INTO job_view_preferences VALUES (1, ?)", (search.model_dump_json(),))
                return search
            row = db.execute("SELECT data FROM job_view_preferences WHERE id = 1").fetchone()
            return OpportunitySearch.model_validate_json(row["data"]) if row else OpportunitySearch()

    def saved_searches(self) -> list[dict]:
        with self._connection() as db:
            return [{"id": row["id"], "name": row["name"], "search": OpportunitySearch.model_validate_json(row["data"])}
                    for row in db.execute("SELECT * FROM job_saved_searches ORDER BY name, id")]

    def save_search(self, name: str, search: OpportunitySearch) -> dict:
        with self._connection(write=True) as db:
            row = db.execute("SELECT id FROM job_saved_searches WHERE name = ?", (name,)).fetchone()
            if row is None and db.execute("SELECT count(*) FROM job_saved_searches").fetchone()[0] >= 50:
                raise JobError(409, "Remove a saved search before adding another.")
            search_id = row["id"] if row else str(uuid4())
            db.execute("INSERT OR REPLACE INTO job_saved_searches VALUES (?, ?, ?)", (search_id, name, search.model_dump_json()))
            return {"id": search_id, "name": name, "search": search}

    def delete_search(self, search_id: str) -> bool:
        with self._connection(write=True) as db:
            return db.execute("DELETE FROM job_saved_searches WHERE id = ?", (search_id,)).rowcount == 1


class JobDiscovery:
    def __init__(self, store: JobStore, *, stopped: Callable[[], bool], transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.store = store
        self.stopped = stopped
        self.transport = transport

    async def refresh(self, source_id: str, *, guard: Callable[[], None] | None = None) -> RefreshResult:
        if self.stopped():
            raise JobError(409, "Emergency stop is engaged.")
        source, owner, validators = self.store.claim(source_id)
        source_adapter = SOURCES[source.provider]
        posts = []
        skipped = 0
        etag = modified = None
        status: RefreshStatus = "partial"
        retry_after = 0
        summary_only = False

        async def before_request(host: str) -> None:
            while True:
                if self.stopped():
                    raise SourceFailure("paused")
                wait = self.store.pace(source.id, owner, host)
                if not wait:
                    if guard:
                        guard()
                    return
                await asyncio.sleep(wait)

        try:
            async with asyncio.timeout(_REFRESH_TIMEOUT), httpx.AsyncClient(
                transport=self.transport, follow_redirects=False, trust_env=False,
                timeout=REQUEST_TIMEOUT, headers={"Accept": "application/json", "User-Agent": "FRIDAY Job Discovery"},
            ) as client:
                async for page in source_adapter.pages(source, client, before_request, validators):
                    posts.extend(page.jobs)
                    skipped += page.skipped
                    summary_only |= page.summary_only
                    if page.unchanged:
                        status = "unchanged"
                    elif page.complete and not skipped:
                        status, etag, modified = "complete", page.etag, page.modified
        except SourceFailure as error:
            status = error.status if not posts or error.status in ("rate_limited", "restricted", "paused") else "partial"
            retry_after = error.retry_after
        except TimeoutError:
            status = "partial" if posts else "timeout"
        except asyncio.CancelledError:
            self.store.finish(source, owner, [], status="paused", skipped=0)
            raise
        except Exception:
            self.store.finish(source, owner, [], status="paused", skipped=0)
            raise
        if self.stopped():
            status, posts = "paused", []
        return self.store.finish(
            source, owner, posts, status=status, skipped=skipped,
            etag=etag, modified=modified, retry_after=retry_after, summary_only=summary_only,
        )
