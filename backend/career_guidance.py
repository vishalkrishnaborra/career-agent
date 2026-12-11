"""Local career guidance from current listing requirements and confirmed evidence."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from pydantic import Field, StrictBool, field_validator

from backend.application_analytics import AnalyticsQuery
from backend.job_matching import _country, _normalized, listing_requirements
from backend.job_models import JobData
from backend.knowledge import KnowledgeEntryInput
from backend.resume_tailoring import _phrase
from backend.resume_templates import Name, TemplateError, TemplateModel, VersionGuard

LOOKBACK_DAYS = 90
MIN_LISTINGS = 3
MAX_LISTINGS = 1000
MAX_GOALS = 100
EvidenceKind = Literal["skill", "certification"]
GoalStatus = Literal["planned", "practicing", "ready_for_review", "completed"]
VALID_CREDENTIAL = re.compile(r"[\w][\w .+#()/&-]{1,78}", re.UNICODE)


class GuidanceQuery(TemplateModel):
    career_id: UUID
    role: Name | None = None
    region: Name | None = None
    industry: Name | None = None


class GoalStart(TemplateModel):
    name: Name
    category: EvidenceKind = "skill"
    companion: Name | None = None

    @field_validator("name", "companion")
    @classmethod
    def printable_name(cls, value):
        if value is not None and not value.isprintable():
            raise ValueError("Use a printable learning goal name.")
        return value


class GoalChange(VersionGuard):
    milestones: int = Field(strict=True, ge=0, le=3)


class GoalConfirmation(VersionGuard):
    confirm: StrictBool
    add_skill: StrictBool = False


class Goal(GoalStart):
    milestones: int = 0
    evidence_id: str | None = None
    completed_at: datetime | None = None


@dataclass
class Vacancy:
    id: str
    details: JobData
    skills: dict[str, tuple[str, bool]]
    regions: set[str]
    industries: set[str]
    certifications: dict[str, str]


def credential_mentions(description):
    """Read explicit credential headings without assigning credential requirements."""
    result = {}
    for line in (description or "").splitlines():
        match = re.fullmatch(r"\s*(?:(?:required|preferred)\s+)?certifications?\s*:\s*(.{2,250})", line, re.I)
        if not match:
            continue
        for item in re.split(r"[;|]", match[1]):
            label = item.strip().rstrip(".")
            if (VALID_CREDENTIAL.fullmatch(label)
                    and not re.search(r"\b(or|equivalent|none|any|optional|no|training)\b", label, re.I)):
                result.setdefault(_normalized(label), label)
    return result


def role_matches(title, roles):
    return bool(title and any(_phrase(role, _normalized(title)) for role in roles if role.strip()))


def qualifications(knowledge):
    profile = knowledge.profile_store.get_profile(include_evidence=True)
    entries = knowledge.retrieve()
    mapping = defaultdict(dict)
    saved = defaultdict(set)
    if profile is not None:
        facts = knowledge.resume_facts(profile, {"skill": ("name", "experience_level"),
                                                 "project": ("technologies",), "certification": ("name",)})
        levels = {fact["entry_id"]: fact["text"] for fact in facts if fact["field"] == "experience_level"}
        for fact in facts:
            category = fact["category"]
            if fact["field"] not in {"name", "technologies"}:
                continue
            state = ("demonstrated" if category == "project" or levels.get(fact["entry_id"]) == "independent"
                     else "confirmed")
            if category == "certification":
                state = "confirmed"
            key = "skill" if category == "project" else category
            label = "Confirmed project" if category == "project" else "Confirmed " + category
            entry_id = fact["entry_id"]
            mapping[key].setdefault(_normalized(fact["text"]), {})[entry_id] = (state, label)
    for entry in entries:
        if entry.category in {"skill", "certification"} and entry.data.get("name"):
            saved[entry.category].add(_normalized(entry.data["name"]))
        if entry.category == "project":
            saved["skill"].update(_normalized(item) for item in entry.data.get("technologies", []))
    return mapping, saved


def evidence_for(mapping, saved, category, key):
    evidence = mapping[category].get(key, {})
    state = ("demonstrated" if any(item[0] == "demonstrated" for item in evidence.values())
             else "confirmed" if evidence else "unconfirmed" if key in saved[category] else "missing")
    return state, [{"id": identifier, "basis": item[1]} for identifier, item in sorted(evidence.items())]


def roadmap(label, companion, *, category="skill", review_first=False):
    if category == "certification":
        return [
            f"Verify the issuer, current syllabus, entry requirements and fees for {label}.",
            "Compare the credential with the work in the sampled listings and choose whether to pursue it.",
            "If earned, add the credential and its actual evidence to the Knowledge Base for confirmation.",
        ]
    first = (f"Review the existing record for {label} and identify what you can verify."
             if review_first else f"Identify one task in a sampled job that requires {label} and practice it with a small example.")
    project = (f"Build a small project combining {label} with {companion}; document the result and tests."
               if companion else f"Build a small project that uses {label}; document the approach, checks and result.")
    return [first, project, "Save the resulting artifact and confirm the capability you actually demonstrated."]


def listing_refs(jobs):
    return [{"id": job.id, "title": job.details.title, "company": job.details.company, "url": job.details.posting_url}
            for job in jobs[:5]]


class CareerGuidance:
    def __init__(self, applications, analytics):
        self.apps = applications
        self.analytics = analytics
        self.knowledge = applications.knowledge
        self.matching = applications.workspace.matching

    def _career(self, career):
        with self.apps.tailoring._db() as db:
            return self.apps.tailoring._career(db, career)

    def _vacancies(self, moment):
        since = (moment - timedelta(days=LOOKBACK_DAYS)).timestamp()
        employers = defaultdict(list)
        for employer in self.matching.jobs.employers():
            employers[_normalized(employer.name)].append(employer.industries)
        with self.matching.jobs._connection() as db:
            rows = db.execute("""SELECT j.id, json_extract(j.data,'$.details') AS details FROM jobs j
                WHERE j.last_seen >= ? AND j.status <> 'expired' AND (j.expires_at IS NULL OR j.expires_at > ?)
                AND EXISTS (SELECT 1 FROM job_observations o WHERE o.job_id=j.id AND o.provider <> 'manual'
                            AND o.active=1 AND o.last_seen>=?)
                ORDER BY j.last_seen DESC, j.id LIMIT ?""",
                              (since, moment.timestamp(), since, MAX_LISTINGS + 1)).fetchall()
        vacancies = []
        for row in rows[:MAX_LISTINGS]:
            job = JobData.model_validate_json(row["details"])
            if job.deadline and job.deadline <= moment:
                continue
            rules = listing_requirements(job).requirements
            skills = {_normalized(name): (name, False) for name in rules.preferred_skills}
            skills.update({_normalized(name): (name, True) for name in rules.required_skills or []})
            industries = employers.get(_normalized(job.company or ""), [])
            regions = {_country(place) for place in rules.countries}
            regions.update(_country(part) for place in job.locations for part in [place, *place.split(",")] if part.strip())
            vacancies.append(Vacancy(row["id"], job, skills, regions,
                                     set(industries[0]) if len(industries) == 1 else set(),
                                     credential_mentions(job.description)))
        return vacancies, len(rows) > MAX_LISTINGS

    def _resume(self, career, relevant, recommendations, outcome_groups):
        active = {job.id: job for job in relevant}
        demonstrated = {item["key"]: item for item in recommendations if item["state"] == "demonstrated"}
        if not active or not demonstrated:
            return []
        counts = defaultdict(set)
        versions = defaultdict(set)
        with self.apps.tailoring._db() as db:
            for row in db.execute("SELECT * FROM drafts WHERE career_id=? ORDER BY rowid DESC LIMIT 100", (str(career),)):
                job = active.get(row["job_id"])
                if not job:
                    continue
                content = self.apps.tailoring._content(db, row)
                values = [_normalized(text) for slot, text in content.values.items() if slot in content.visible_slots]
                for key in demonstrated.keys() & job.skills.keys():
                    if not any(_phrase(key, text) for text in values):
                        counts[key].add(row["job_id"])
                        versions[key].add(f"{row['id']} / v{row['version']}")
        return [{"name": demonstrated[key]["name"], "draft_jobs": len(jobs), "evidence": demonstrated[key]["evidence"],
                 "submitted_versions": sum(outcome_groups.get(version, {}).get("submitted", 0) for version in versions[key]),
                 "interviewed_versions": sum(outcome_groups.get(version, {}).get("interviewed", 0) for version in versions[key]),
                 "text": "Review whether to highlight this verified capability with its existing evidence in relevant resume drafts."}
                for key, jobs in sorted(counts.items(), key=lambda item: (-len(item[1]), item[0]))[:8]]

    def report(self, query, *, moment=None, detailed=True, catalogue=None):
        career = self._career(query.career_id)
        moment = moment or datetime.now(UTC)
        roles = [query.role] if query.role else career.preferences.target_roles
        prefs = self.matching.apply_learned_preferences(career.preferences, career.id)
        mapping, saved = qualifications(self.knowledge)
        observed, truncated = catalogue if catalogue is not None else self._vacancies(moment)
        scope = [job for job in observed if (
            (not query.region or _country(query.region) in job.regions)
            and (not query.industry or _normalized(query.industry) in {_normalized(name) for name in job.industries})
        )]
        relevant = [job for job in scope if role_matches(job.details.title, roles)]
        coverage = sum(bool(job.skills) for job in relevant)
        preferred_regions = {_country(name) for name, weight in prefs.preferred_country_weights.items() if weight > 0}
        preferred_industries = {_normalized(name) for name in prefs.industries}
        high_relevance = {job.id for job in relevant if (
            (prefs.work_modes and job.details.workplace_type in prefs.work_modes)
            or preferred_regions & job.regions
            or preferred_industries & {_normalized(name) for name in job.industries}
        )}
        distribution = defaultdict(list)
        credentials = defaultdict(list)
        for job in relevant:
            for key in job.skills:
                distribution[key].append(job)
            for key in job.certifications:
                credentials[key].append(job)

        skills = []
        for key, jobs in distribution.items():
            label = jobs[0].skills[key][0]
            state, evidence = evidence_for(mapping, saved, "skill", key)
            required = sum(job.skills[key][1] for job in jobs)
            companions = Counter(other for job in jobs for other in job.skills if other != key and other in mapping["skill"])
            companion_key = min(companions, key=lambda name: (-companions[name], name), default=None)
            companion = next((job.skills[companion_key][0] for job in jobs if companion_key in job.skills), None)
            roles_by_count = Counter(job.details.title for job in jobs if job.details.title)
            regions = Counter(name for job in jobs for name in (
                {_country(place) for place in job.details.locations} or job.regions))
            industries = Counter(name for job in jobs for name in job.industries)
            rank = len(jobs) + required + sum(job.id in high_relevance for job in jobs) + int(companion is not None)
            skills.append({"key": key, "name": label, "state": state, "evidence": evidence,
                           "required": required, "preferred": len(jobs) - required, "listings": len(jobs),
                           "roles": dict(roles_by_count.most_common(5)), "regions": dict(regions.most_common(5)),
                           "industries": dict(industries.most_common(5)), "examples": listing_refs(jobs), "companion": companion,
                           "priority": rank,
                           "roadmap": roadmap(label, companion, review_first=state == "unconfirmed")
                           if len(jobs) >= 2 and coverage >= MIN_LISTINGS and state in {"unconfirmed", "missing"} else []})
        skills.sort(key=lambda item: (not item["roadmap"], -item["priority"], item["key"]))

        # Count alternatives only when the same confirmed skills recur in multiple listings.
        alternatives = defaultdict(list)
        for job in scope:
            title = job.details.title
            if not title or role_matches(title, roles):
                continue
            required = {key for key, (_, mandatory) in job.skills.items() if mandatory}
            overlap = required & mapping["skill"].keys()
            if len(required) >= 2 and len(overlap) >= 2 and len(overlap) * 2 >= len(required):
                alternatives[_normalized(title)].append((job, overlap))
        adjacent = []
        if roles and coverage >= MIN_LISTINGS:
            for jobs in alternatives.values():
                frequent = Counter(key for _, overlap in jobs for key in overlap)
                recurring = sorted(key for key, count in frequent.items() if count >= 2)
                if len(recurring) >= 2:
                    adjacent.append({"role": jobs[0][0].details.title, "listings": len(jobs),
                                     "transferable": [{"name": key, "evidence": evidence_for(mapping, saved, "skill", key)[1]}
                                                      for key in recurring[:8]], "examples": listing_refs([job for job, _ in jobs])})
        adjacent.sort(key=lambda item: (-item["listings"], item["role"].casefold()))

        certs = []
        if coverage >= MIN_LISTINGS:
            for key, jobs in sorted(credentials.items(), key=lambda item: (-len(item[1]), item[0])):
                label = jobs[0].certifications[key]
                state, evidence = evidence_for(mapping, saved, "certification", key)
                if len(jobs) >= 2:
                    certs.append({"name": label, "listings": len(jobs), "state": state, "evidence": evidence,
                                  "roadmap": roadmap(label, None, category="certification") if state != "confirmed" else [],
                                  "examples": listing_refs(jobs)})

        result = {"roles": roles, "sample": len(relevant), "with_skills": coverage, "scanned": len(observed),
                  "truncated": truncated, "minimum_sample": MIN_LISTINGS, "lookback_days": LOOKBACK_DAYS,
                  "priority_gaps": sum(bool(item["roadmap"]) for item in skills), "adjacent_roles": len(adjacent)}
        if detailed:
            analytics = self.analytics.report(AnalyticsQuery(career_id=query.career_id, group="resume",
                                             start=moment.date() - timedelta(days=89), end=moment.date()),
                                             now=moment, include_inventory=False)
            outcomes = analytics["metrics"]
            result.update(skills=skills[:100], alternatives=adjacent[:10], certifications=certs[:10],
                          resume=self._resume(career.id, relevant, skills, {item["key"]: item for item in analytics["groups"]}),
                          strategy_evidence=analytics["strategy_evidence"],
                          outcomes={key: outcomes[key] for key in ("submitted", "responded", "interviewed", "pending")})
        return result

    def _row(self, db, career, identifier, version):
        row = db.execute("SELECT * FROM career_learning_goals WHERE id=? AND career_id=?", (str(identifier), str(career))).fetchone()
        if row is None:
            raise TemplateError(404, "Learning goal not found in this career profile.")
        if row["version"] != version:
            raise TemplateError(409, "Refresh this goal before saving.")
        return row, self._open(db, row)

    def _open(self, db, row):
        return self.apps._open(db, "career-goal", f"{row['career_id']}:{row['id']}", row["version"], row["data"], Goal)

    def _write(self, db, career, identifier, version, goal):
        sealed = self.apps._seal(db, "career-goal", f"{career}:{identifier}", version, goal)
        db.execute("INSERT INTO career_learning_goals VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE "
                   "SET version=excluded.version,data=excluded.data", (str(identifier), str(career), version, sealed))

    def goals(self, career):
        self._career(career)
        mapping, _ = qualifications(self.knowledge)
        with self.apps._db() as db:
            result = []
            for row in db.execute("SELECT * FROM career_learning_goals WHERE career_id=? ORDER BY rowid", (str(career),)):
                goal = self._open(db, row)
                current = mapping[goal.category].get(_normalized(goal.name), {})
                valid = bool(goal.evidence_id and goal.evidence_id in current)
                status: GoalStatus = ("completed" if valid else "ready_for_review" if goal.milestones == 3
                                      else "practicing" if goal.milestones else "planned")
                result.append({"id": row["id"], "version": row["version"], **goal.model_dump(), "status": status,
                               "evidence_current": valid,
                               "roadmap": roadmap(goal.name, goal.companion, category=goal.category)})
            return result

    def create_goal(self, career, command):
        self._career(career)
        with self.apps._db(write=True) as db:
            rows = db.execute("SELECT * FROM career_learning_goals WHERE career_id=?", (str(career),)).fetchall()
            if len(rows) >= MAX_GOALS:
                raise TemplateError(409, "This career profile has reached its learning goal limit.")
            goal = Goal(**command.model_dump())
            for row in rows:
                existing = self._open(db, row)
                if existing.category == goal.category and _normalized(existing.name) == _normalized(goal.name):
                    raise TemplateError(409, "A learning goal already tracks this capability in this career profile.")
            self._write(db, career, uuid4(), 1, goal)
        return self.goals(career)

    def update_goal(self, career, identifier, command):
        with self.apps._db(write=True) as db:
            row, goal = self._row(db, career, identifier, command.expected_version)
            goal.milestones = command.milestones
            if goal.milestones < 3:
                goal.evidence_id = goal.completed_at = None
            self._write(db, career, identifier, row["version"] + 1, goal)
        return self.goals(career)

    def confirm_goal(self, career, identifier, command):
        if not command.confirm:
            raise TemplateError(403, "Confirm the qualification before adding or linking it.")
        with self.apps._db(write=True) as db:
            row, goal = self._row(db, career, identifier, command.expected_version)
            if goal.milestones != 3:
                raise TemplateError(409, "Complete the roadmap milestones before confirming a qualification.")
            key = _normalized(goal.name)
            mapping, saved = qualifications(self.knowledge)
            evidence = mapping[goal.category].get(key, {})
            if evidence:
                goal.evidence_id = sorted(evidence)[0]
            elif command.add_skill and goal.category == "skill" and key not in saved["skill"]:
                entry = self.knowledge.add(KnowledgeEntryInput(category="skill", data={"name": goal.name}, confirmed=True))
                goal.evidence_id = entry.entry_id
            else:
                raise TemplateError(409, "Confirm matching evidence in the Knowledge Base before completing this goal.")
            goal.completed_at = datetime.now(UTC)
            self._write(db, career, identifier, row["version"] + 1, goal)
        return self.goals(career)

    def weekly(self, moment):
        careers = [career for career in self.apps.tailoring.configured_careers() if career.preferences.target_roles][:10]
        catalogue = self._vacancies(moment) if careers else ([], False)
        summaries = [self.report(GuidanceQuery(career_id=career.id), moment=moment, detailed=False, catalogue=catalogue)
                     for career in careers]
        return {"profiles_reviewed": len(summaries),
                "profiles_with_priority_gaps": sum(bool(item["priority_gaps"]) for item in summaries)}


def guidance_router(service, authorize):
    router = APIRouter(prefix="/api/career-guidance", dependencies=[Depends(authorize)])

    @router.post("/report")
    def report(query: GuidanceQuery):
        return service.report(query)

    @router.get("/careers")
    def careers():
        return [{"id": career.id, "name": career.name} for career in service.apps.tailoring.configured_careers()]

    @router.get("/careers/{career}/goals")
    def goals(career: UUID):
        return service.goals(career)

    @router.post("/careers/{career}/goals", status_code=201)
    def create(career: UUID, command: GoalStart):
        return service.create_goal(career, command)

    @router.put("/careers/{career}/goals/{identifier}")
    def progress(career: UUID, identifier: UUID, command: GoalChange):
        return service.update_goal(career, identifier, command)

    @router.post("/careers/{career}/goals/{identifier}/confirm")
    def confirm(career: UUID, identifier: UUID, command: GoalConfirmation):
        return service.confirm_goal(career, identifier, command)

    return router
