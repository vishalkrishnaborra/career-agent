"""Local application analytics computed from recorded listing and application events."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from math import sqrt
from statistics import median
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field, model_validator

from backend.applications import ApplicationData
from backend.job_models import JobView
from backend.resume_templates import TemplateError, TemplateModel

Dimension = Literal["career", "role", "region", "industry", "employer", "source", "resume", "strategy"]
DIMENSIONS = ("career", "role", "region", "industry", "employer", "source", "resume", "strategy")
STAGES = ("discovered", "shortlisted", "prepared", "submitted", "acknowledged", "interviewed", "rejected", "offered")
RESPONSES = {"recruiter", "assessment", "interview", "rejected", "offer"}
MAIL_STAGES = {"acknowledged": "acknowledged", "interview": "interviewed", "rejected": "rejected", "offer": "offered"}
HORIZON = timedelta(days=30)
MIN_GROUP = 10


class AnalyticsQuery(TemplateModel):
    start: date
    end: date
    career_id: UUID | None = None
    group: Dimension = "career"
    filters: dict[Dimension, str] = Field(default_factory=dict, max_length=8)

    @model_validator(mode="after")
    def bounds(self):
        if self.start > self.end or self.end == date.max or (self.end - self.start).days > 730:
            raise ValueError("Select a date range of up to 731 days.")
        if any(len(value) > 6000 for value in self.filters.values()):
            raise ValueError("Check the comparison filters.")
        return self


class SubmissionEvidence(TemplateModel):
    career_id: UUID | None = None
    region: str | None = None
    resume: str | None = None
    strategy: str | None = None


def record_submission_context(apps, db, row, data, *, used_resume=False):
    snapshot = SubmissionEvidence(career_id=data.career_id, region=data.country)
    if used_resume and data.resume:
        scope = data.resume
        with apps.tailoring._db() as drafts:
            draft = apps.tailoring._draft(drafts, scope.draft_id)
            content = apps.tailoring._content(drafts, draft, scope.version)
            snapshot.resume = f"{scope.draft_id} / v{scope.version}"
            origin = content.origin.replace("_", " ")
            snapshot.strategy = f"{origin} / policy v{content.policy.version}" if content.policy else origin
            if content.policy:
                # Include policy identity so different career revisions never collapse together.
                snapshot.strategy += f" ({content.policy.scope})"
                if content.policy.inherit_revision is not None:
                    snapshot.strategy += f" / inherited revision {content.policy.inherit_revision}"
    db.execute("INSERT INTO application_outcome_context VALUES (?,?)",
               (row["id"], apps._seal(db, "outcome", row["id"], 1, snapshot)))


@dataclass
class Listing:
    dimensions: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    submission_events: dict = field(default_factory=dict)

    def add(self, stage, stamp, *, cohort=False):
        events = self.submission_events if cohort else self.events
        if stamp is not None and (stage not in events or stamp < events[stage]):
            events[stage] = stamp


def parsed(value):
    return datetime.fromisoformat(value).astimezone(UTC) if value else None


def timestamp(value):
    return datetime.fromtimestamp(value, UTC) if value is not None else None


def metrics(rows, start, end, observed_through):
    cohort = [{"submitted": row.events["submitted"], **row.submission_events}
              for row in rows if (stamp := row.events.get("submitted")) and start <= stamp < end]
    responses = [item for item in cohort if "response" in item]
    delays = [(item["response"] - item["submitted"]).total_seconds() / 86400 for item in responses]
    interviewed = sum("interviewed" in item for item in cohort)
    offered = sum("offered" in item for item in cohort)
    rejected = sum("rejected" in item and "offered" not in item for item in cohort)
    mature = [item for item in cohort if item["submitted"] + HORIZON <= observed_through]
    return {
        "submitted": len(cohort), "responded": len(responses), "interviewed": interviewed,
        "offered": offered, "rejected_without_offer": rejected,
        "pending": len(cohort) - offered - rejected,
        "no_response": len(cohort) - len(responses),
        "response_rate": len(responses) / len(cohort) if cohort else None,
        "interview_rate": interviewed / len(cohort) if cohort else None,
        "median_response_days": round(median(delays), 2) if delays else None,
        "mature": len(mature), "interview_within_30_days": sum(
            "interviewed" in item and item["interviewed"] <= item["submitted"] + HORIZON for item in mature),
    }


def interval(success, total):
    rate = success / total
    z = 1.96
    center = rate + z**2 / (2 * total)
    radius = z * sqrt((rate * (1 - rate) + z**2 / (4 * total)) / total)
    return ((center - radius) / (1 + z**2 / total), (center + radius) / (1 + z**2 / total))


def strategy_evidence(rows, start, end, now):
    """Compare mature applications within a career and one observed dimension."""
    dimensions = ("source", "strategy")
    cohorts = defaultdict(list)
    for row in rows:
        if (career := row.dimensions.get("career")) and (stamp := row.events.get("submitted")) and start <= stamp < end:
            for dimension in dimensions:
                if key := row.dimensions.get(dimension):
                    cohorts[career, dimension, key].append(row)
    comparisons = defaultdict(list)
    for (career, dimension, key), cohort in cohorts.items():
        mature = [row for row in cohort if row.events["submitted"] + HORIZON <= now]
        if len(mature) < MIN_GROUP:
            continue
        wins = sum("interviewed" in row.submission_events and
                   row.submission_events["interviewed"] <= row.events["submitted"] + HORIZON for row in mature)
        coverage = sum(any(stage in row.submission_events and
                           row.submission_events[stage] <= row.events["submitted"] + HORIZON
                           for stage in ("response", "interviewed", "offered", "rejected")) for row in mature)
        if coverage * 2 >= len(mature):
            comparisons[career, dimension].append((key, wins, len(mature), coverage, mature))
    findings = []
    for (career, dimension), groups in comparisons.items():
        if len(groups) < 2:
            continue
        all_wins, all_size = sum(group[1] for group in groups), sum(group[2] for group in groups)
        for key, wins, size, covered, mature in groups:
            peer_wins, peer_size = all_wins - wins, all_size - size
            if interval(wins, size)[0] <= interval(peer_wins, peer_size)[1]:
                continue
            versions = sorted({row.dimensions["resume"] for row in mature if row.dimensions.get("resume")})
            findings.append({
                "career_id": career, "dimension": dimension, "value": key, "interviews": wins, "sample": size,
                "peer_interviews": peer_wins, "peer_sample": peer_size, "recorded_outcomes": covered,
                "resume_versions": versions[:5],
            })
    return sorted(findings, key=lambda row: (-row["sample"], row["career_id"], row["dimension"], row["value"]))[:12]


def recommendations(totals, groups, preparation_backlog):
    findings = []
    if totals["submitted"] and totals["no_response"]:
        findings.append({"text": "Review applications with no recorded employer response and check whether any replies are missing from the tracker.",
                         "evidence": f"{totals['no_response']} of {totals['submitted']} recorded submissions have no substantive reply.",
                         "link": "#applications"})
    if preparation_backlog >= 5:
        findings.append({"text": "Review the shortlist for preparation work.",
                         "evidence": f"{preparation_backlog} listings shortlisted in this period are still on the shortlist without a recorded preparation or submission.",
                         "link": "#applications"})
    comparable = [item for item in groups if item["key"] and item["mature"] >= MIN_GROUP]
    if len(comparable) >= 2:
        for item in sorted(comparable, key=lambda item: item["mature"], reverse=True)[:8]:
            if len(findings) >= 4:
                break
            peers = [other for other in comparable if other is not item]
            wins = sum(other["interview_within_30_days"] for other in peers)
            size = sum(other["mature"] for other in peers)
            low, high = interval(item["interview_within_30_days"], item["mature"])
            peer_low, peer_high = interval(wins, size)
            if low > peer_high or high < peer_low:
                direction = "higher" if low > peer_high else "lower"
                findings.append({"text": f"Review the applications in {item['label']} for practices worth testing in future applications.",
                                 "evidence": f"{direction.capitalize()} recorded 30-day interview conversion: "
                                 f"{item['interview_within_30_days']}/{item['mature']} versus {wins}/{size} in other eligible groups. "
                                 "This is an association and may reflect differences in the applications or outcome coverage.",
                                 "link": "#adaptive-learning"})
    return findings


class OutcomeAnalytics:
    def __init__(self, applications):
        self.apps = applications

    def _listings(self, cutoff, *, include_inventory):
        jobs = self.apps.workspace.jobs
        listings = defaultdict(Listing)
        with self.apps._db() as db:
            applications = list(db.execute("""SELECT a.*, e.status, e.updated AS submitted_at, s.data AS snapshot,
                    COALESCE(p.first_prepared, a.prepared) AS first_prepared
                FROM applications a LEFT JOIN application_executions e ON e.application_id=a.id
                LEFT JOIN application_outcome_context s ON s.application_id=a.id
                LEFT JOIN application_preparation_activity p ON p.application_id=a.id"""))
            mail = defaultdict(list)
            for row in db.execute("""SELECT application_id,kind,received,source FROM application_status_evidence
                WHERE application_id IS NOT NULL AND received < ? ORDER BY received""",
                                  (cutoff.isoformat(),)):
                mail[row["application_id"]].append(row)
            replies = defaultdict(list)
            for row in db.execute("SELECT application_id,received FROM recruitment_replies WHERE received < ?", (cutoff.isoformat(),)):
                replies[row["application_id"]].append(row["received"])
            records = [(row, self.apps._open(db, "record", f"{row['id']}:{row['job_id']}", row["version"], row["data"], ApplicationData),
                        self.apps._open(db, "outcome", row["id"], 1, row["snapshot"], SubmissionEvidence) if row["snapshot"] else None)
                       for row in applications]

        with self.apps.tailoring._db() as db:
            careers = {row["id"]: self.apps.tailoring._career(db, row["id"]).name
                       for row in db.execute("SELECT id FROM careers")}

        with jobs._connection() as db:
            aliases = dict(db.execute("SELECT id,job_id FROM job_aliases"))
            employers = defaultdict(list)
            for employer in jobs._employers(db).values():
                employers[employer.name.strip().casefold()].append(employer)
            selected = {aliases.get(row["job_id"], row["job_id"]) for row, _, _ in records}
            inventory = db.execute("""SELECT j.id,j.data,COALESCE(s.first_shortlisted, d.updated_at) AS shortlisted,
                    d.job_id IS NOT NULL AS currently_shortlisted FROM jobs j
                LEFT JOIN job_dispositions d ON d.job_id=j.id AND d.state='shortlisted'
                LEFT JOIN job_shortlist_activity s ON s.job_id=j.id""")
            for row in inventory:
                if not include_inventory and row["id"] not in selected:
                    continue
                job = JobView.model_validate_json(row["data"])
                observations = sorted(job.observations, key=lambda item: (item.first_seen, item.reference))
                first = next((item for item in observations if item.provider != "manual"), observations[0] if observations else None)
                listing = listings[row["id"]]
                listing.add("discovered", first.first_seen if first else None)
                listing.add("shortlisted", timestamp(row["shortlisted"]))
                company = job.details.company
                matches = employers[(company or "").strip().casefold()]
                industries = matches[0].industries if len(matches) == 1 else []
                listing.dimensions = {
                    "role": job.details.title, "employer": company,
                    "industry": " / ".join(sorted(industries, key=str.casefold)) or None,
                    "region": " / ".join(sorted(job.details.locations, key=str.casefold)) or None,
                    "source": first.provider if first else None,
                    "currently_shortlisted": row["currently_shortlisted"],
                }

        primary = {}
        for row, data, snapshot in sorted(records, key=lambda entry: (
                entry[0]["status"] != "submitted", entry[0]["submitted_at"] or entry[0]["created"], entry[0]["id"])):
            key = aliases.get(row["job_id"], row["job_id"])
            listing = listings[key]
            prepared = parsed(row["first_prepared"])
            if prepared and prepared < cutoff:
                listing.add("prepared", prepared)
            submitted = parsed(row["submitted_at"]) if row["status"] == "submitted" else None
            if submitted and submitted >= cutoff:
                submitted = None
            rank = (submitted is None, submitted or parsed(row["created"]), row["id"])
            if key not in primary or rank < primary[key]:
                primary[key] = rank
                listing.submission_events.clear()
                career = snapshot.career_id if snapshot and submitted else data.career_id
                listing.dimensions.update(career=str(career) if career else None,
                                          resume=snapshot.resume if snapshot and submitted else None,
                                          strategy=snapshot.strategy if snapshot and submitted else None)
                region = snapshot.region if snapshot and submitted else data.country
                # Keep the listing region for duplicate records with no application country.
                if region:
                    listing.dimensions["application_region"] = region
                else:
                    listing.dimensions.pop("application_region", None)
            listing.add("submitted", submitted)
            if rank != primary[key]:
                continue
            for message in mail[row["id"]]:
                event = parsed(message["received"])
                kind = message["kind"]
                if stage := MAIL_STAGES.get(kind):
                    listing.add(stage, event)
                    if submitted and event >= submitted:
                        listing.add(stage, event, cohort=True)
                if submitted and event >= submitted and kind in RESPONSES and message["source"] == "gmail":
                    listing.add("response", event)
                    listing.add("response", event, cohort=True)
            if submitted:
                for value in replies[row["id"]]:
                    event = parsed(value)
                    if event >= submitted:
                        listing.add("response", event)
                        listing.add("response", event, cohort=True)

        # Verified messages can establish an activity stage without a recorded submission date.
        # Cohort outcomes require a time-ordered message and a recorded submission.
        return listings.values(), careers

    def report(self, query, *, now=None, include_inventory=True):
        now = now or datetime.now(UTC)
        start = datetime.combine(query.start, time.min, UTC)
        end = datetime.combine(query.end + timedelta(days=1), time.min, UTC)
        return self.between(start, end, now, query, include_inventory=include_inventory)

    def between(self, start, end, now, query=None, *, include_inventory=True):
        rows, careers = self._listings(now, include_inventory=include_inventory)
        group = query.group if query else "career"
        filters = query.filters if query else {}
        career = str(query.career_id) if query and query.career_id else None
        if career and career not in careers:
            raise TemplateError(404, "Career profile not found.")

        def value(row, name):
            raw = row.dimensions.get("application_region" if name == "region" and row.dimensions.get("application_region") else name)
            return raw.casefold() if raw and name not in {"resume", "career", "strategy"} else raw or ""

        groups, labels, options = defaultdict(list), {}, {name: {} for name in DIMENSIONS}
        selected = []
        for row in rows:
            if career and value(row, "career") != career:
                continue
            if not any(start <= stamp < end and stamp < now for stamp in row.events.values()):
                continue
            for name in DIMENSIONS:
                key = value(row, name)
                default = row.dimensions.get("application_region") if name == "region" else None
                label = careers.get(key) if name == "career" else default or row.dimensions.get(name)
                options[name].setdefault(key, label or "Unknown")
            if any(value(row, name) != key for name, key in filters.items()):
                continue
            selected.append(row)
            key = value(row, group)
            groups[key].append(row)
            labels[key] = options[group][key]

        def activity(items, left, right):
            return {stage: sum(left <= item.events.get(stage, now) < min(right, now) for item in items) for stage in STAGES}

        result = [dict(metrics(items, start, end, now), key=key, label=labels[key], activity=activity(items, start, end))
                  for key, items in groups.items()]
        result.sort(key=lambda item: (-item["submitted"], -sum(item["activity"].values()), item["label"].casefold(), item["key"]))
        trend = {}
        for row in selected:
            for stage in STAGES:
                stamp = row.events.get(stage)
                if stamp and start <= stamp < min(end, now):
                    week = (stamp.date() - timedelta(days=stamp.weekday())).isoformat()
                    trend.setdefault(week, dict.fromkeys(STAGES, 0))[stage] += 1
        totals = metrics(selected, start, end, now)
        funnel = activity(selected, start, end)
        backlog = sum(row.dimensions.get("currently_shortlisted", 0) and
                      start <= row.events.get("shortlisted", now) < min(end, now) and
                      "prepared" not in row.events and "submitted" not in row.events for row in selected)
        unmatched_timing = sum(any(start <= row.events.get(stage, now) < min(end, now) and
                                   (stage not in row.submission_events or row.events[stage] < row.submission_events[stage])
                                   for stage in MAIL_STAGES.values()) for row in selected)
        return {"funnel": funnel, "metrics": totals, "trend": [{"week": week, **trend[week]} for week in sorted(trend)],
                "groups": result[:100], "group_count": len(result), "options": options,
                "recommendations": recommendations(totals, result if group != "resume" else [], backlog),
                "outcomes_without_submission_timing": unmatched_timing,
                "strategy_evidence": strategy_evidence(selected, start, end, now),
                "as_of": now.isoformat()}

    def summary(self, start, end, now, query=None):
        report = self.between(start, end, now, query)
        return {"funnel": report["funnel"], "metrics": report["metrics"],
                "recommendations": [item for item in report["recommendations"] if item["link"] == "#applications"]}


def analytics_router(service, authorize):
    router = APIRouter(prefix="/api/analytics", dependencies=[Depends(authorize)])

    @router.post("")
    def report(query: AnalyticsQuery):
        return service.report(query)

    return router
