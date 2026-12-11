"""Coordinate local career reviews, action plans, and interview practice."""

import re
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import Field

from backend.career_guidance import GuidanceQuery, role_matches
from backend.execution import CareerFocus
from backend.job_matching import _normalized, evaluate, listing_requirements
from backend.memory import Scope as MemoryScope
from backend.resume_tailoring import _phrase
from backend.resume_templates import TemplateError, TemplateModel, VersionGuard

_TOPICS: dict[CareerFocus, str] = {
    "assessment": r"career|assess|assessment|compare|progress|review|strategy|strategies|plan|next steps",
    "skills": r"skills?|learn|learning|project|certifications?|roadmap|gaps?",
    "outcomes": r"outcomes?|responses?|replies|rejections?|offers?|conversion|applications?",
    "opportunities": r"jobs?|listings?|opportunities|roles?|employers?|apply",
    "resume": r"resume|résumé|cv|tailoring",
    "interview": r"interviews?|practice|rehearse|prepare",
}
_METRICS = ("sample", "with_skills", "priority_gaps", "submitted", "responded", "interviewed", "pending", "completed_goals")


class CareerQuestion(TemplateModel):
    career_id: UUID
    question: str = Field(min_length=3, max_length=400)
    request_id: UUID
    thread_id: UUID | None = None


def question_focus(question) -> CareerFocus:
    text = _normalized(question)
    if re.search(r"\b(career (?:assessment|strategy|review)|next steps|since (?:my |the )?last review)\b", text):
        return "assessment"
    for topic in ("resume", "interview", "skills", "outcomes", "opportunities", "assessment"):
        if re.search(rf"\b(?:{_TOPICS[topic]})\b", text):
            return topic
    raise TemplateError(422, "Ask about a career assessment, skill gaps, applications, opportunities, resumes or interview practice.")


class Recommendation(TemplateModel):
    key: str
    kind: CareerFocus
    title: str
    reason: str
    references: list[str] = Field(default_factory=list, max_length=10)
    uncertainty: str | None = Field(default=None, exclude_if=lambda value: value is None)


class Assessment(TemplateModel):
    focus: CareerFocus
    career_version: int
    roles: list[str]
    preferences: dict[str, list[str] | dict[str, float]]
    counts: dict[str, int]
    evidence: dict[str, int]
    memory: dict[str, str]
    goals: list[dict]
    recommendations: list[Recommendation]
    previous_id: str | None = None
    updated_preferences: bool = False
    changes: dict[str, int] = Field(default_factory=dict)


class PlanSelection(TemplateModel):
    review_id: UUID
    key: str = Field(min_length=1, max_length=90)


Progress = Literal["planned", "in_progress", "completed"]


class ActionProgress(VersionGuard):
    status: Progress


class PlanStep(TemplateModel):
    status: Progress
    at: datetime


class Plan(TemplateModel):
    recommendation: Recommendation
    review_id: UUID
    changes: list[PlanStep]


class PracticeReview(TemplateModel):
    prompt_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    answer: str = Field(min_length=12, max_length=3000)


def recommendation_key(kind, value):
    return f"{kind}:" + sha256(_normalized(value).encode()).hexdigest()


class CareerWorkflows:
    def __init__(self, guidance, interviews, memory, learning, policy):
        self.guidance, self.interviews = guidance, interviews
        self.apps, self.memory, self.learning, self.policy = guidance.apps, memory, learning, policy

    def guard(self):
        policy, stopped = self.policy()
        if stopped or not policy.allow_workspace_reads:
            raise TemplateError(409, "Supervisor controls currently block career workspace access.")

    def _assessment(self, db, row):
        return self.apps._open(db, "career-review", f"{row['career_id']}:{row['id']}", 1, row["data"], Assessment)

    def history(self, career):
        self.guard()
        self.guidance._career(career)
        with self.apps._db() as db:
            return [{"id": row["id"], "created": row["created"], **self._assessment(db, row).model_dump(mode="json")}
                    for row in db.execute("SELECT * FROM career_assessments WHERE career_id=? ORDER BY created DESC,id DESC LIMIT 20",
                                          (str(career),))]

    def get(self, career, identifier):
        self.guard()
        with self.apps._db() as db:
            row = db.execute("SELECT * FROM career_assessments WHERE id=? AND career_id=?",
                             (str(identifier), str(career))).fetchone()
            if row is None:
                raise TemplateError(404, "Career assessment not found.")
            return {"id": row["id"], **self._assessment(db, row).model_dump(mode="json")}

    def _opportunities(self, career, catalogue, now):
        context = self.guidance.matching.context(now.date(), private=False, career_id=career.id)
        prefs = self.guidance.matching.apply_learned_preferences(career.preferences, career.id)
        industries = {_normalized(entry.name): entry.industries for entry in self.guidance.matching.jobs.employers()}
        context = replace(context, preferences=prefs, employer_industries=industries,
                          settings=context.settings.model_copy(update={"preferred_roles": prefs.target_roles}))
        ranked = []
        for job in catalogue:
            if not role_matches(job.details.title, prefs.target_roles):
                continue
            result = evaluate(job.id, job.details, "unknown", context, now)
            if result.eligibility != "ineligible" and result.matched_qualifications and all(check.outcome == "met" for check in result.filters):
                ranked.append((result.score, job, len(result.matched_qualifications)))
        return sorted(ranked, key=lambda item: (-item[0], item[1].id))[:3]

    def _collect(self, career, focus, now, catalogue, thread):
        report = self.guidance.report(GuidanceQuery(career_id=career.id), moment=now, catalogue=catalogue)
        goals = self.guidance.goals(career.id)
        goal_index = {_normalized(item["name"]): item for item in goals if item["category"] == "skill"}
        profile = self.apps.profiles.get_profile()
        fields = {"skill": ("name",), "experience": ("title", "accomplishments"), "education": ("degree", "relevant_coursework"),
                  "project": ("name", "technologies"), "certification": ("name",), "achievement": ("name",)}
        facts = self.apps.knowledge.resume_facts(profile, fields) if profile else []
        identities = {(fact["category"], fact["entry_id"]) for fact in facts}
        confirmed = dict(Counter(category for category, _ in identities))
        recalled = self.memory.retrieve(MemoryScope(agent="career_intelligence", task="career_intelligence",
                                                   career_id=career.id, thread_id=thread))
        context = {item["kind"]: item["option"] for item in recalled if item["option"]}
        mode = self.learning.effective("work_mode", career.id, "ranking")
        response = {item: report[item] for item in ("sample", "with_skills", "priority_gaps")}
        response.update(report["outcomes"])
        response["completed_goals"] = sum(item["evidence_current"] for item in goals)

        recommendations = []
        def suggest(kind, value, title, reason, references=(), uncertainty=None):
            recommendations.append(Recommendation(key=recommendation_key(kind, value), kind=kind, title=title,
                                                  reason=reason, references=list(references)[:10], uncertainty=uncertainty))

        for item in report["strategy_evidence"][:2]:
            source = item["dimension"] == "source"
            kind = "opportunities" if source else "resume"
            label = item["value"].split(" (", 1)[0]
            suggest(kind, item["value"],
                    f"Review {label} discovery coverage" if source else f"Compare submitted versions from {label}",
                    f"Within 30 days, {item['interviews']} of {item['sample']} applications recorded interviews, "
                    f"versus {item['peer_interviews']} of {item['peer_sample']} in comparable groups for this career. "
                    f"{item['recorded_outcomes']} applications in this group had a recorded response or outcome.",
                    item["resume_versions"], "This association may reflect role, timing, employer or tracking differences.")
        if (career.preferences.target_roles and focus in {"assessment", "outcomes", "resume", "opportunities"}
                and not report["strategy_evidence"]):
            suggest("outcomes", "strategy-insufficient", "Gather more comparable application outcomes",
                    "Strategy comparisons need at least two mature groups with ten submissions and recorded outcomes for at least half of each group.",
                    uncertainty="Current records do not establish a reliable strategy difference.")

        if not career.preferences.target_roles:
            suggest("assessment", "target-roles", "Choose target roles for this career profile",
                    "Skill demand and opportunity suggestions need an explicit role scope.")
        elif report["with_skills"] < report["minimum_sample"]:
            suggest("assessment", "scope-coverage", "Review discovery coverage for the target roles",
                    f"{report['with_skills']} sampled listings contain supported skill requirements. Repeated patterns need at least {report['minimum_sample']}.")
        if response["interviewed"]:
            suggest("interview", "practice", "Practice explaining a relevant confirmed example",
                    f"The recent submission cohort has {response['interviewed']} recorded interview invitations. Choose an application to rehearse.")
        for item in report["resume"][:2]:
            reason = f"Confirmed evidence supports this skill, which is absent from editable sections of drafts for {item['draft_jobs']} relevant listings."
            if item["submitted_versions"]:
                reason += f" Matching versions account for {item['submitted_versions']} submissions and {item['interviewed_versions']} interview invitations."
            suggest("resume", item["name"], f"Review how the resume shows {item['name']}", reason,
                    [ref["id"] for ref in item["evidence"]])
        for item in (entry for entry in report["skills"] if entry["roadmap"]):
            goal = goal_index.get(item["key"])
            if goal and goal["evidence_current"]:
                continue
            next_step = goal["roadmap"][min(goal["milestones"], 2)] if goal else item["roadmap"][0]
            if goal and goal["status"] == "ready_for_review":
                next_step = "Review confirmed evidence and decide whether to complete the goal."
            suggest("skills", item["name"], f"Advance the {item['name']} roadmap",
                    f"{item['required']} listings list this skill as required and {item['preferred']} as preferred. {next_step}",
                    ([goal["id"]] if goal else []) + [ref["id"] for ref in item["examples"]],
                    "Review existing evidence before recording proficiency." if item["state"] == "unconfirmed" else
                    "No confirmed evidence was found for this skill. Demand reflects the sampled listings.")
            if sum(rec.kind == "skills" for rec in recommendations) == 3:
                break
        for _, job, hits in self._opportunities(career, catalogue[0], now):
            suggest("opportunities", job.id, f"Review {job.details.title} at {job.details.company or 'the listed employer'}",
                    f"The stored listing matches the role scope and has {hits} criteria supported by current evidence. Verify eligibility and listing details before acting.",
                    [job.id])
        if response["submitted"]:
            suggest("outcomes", "cohort", "Review the recorded application cohort",
                    f"FRIDAY recorded {response['submitted']} submissions, {response['responded']} responses and {response['pending']} pending outcomes in the recent cohort.")
        if focus == "interview" and not any(rec.kind == "interview" for rec in recommendations):
            suggest("interview", "practice", "Choose a tracked application for interview practice",
                    "The practice tool uses the selected listing and confirmed Knowledge Base evidence.")
        recommendations.sort(key=lambda item: item.kind != focus)
        if context.get("procedure") == "collect_evidence":
            recommendations.sort(key=lambda item: (item.kind != focus, not item.references))
        preferences = {"industries": career.preferences.industries, "regions": career.preferences.preferred_country_weights,
                       "work_modes": [mode] if mode else career.preferences.work_modes}
        return Assessment(focus=focus, career_version=career.version, roles=career.preferences.target_roles, preferences=preferences,
                          counts=response, evidence=confirmed,
                          memory={item["kind"]: item["id"] for item in recalled if item["option"]},
                          goals=[{key: item[key] for key in ("id", "name", "milestones", "status")} for item in goals[:10]],
                          recommendations=recommendations[:12])

    def assess(self, career_id, focus, identifier, *, moment=None, thread=None, catalogue=None, permit=None):
        self.guard()
        if permit:
            permit()
        with self.apps._db() as db:
            existing = db.execute("SELECT 1 FROM career_assessments WHERE id=? AND career_id=?",
                                  (str(identifier), str(career_id))).fetchone()
        if existing:
            return str(identifier)
        career = self.guidance._career(career_id)
        moment = moment or datetime.now(UTC)
        if catalogue is None:
            catalogue = self.guidance._vacancies(moment)
        assessment = self._collect(career, focus, moment, catalogue, thread)
        if permit:
            permit()
        self.guard()
        with self.apps._db(write=True) as db:
            previous = db.execute("""SELECT * FROM career_assessments WHERE career_id=? AND created<=?
                ORDER BY created DESC,id DESC LIMIT 1""", (str(career.id), moment.isoformat())).fetchone()
            if previous:
                baseline = self._assessment(db, previous)
                assessment.previous_id = previous["id"]
                assessment.updated_preferences = (baseline.career_version != career.version
                                                  or baseline.preferences != assessment.preferences)
                assessment.changes = {key: assessment.counts.get(key, 0) - baseline.counts.get(key, 0) for key in _METRICS}
            sealed = self.apps._seal(db, "career-review", f"{career.id}:{identifier}", 1, assessment)
            db.execute("INSERT OR IGNORE INTO career_assessments VALUES (?,?,?,?)",
                       (str(identifier), str(career.id), moment.isoformat(), sealed))
        return str(identifier)

    def weekly(self, period, moment, permit):
        careers = [career for career in self.apps.tailoring.configured_careers() if career.preferences.target_roles][:10]
        catalogue = self.guidance._vacancies(moment) if careers else None
        total = 0
        profiles_with_gaps = 0
        for career in careers:
            permit()
            identifier = uuid5(NAMESPACE_URL, f"friday:weekly-career:{career.id}:{period}")
            self.assess(career.id, "assessment", identifier, moment=moment, catalogue=catalogue, permit=permit)
            with self.apps._db() as db:
                row = db.execute("SELECT * FROM career_assessments WHERE id=?", (str(identifier),)).fetchone()
                profiles_with_gaps += bool(self._assessment(db, row).counts["priority_gaps"])
            total += 1
        return {"reviews": total, "profiles_with_priority_gaps": profiles_with_gaps}

    def _plan(self, db, row):
        return self.apps._open(db, "career-action", f"{row['career_id']}:{row['id']}", row["version"], row["data"], Plan)

    def actions(self, career):
        self.guard()
        self.guidance._career(career)
        with self.apps._db() as db:
            return [{"id": row["id"], "version": row["version"], **self._plan(db, row).model_dump(mode="json")}
                    for row in db.execute("SELECT * FROM career_actions WHERE career_id=? ORDER BY rowid DESC", (str(career),))]

    def track(self, career, command):
        self.guard()
        with self.apps._db(write=True) as db:
            source = db.execute("SELECT * FROM career_assessments WHERE id=? AND career_id=?",
                                (str(command.review_id), str(career))).fetchone()
            if source is None:
                raise TemplateError(404, "Career assessment not found in this profile.")
            assessment = self._assessment(db, source)
            recommendation = next((item for item in assessment.recommendations if item.key == command.key), None)
            if recommendation is None:
                raise TemplateError(404, "Recommendation not found in this assessment.")
            identifier = str(uuid5(career, recommendation.key))
            if not db.execute("SELECT 1 FROM career_actions WHERE id=?", (identifier,)).fetchone():
                if db.execute("SELECT count(*) FROM career_actions WHERE career_id=?", (str(career),)).fetchone()[0] >= 100:
                    raise TemplateError(409, "This career profile has reached its action plan limit.")
                plan = Plan(recommendation=recommendation, review_id=command.review_id,
                            changes=[PlanStep(status="planned", at=datetime.now(UTC))])
                data = self.apps._seal(db, "career-action", f"{career}:{identifier}", 1, plan)
                db.execute("INSERT INTO career_actions VALUES (?,?,?,?)", (identifier, str(career), 1, data))
        return self.actions(career)

    def progress(self, career, identifier, command):
        self.guard()
        with self.apps._db(write=True) as db:
            row = db.execute("SELECT * FROM career_actions WHERE id=? AND career_id=?", (str(identifier), str(career))).fetchone()
            if row is None:
                raise TemplateError(404, "Action not found in this career profile.")
            if row["version"] != command.expected_version:
                raise TemplateError(409, "Refresh the action plan before saving.")
            plan = self._plan(db, row)
            if plan.changes[-1].status != command.status:
                plan.changes.append(PlanStep(status=command.status, at=datetime.now(UTC)))
                version = row["version"] + 1
                data = self.apps._seal(db, "career-action", f"{career}:{identifier}", version, plan)
                db.execute("UPDATE career_actions SET version=?,data=? WHERE id=?", (version, data, str(identifier)))
        return self.actions(career)

    def practice_applications(self, career):
        self.guard()
        self.guidance._career(career)
        with self.apps._db() as db:
            result = []
            for row in db.execute("SELECT id FROM applications ORDER BY updated DESC"):
                record, data = self.apps._application(db, row["id"])
                if data.career_id == career:
                    job, _ = self.apps._job(record)
                    if job:
                        result.append({"id": row["id"], "title": job.details.title, "employer": job.details.company})
                    if len(result) == 40:
                        break
            return result

    def practice(self, career, application):
        self.guard()
        with self.apps._db() as db:
            record, data = self.apps._application(db, application)
            if data.career_id != career:
                raise TemplateError(404, "Application not found in this career profile.")
            job, _ = self.apps._job(record)
        if not job:
            raise TemplateError(404, "The application listing is unavailable.")
        brief = self.interviews.brief(application)
        requirements = listing_requirements(job.details).requirements
        questions = []
        terms = requirements.required_skills or requirements.preferred_skills
        for skill in terms[:3]:
            evidence = [fact for fact in brief["evidence"] if _phrase(skill, _normalized(fact["text"]))]
            questions.append((f"How would you demonstrate {skill} for this role? Describe your own actions and what you verified.", skill, evidence))
        questions.append(("Describe a relevant situation, your specific contribution, and the outcome you can substantiate.",
                          None, brief["evidence"][:2]))
        return {"role": brief["role"], "employer": brief["employer"], "questions": [
            {"id": sha256(f"{career}:{application}:{question}:{evidence}".encode()).hexdigest(),
             "question": question, "skill": skill, "evidence": evidence} for question, skill, evidence in questions]}

    def evaluate_practice(self, career, application, command):
        prompt = next((item for item in self.practice(career, application)["questions"] if item["id"] == command.prompt_id), None)
        if prompt is None:
            raise TemplateError(409, "Reload the practice questions before reviewing this answer.")
        answer = _normalized(command.answer)
        checks = [
            ("Context", bool(re.search(r"\b(when|during|while|goal|task|needed|challenge)\b", answer)),
             "Set the context and state the goal or constraint."),
            ("Your contribution", bool(re.search(r"\bi\s+(?:\w+\s+){0,1}\w+\b", answer)),
             "Use first person to state your specific action and distinguish team contributions."),
            ("Outcome", bool(re.search(r"\b(result|resulted|outcome|measured|verified|reduced|improved|learned|tested)\b", answer)),
             "Give an observable outcome or explain what you verified. Use a metric only if you can substantiate it."),
        ]
        if prompt["skill"]:
            checks.append(("Listing requirement", _phrase(prompt["skill"], answer),
                           "Connect the example explicitly to the named requirement or explain the gap."))
        return {"checks": [{"label": label, "signal": passed, "suggestion": suggestion}
                           for label, passed, suggestion in checks],
                "evidence_refs": sorted({item["entry_id"] for item in prompt["evidence"]}),
                "guidance": "This checklist looks for wording cues. Verify claims against your own evidence before using the answer."}


def career_router(service, workflows, authorize):
    router = APIRouter(prefix="/api/career-workflows", dependencies=[Depends(authorize)])

    @router.post("/question", status_code=202)
    async def question(command: CareerQuestion):
        from backend.workflow_store import WorkflowStart

        focus = question_focus(command.question)
        await run_in_threadpool(service.guard)
        await run_in_threadpool(service.guidance._career, command.career_id)
        return workflows.start(WorkflowStart(objective="career_intelligence", career_focus=focus,
                                             request_id=command.request_id, memory_career_id=command.career_id,
                                             memory_thread_id=command.thread_id))

    @router.get("/careers/{career}/history")
    def history(career: UUID):
        return service.history(career)

    @router.get("/careers/{career}/actions")
    def actions(career: UUID):
        return service.actions(career)

    @router.post("/careers/{career}/actions", status_code=201)
    def track(career: UUID, command: PlanSelection):
        return service.track(career, command)

    @router.put("/careers/{career}/actions/{identifier}")
    def progress(career: UUID, identifier: UUID, command: ActionProgress):
        return service.progress(career, identifier, command)

    @router.get("/careers/{career}/practice")
    def applications(career: UUID):
        return service.practice_applications(career)

    @router.get("/careers/{career}/practice/{application}")
    def practice(career: UUID, application: UUID):
        return service.practice(career, application)

    @router.post("/careers/{career}/practice/{application}")
    def evaluate_answer(career: UUID, application: UUID, command: PracticeReview):
        return service.evaluate_practice(career, application, command)

    return router
