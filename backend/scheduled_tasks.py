"""Existing local and read-only operations available to the scheduler."""

import asyncio
import os
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from backend.application_analytics import AnalyticsQuery
from backend.job_models import JobError, JobRequirements, OpportunitySearch
from backend.job_matching import _COMMON_COUNTRIES, _countries, _country
from backend.resume_preparation import PreparationScope
from backend.resume_templates import TemplateError
from backend.scheduler import Result
from backend.vault import VaultError


def next_discovery(at, interval, postings):
    """Prefer recurring UTC peaks per source and inferred posting region."""
    regions = defaultdict(set)
    for job in postings:
        posted = job.posting_date
        if not posted or not at - 28 * 86400 <= posted.timestamp() <= at:
            continue
        stamp = posted.astimezone(UTC)
        if not (stamp.hour or stamp.minute or stamp.second):
            continue  # Date-only board metadata is normalized to midnight.
        countries, _ = _countries(job, job.requirements or JobRequirements(), set(_COMMON_COUNTRIES))
        for name in countries or {"unknown"}:
            regions[name].add(stamp)
    peaks = set()
    for times in regions.values():
        counts = Counter(stamp.hour for stamp in times)
        for hour, count in counts.items():
            dates = {stamp.date() for stamp in times if stamp.hour == hour}
            if len(times) >= 6 and len(dates) >= 3 and count >= max(3, len(times) / 4):
                peaks.add(hour)
    baseline = at + interval
    if not peaks:
        return baseline
    earliest = at + max(300, interval / 2)
    start_hour = datetime.fromtimestamp(earliest, UTC).replace(minute=0, second=0, microsecond=0)
    for offset in range(25):
        hour = start_hour + timedelta(hours=offset)
        if hour.hour in peaks:
            return min(at + interval * 2, max(earliest, hour.timestamp()))
    return baseline


def handlers(discovery, workspace, gmail, interviews, outreach, preparation, external=None, *, learning=None, analytics=None):
    jobs = workspace.jobs
    cloud_boards = set(os.environ.get("FRIDAY_CLOUD_MANAGED_BOARDS", "").lower().split(","))
    cloud_boards = {board.strip() for board in cloud_boards if board.strip()}

    def cloud_managed(source):
        region = "-eu" if source.provider == "lever" and source.region == "eu" else ""
        return f"{source.provider}{region}:{source.board.lower()}" in cloud_boards

    def outcome_sources(at):
        if not learning or not analytics or not learning.settings()["enabled"]:
            return set()
        careers = preparation.tailoring.configured_careers()
        enabled = {str(career.id) for career in careers
                   if learning.effective("discovery_strategy", career.id, "discovery") == "outcome_assisted"}
        if not enabled:
            return set()
        moment = datetime.fromtimestamp(at, UTC)
        report = analytics.report(AnalyticsQuery(start=moment.date() - timedelta(days=89), end=moment.date()),
                                  now=moment, include_inventory=False)
        return {item["value"] for item in report["strategy_evidence"]
                if item["career_id"] in enabled and item["dimension"] == "source"}

    async def discover(guard, scheduler):
        at = scheduler.now()
        settings = scheduler.settings()
        interval = settings.tasks["discovery"].minutes * 60
        sources = [source for source in jobs.sources() if source.enabled and not cloud_managed(source)]
        with scheduler._db() as db:
            prior = dict(db.execute("SELECT source,due FROM source_runs"))
        schedule = {source.id: max(prior.get(source.id, 0), source.next_allowed.timestamp() if source.next_allowed else 0)
                    for source in sources}
        relevance = {}
        if settings.adaptive_discovery and sources:
            preferences = workspace.matching.context(datetime.fromtimestamp(at, UTC).date(), private=False).preferences
            countries = {_country(name): weight for name, weight in preferences.preferred_country_weights.items()}
            industries = {name.casefold() for name in preferences.industries}
            relevance = {
                entry.name.casefold(): max((countries.get(_country(market), 0) for market in entry.markets), default=0)
                + bool(industries.intersection(name.casefold() for name in entry.industries))
                for entry in jobs.employers()
            }
        due_sources = [source for source in sources if schedule[source.id] <= at]
        guard()
        try:
            preferred_sources = await asyncio.to_thread(outcome_sources, at) if len(due_sources) > 3 else set()
        except (JobError, TemplateError, VaultError):
            preferred_sources = set()
        pending = sorted(due_sources, key=lambda source: (
            schedule[source.id] // 3600,
            source.status in {"restricted", "invalid", "timeout", "unavailable", "rate_limited"},
            -relevance.get(source.company.casefold(), 0), source.provider not in preferred_sources,
            schedule[source.id], source.id,
        ))
        added, failures = 0, 0
        for source in pending[:3]:
            guard()
            try:
                result = await discovery.refresh(source.id, guard=guard)
                added += result.added
                result_status = result.source.status
                gate = result.source.next_allowed.timestamp() if result.source.next_allowed else 0
            except JobError:
                result_status, gate = "unavailable", at + 300
            now = scheduler.now()
            if result_status in {"complete", "unchanged"}:
                postings = jobs.recent_source_postings(source.id, now - 28 * 86400) if settings.adaptive_discovery else []
                due = next_discovery(now, interval, postings)
            else:
                failures += 1
                due = now + min(interval, 900) if result_status in {"unavailable", "timeout", "partial", "rate_limited"} else now + interval
            schedule[source.id] = max(gate, due)
            guard()
            with scheduler._db(write=True) as db:
                db.execute("INSERT OR REPLACE INTO source_runs VALUES (?,?)", (source.id, schedule[source.id]))
        guard()
        if pending or cloud_boards:
            criteria = jobs.opportunity_preferences().model_copy(update={"sort": "fit"})
            page = await asyncio.to_thread(workspace.search, criteria, 25, 0, private=False)
            guard()
            with scheduler._db(write=True) as db:
                db.execute("DELETE FROM ranked_jobs")
                db.executemany("INSERT INTO ranked_jobs VALUES (?,?,?,?)",
                               [(index, str(item.id), item.score, scheduler.now()) for index, item in enumerate(page.items)])
        now = scheduler.now()
        following = max(now + 300, min(schedule.values())) if schedule else now + interval
        return Result(count=added, status="partial" if failures else "complete" if pending else "idle", next_at=following)

    async def monitor(guard, scheduler):
        connection = gmail.connection()
        if not connection or not connection.refresh_token:
            return Result(status="idle")
        result = await gmail.sync(guard=guard)
        return Result(count=result["recruitment"], next_at=scheduler.now() + 300 if result["more"] else None)

    def notice_items(scheduler, guard):
        at = scheduler.now()
        candidates = []

        def window(kind, identifier, due):
            if at - 86400 <= due <= at + 3 * 86400:
                candidates.append((kind, str(identifier), due))

        guard()
        calendar = interviews.dashboard()
        for item in calendar["items"]:
            if item["status"] != "cancelled":
                event = item["published"] or item["event"]
                window(event.kind, item["application_id"], event.start.timestamp())
        for source in calendar["sources"]:
            if not source["application_id"]:
                continue
            for date in source["dates"]:
                if date["timezone_confirmed"] and date["kind"] in source["available_types"]:
                    try:
                        due = datetime.fromisoformat(date["value"]).timestamp()
                    except ValueError:
                        continue
                    window(date["kind"], source["application_id"], due)
        guard()
        for reminder in outreach.overview()["reminders"]:
            candidates.append(("follow_up", reminder["id"], datetime.fromisoformat(reminder["due_at"]).timestamp()))
        shortlist = workspace.search(OpportunitySearch(view="shortlisted", show_filtered=True), 50, 0, private=False)
        for item in shortlist.items:
            try:
                deadline = jobs.get(str(item.id)).details.deadline
            except JobError:
                continue
            if deadline:
                window("job_deadline", item.id, deadline.timestamp())
        if external:
            with external.apps._db() as db:
                imported = db.execute("""SELECT a.id,a.job_id FROM external_applications x
                    JOIN applications a ON a.id=x.application_id ORDER BY a.created DESC LIMIT 50""").fetchall()
            for record in imported:
                job, _ = external.apps._job(record)
                if job and job.details.deadline:
                    window("deadline", record["id"], job.details.deadline.timestamp())
        guard()
        with scheduler._db(write=True) as db:
            db.execute("DELETE FROM current_alerts")
            return Result(count=sum(scheduler.alert(db, *item) for item in candidates))

    async def alerts(guard, scheduler):
        if external:
            await asyncio.to_thread(external.check_due, guard, datetime.fromtimestamp(scheduler.now(), UTC))
        return await asyncio.to_thread(notice_items, scheduler, guard)

    def drafts(scheduler, guard):
        guard()
        settings = scheduler.settings()
        ranked = workspace.search(OpportunitySearch(view="shortlisted"), 20, 0, private=False)
        ids = [item.id for item in ranked.items if item.status != "expired" and item.eligibility != "ineligible"
               and item.score >= settings.minimum_fit]
        if not ids:
            return Result(status="idle")
        targets = {}
        if learning and learning.settings()["enabled"]:
            at = scheduler.now()
            urgency = {}
            strategies = {}
            for identifier in ids:
                guard()
                target = preparation.plan(PreparationScope(job_ids=[identifier]))[0]
                targets[identifier] = target
                if target.issue:
                    continue
                if target.career_id not in strategies:
                    strategies[target.career_id] = learning.effective("preparation_strategy", target.career_id, "preparation")
                if strategies[target.career_id] == "deadline_first":
                    try:
                        deadline = jobs.get(str(identifier)).details.deadline
                    except JobError:
                        continue
                    if deadline and at < deadline.timestamp() <= at + 3 * 86400:
                        urgency[identifier] = deadline.timestamp()
            ids.sort(key=lambda identifier: urgency.get(identifier, float("inf")))
        created, failures = 0, 0
        for identifier in ids:
            guard()
            target = targets.get(identifier) or preparation.plan(PreparationScope(job_ids=[identifier]))[0]
            if target.issue:
                continue
            key = sha256(target.model_dump_json().encode()).hexdigest()
            with scheduler._db() as db:
                if db.execute("SELECT 1 FROM preparation_keys WHERE key=?", (key,)).fetchone():
                    continue
            try:
                draft_id, _ = preparation.prepare_text(target, guard)
                preparation.letters.ensure(draft_id, guard)
            except (TemplateError, VaultError, JobError):
                guard()
                failures += 1
            else:
                with scheduler._db(write=True) as db:
                    db.execute("INSERT OR IGNORE INTO preparation_keys VALUES (?)", (key,))
                created += 1
            if created + failures >= 2:
                break
        return Result(count=created, status="partial" if failures else "complete" if created else "idle")

    async def prepare(guard, scheduler):
        return await asyncio.to_thread(drafts, scheduler, guard)

    return {"discovery": discover, "gmail": monitor, "alerts": alerts, "preparation": prepare}


def alert_titles(applications, alerts):
    with applications._db() as db:
        for alert in alerts:
            if alert.get("kind") in {None, "job_deadline"}:
                try:
                    job = applications.workspace.jobs.get(alert["target"])
                except JobError:
                    continue
            else:
                row = db.execute("SELECT job_id FROM applications WHERE id=?", (alert["target"],)).fetchone()
                job, _ = applications._job(row) if row else (None, [])
            if job:
                alert["title"] = job.details.title
