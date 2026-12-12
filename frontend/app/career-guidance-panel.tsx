"use client";

import { apiFetch } from "./session";

import { FormEvent, useState } from "react";

type Career = { id: string; name: string };
type Evidence = { id: string; basis: string };
type Example = { id: string; title: string | null; company: string | null; url: string | null };
type State = "demonstrated" | "confirmed" | "unconfirmed" | "missing";
type Topic = { name: string; listings: number; state: State; evidence: Evidence[]; roadmap: string[]; examples: Example[] };
type Skill = Topic & {
  key: string; required: number; preferred: number; companion: string | null;
  roles: Record<string, number>; regions: Record<string, number>; industries: Record<string, number>;
};
type Category = "skill" | "certification";
type Goal = { id: string; version: number; name: string; category: Category;
  milestones: number; evidence_current: boolean; evidence_id: string | null;
  status: "planned" | "practicing" | "ready_for_review" | "completed"; roadmap: string[] };
type Report = {
  roles: string[]; sample: number; with_skills: number; scanned: number; truncated: boolean;
  minimum_sample: number; lookback_days: number; skills: Skill[]; certifications: Topic[];
  alternatives: { role: string; listings: number; transferable: { name: string; evidence: Evidence[] }[]; examples: Example[] }[];
  resume: { name: string; draft_jobs: number; evidence: Evidence[]; text: string; submitted_versions: number; interviewed_versions: number }[];
  outcomes: { submitted: number; responded: number; interviewed: number; pending: number };
};

const input = "profile-input block rounded-lg border p-2";
const button = "retry-button rounded-lg border px-3 py-2";
const statusLabels = { demonstrated: "Demonstrated", confirmed: "Confirmed record", unconfirmed: "Needs evidence review", missing: "No matching record" };
const progressLabels = { planned: "Planned", practicing: "In progress", ready_for_review: "Ready for confirmation", completed: "Confirmed complete" };

function Sources({ examples, evidence }: { examples?: Example[]; evidence: Evidence[] }) {
  if (!examples?.length && !evidence.length) return null;
  return <details>
    <summary className="cursor-pointer underline">Supporting records</summary>
    {examples && <ul className="list-disc pl-5">{examples.map((item) => <li key={item.id}>
      {item.url ? <a className="underline" href={item.url} target="_blank" rel="noopener noreferrer">{item.title ?? "Listing"}</a>
        : item.title ?? "Listing"}{item.company && ` · ${item.company}`}
    </li>)}</ul>}
    {evidence.length > 0 && <ul className="list-disc pl-5">{evidence.map((item) => <li key={item.id}>
      {item.basis} · <a className="underline" href="#knowledge">Knowledge Base record</a> <code className="break-all">{item.id}</code>
    </li>)}</ul>}
  </details>;
}

export default function CareerGuidancePanel({ roadmap }: { roadmap: boolean }) {
  const [careers, setCareers] = useState<Career[]>();
  const [career, setCareer] = useState("");
  const [filters, setFilters] = useState({ role: "", region: "", industry: "" });
  const [report, setReport] = useState<Report>();
  const [goals, setGoals] = useState<Goal[]>();
  const [name, setName] = useState("");
  const [category, setCategory] = useState<Category>("skill");
  const [confirmation, setConfirmation] = useState<{ goal: Goal; add: boolean }>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const goalPath = (id: string) => `/careers/${id}/goals`;

  async function request<T>(path: string, method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api/career-guidance" + path, {
      method, cache: "no-store", headers: { ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Career guidance is unavailable.");
    return data;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Career guidance is unavailable."); }
    finally { setBusy(false); }
  }

  async function track(goalName: string, kind: Category, companion?: string | null) {
    setGoals(await request<Goal[]>(goalPath(career), "POST", { name: goalName, category: kind, companion }));
    setNotice("Learning goal saved.");
  }

  function topicDetails(item: Topic, kind: Category, companion?: string | null) {
    const tracked = goals?.some((goal) => goal.category === kind && goal.name.toLowerCase() === item.name.toLowerCase());
    return <>
      <Sources examples={item.examples} evidence={item.evidence} />
      {item.roadmap.length > 0 && <>
        <ol className="list-decimal pl-6">{item.roadmap.map((step) => <li key={step}>{step}</li>)}</ol>
        <button type="button" className={button} disabled={busy || tracked || item.name.length > 100}
          onClick={() => void act(() => track(item.name, kind, companion && companion.length <= 100 ? companion : null))}>
          {tracked ? "Goal tracked" : "Track this goal"}
        </button>
      </>}
    </>;
  }

  return <section id="career-guidance" className="space-y-4 rounded-lg border p-4">
    <h3 className="text-lg font-semibold">{roadmap ? "Learning goals" : "Skill gaps and career recommendations"}</h3>
    {!careers && <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
      setCareers(await request<Career[]>("/careers"));
    })}>Open career guidance</button>}
    {careers && !careers.length && <p><a className="underline" href="#resume-tailoring">Create a career profile</a> to analyze target roles.</p>}
    {!!careers?.length && <form className="flex flex-wrap items-end gap-3" onSubmit={(event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      void act(async () => {
        const query = Object.fromEntries(Object.entries(filters).map(([key, value]) => [key, value.trim() || null]));
        setReport(await request<Report>("/report", "POST", { career_id: career, ...query }));
      });
    }}>
      <label>Career profile<select className={input} value={career} required disabled={busy} onChange={(event) => {
        const id = event.target.value;
        setCareer(id);
        setReport(undefined);
        setGoals(undefined);
        setConfirmation(undefined);
        setFilters({ role: "", region: "", industry: "" });
        setName("");
        if (id) void act(async () => setGoals(await request<Goal[]>(goalPath(id))));
      }}>
        <option value="">Choose a profile</option>{careers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      {career && <>
        <label>Role filter<input className={input} value={filters.role} maxLength={100} placeholder="Saved target roles"
          onChange={(event) => setFilters({ ...filters, role: event.target.value })} /></label>
        <label>Region or location<input className={input} value={filters.region} maxLength={100}
          onChange={(event) => setFilters({ ...filters, region: event.target.value })} /></label>
        <label>Industry<input className={input} value={filters.industry} maxLength={100}
          onChange={(event) => setFilters({ ...filters, industry: event.target.value })} /></label>
        <button className={button} type="submit" disabled={busy}>{busy ? "Working" : "Analyze listings"}</button>
      </>}
    </form>}
    {notice && <p role="status">{notice}</p>}
    {report && <div hidden={roadmap} className="space-y-4">
      {report.roles.length ? <p>Target roles · {report.roles.join(", ")}</p> : <p>Save target roles in the career profile or enter a role filter.</p>}
      <p>{report.sample} relevant listings · {report.with_skills} with supported skill lists · {report.lookback_days}-day lookback.
        These counts describe FRIDAY’s discovered listings. {report.truncated && "Analysis uses the most recently observed subset."}</p>
      {report.with_skills < report.minimum_sample && <p>There is too little structured evidence to prioritize a learning roadmap.</p>}
      {!!report.skills.length && <div className="space-y-2">
        <h4 className="font-semibold">Observed skill demand</h4>
        {report.skills.map((item) => <details className="space-y-2 rounded border p-2" key={item.key}>
          <summary className="cursor-pointer">{item.name} · {statusLabels[item.state]} · {item.required} required, {item.preferred} preferred</summary>
          {Object.entries({ Roles: item.roles, Regions: item.regions, Industries: item.industries }).map(([label, entries]) =>
            Object.keys(entries).length > 0 && <p key={label}>{label} · {Object.entries(entries).map(([value, count]) => `${value} (${count})`).join(", ")}</p>)}
          {topicDetails(item, "skill", item.companion)}
        </details>)}
      </div>}
      {!!report.certifications.length && <div className="space-y-2">
        <h4 className="font-semibold">Credentials mentioned in listings</h4>
        {report.certifications.map((item) => <details className="space-y-2 rounded border p-2" key={item.name}>
          <summary className="cursor-pointer">{item.name} · {item.listings} listings · {statusLabels[item.state]}</summary>
          {topicDetails(item, "certification")}
        </details>)}
      </div>}
      {!!report.alternatives.length && <div className="space-y-2">
        <h4 className="font-semibold">Adjacent roles to explore</h4>
        {report.alternatives.map((item) => <div key={item.role}>
          <p>{item.role} · {item.listings} listings with recurring overlap · {item.transferable.map((skill) => skill.name).join(", ")}</p>
          <Sources examples={item.examples} evidence={[...new Map(item.transferable.flatMap((skill) => skill.evidence).map((record) => [record.id, record])).values()]} />
        </div>)}
      </div>}
      <div className="space-y-2">
        <h4 className="font-semibold">Resume evidence review</h4>
        <p>Recent outcomes for this profile · {report.outcomes.submitted} submitted · {report.outcomes.responded} responses · {report.outcomes.interviewed} interview invitations · {report.outcomes.pending} pending.</p>
        {report.resume.length ? report.resume.map((item) => <div key={item.name}>
          <p>{item.name} is absent from visible editable sections on drafts for {item.draft_jobs} matching listings. {item.text}</p>
          {item.submitted_versions > 0 && <p>Matching submitted versions account for {item.submitted_versions} submissions and {item.interviewed_versions} interview invitations in the reporting window.</p>}
          <Sources evidence={item.evidence} />
        </div>) : <p>No resume improvement recommendation supported by the current sample and drafts.</p>}
      </div>
    </div>}
    {!roadmap && <a className="underline" href="#learning-roadmap">Open learning roadmap</a>}
    {career && goals && <div hidden={!roadmap} className="space-y-3">
      <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
        event.preventDefault();
        void act(async () => { await track(name, category); setName(""); });
      }}>
        <label>Goal name<input className={input} required maxLength={100} value={name} onChange={(event) => setName(event.target.value)} /></label>
        <label>Type<select className={input} value={category} onChange={(event) => setCategory(event.target.value as Category)}>
          <option value="skill">Skill</option><option value="certification">Certification</option>
        </select></label>
        <button className={button} type="submit" disabled={busy}>Add goal</button>
      </form>
      {goals.map((goal) => <article className="space-y-2 rounded border p-3" key={goal.id}>
        <h5 className="font-semibold">{goal.name} · {progressLabels[goal.status]}</h5>
        {goal.evidence_id && !goal.evidence_current && <p>The previously linked evidence is no longer confirmed or current.</p>}
        <ol className="list-decimal pl-6">{goal.roadmap.map((step) => <li key={step}>{step}</li>)}</ol>
        <label>Milestones completed<select className={input} value={goal.milestones} disabled={busy}
          onChange={(event) => {
            const milestones = Number(event.target.value);
            setConfirmation(undefined);
            void act(async () => setGoals(await request<Goal[]>(`${goalPath(career)}/${goal.id}`, "PUT", { expected_version: goal.version, milestones })));
          }}>{[0, 1, 2, 3].map((step) => <option key={step} value={step}>{step} of 3</option>)}</select></label>
        {goal.status === "ready_for_review" && <div className="space-y-2">
          <p><a className="underline" href="#knowledge">Review evidence in the Knowledge Base</a>.</p>
          {confirmation?.goal.id !== goal.id ? <button type="button" className={button} disabled={busy}
            onClick={() => setConfirmation({ goal, add: false })}>Review completion</button> :
            <div className="space-y-2">
              {goal.category === "skill" && <label className="block"><input type="checkbox" checked={confirmation.add}
                onChange={(event) => setConfirmation({ goal, add: event.target.checked })} />{" "}
                I confirm I acquired {goal.name}. If there is no matching confirmed evidence, add it as a confirmed skill with no proficiency level.</label>}
              <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
                setGoals(await request<Goal[]>(`${goalPath(career)}/${goal.id}/confirm`, "POST",
                  { expected_version: goal.version, confirm: true, add_skill: confirmation.add }));
                setConfirmation(undefined);
                setNotice("Learning goal confirmed.");
              })}>{confirmation.add ? "Confirm skill and complete goal" : "Use confirmed evidence to complete goal"}</button>
              <button type="button" className={button} onClick={() => setConfirmation(undefined)}>Cancel review</button>
            </div>}
        </div>}
      </article>)}
    </div>}
  </section>;
}
