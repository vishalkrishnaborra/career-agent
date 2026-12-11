"use client";

import { apiFetch } from "./session";

import { useState } from "react";

type Career = { id: string; name: string };
type Focus = "assessment" | "skills" | "outcomes" | "opportunities" | "resume" | "interview";
type Recommendation = { key: string; kind: Focus; title: string; reason: string; references: string[]; uncertainty?: string };
type Review = {
  id: string; created: string; focus: Focus; roles: string[]; previous_id: string | null; updated_preferences: boolean;
  preferences: { industries: string[]; regions: Record<string, number>; work_modes: string[] };
  counts: Record<string, number>; changes: Record<string, number>; evidence: Record<string, number>;
  memory: Record<string, string>; recommendations: Recommendation[];
  goals: { id: string; name: string; milestones: number; status: string }[];
};
type Progress = "planned" | "in_progress" | "completed";
type Action = { id: string; version: number; recommendation: Recommendation; changes: { status: Progress; at: string }[] };
type Application = { id: string; title: string | null; employer: string | null };
type Prompt = { id: string; question: string; evidence: { text: string; entry_id: string; category: string }[] };
type Practice = { role: string | null; employer: string | null; questions: Prompt[] };
type Feedback = { guidance: string; checks: { label: string; signal: boolean; suggestion: string }[] };
type Run = { id: string; status: string; career_assessment_id?: string };

const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
const links: Record<Focus, string> = {
  assessment: "#resume-tailoring", skills: "#career-guidance", outcomes: "#analytics",
  opportunities: "#job-discovery", resume: "#resume-tailoring", interview: "#career-practice",
};
const labels: Record<string, string> = {
  sample: "Relevant listings", with_skills: "Listings with skills", priority_gaps: "Priority gaps",
  submitted: "Submissions", responded: "Responses", interviewed: "Interview invitations",
  pending: "Pending outcomes", completed_goals: "Confirmed goals",
};
const progress = { planned: "Planned", in_progress: "In progress", completed: "Completed" };
const title = (text: string) => text.replaceAll("_", " ");
const time = (value: string) => new Date(value).toLocaleString();

export default function CareerWorkflowsPanel({ runs, memory, onStarted }: {
  runs: Run[]; memory: { career_id: string | null; thread_id: string | null };
  onStarted: (id: string) => Promise<void>;
}) {
  const [careers, setCareers] = useState<Career[]>();
  const [career, setCareer] = useState("");
  const [reviews, setReviews] = useState<Review[]>([]);
  const [reviewId, setReviewId] = useState("");
  const [actions, setActions] = useState<Action[]>([]);
  const [question, setQuestion] = useState("What should I work on next in my career?");
  const [runId, setRunId] = useState("");
  const [apps, setApps] = useState<Application[]>([]);
  const [application, setApplication] = useState("");
  const [practice, setPractice] = useState<Practice>();
  const [prompt, setPrompt] = useState<Prompt>();
  const [answer, setAnswer] = useState("");
  const [feedback, setFeedback] = useState<Feedback>();
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  async function request<T>(path: string, method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api" + path, {
      method, cache: "no-store", headers: { ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Career workspace request failed.");
    return data;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Career workspace request failed."); }
    finally { setBusy(false); }
  }

  const path = (id: string) => `/career-workflows/careers/${id}`;
  const currentRun = runs.find((run) => run.id === runId);
  const review = reviews.find((item) => item.id === reviewId);

  async function load(id: string, newest?: string) {
    const [history, plan, applications] = await Promise.all([
      request<Review[]>(path(id) + "/history"),
      request<Action[]>(path(id) + "/actions"),
      request<Application[]>(path(id) + "/practice"),
    ]);
    setReviews(history);
    setReviewId(newest && history.some((item) => item.id === newest) ? newest : history[0]?.id ?? "");
    setActions(plan);
    setApps(applications);
  }

  return <section id="career-workflows" className="space-y-4 rounded-lg border p-4">
    <h3 className="text-lg font-semibold">Personalized career reviews</h3>
    {!careers && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
      setCareers(await request<Career[]>("/career-guidance/careers"));
    })}>Open career workspace</button>}
    {careers && !careers.length && <p><a className="underline" href="#resume-tailoring">Create a career profile</a> to start a review.</p>}
    {!!careers?.length && <label>Career profile<select className={input} value={career} disabled={busy} onChange={(event) => {
      const id = event.target.value;
      setCareer(id);
      setReviews([]); setActions([]); setApps([]); setRunId(""); setReviewId("");
      setPractice(undefined); setPrompt(undefined); setApplication(""); setAnswer(""); setFeedback(undefined);
      if (id) void act(() => load(id));
    }}>
      <option value="">Choose a profile</option>{careers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>}
    {notice && <p role="status">{notice}</p>}
    {career && <>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
        event.preventDefault();
        void act(async () => {
          const run = await request<Run>("/career-workflows/question", "POST", {
            career_id: career, question, request_id: crypto.randomUUID(), thread_id: memory.career_id === career ? memory.thread_id : null,
          });
          setRunId(run.id);
          await onStarted(run.id);
        });
      }}>
        <label>Ask about your career<input className={input + " w-full min-w-64"} value={question} minLength={3} maxLength={400} required
          onChange={(event) => setQuestion(event.target.value)} /></label>
        <button type="submit" className={button} disabled={busy}>Ask the supervisor</button>
        <button type="button" className={button} disabled={busy} onClick={() =>
          void act(() => load(career, currentRun?.career_assessment_id))}>Refresh career records</button>
      </form>
      <p className="text-sm">Ask about your overall strategy, skill gaps, opportunities, resume, application outcomes, or interview practice.</p>
      {currentRun && <p>Supervisor status · {title(currentRun.status)}.{" "}
        <a className="underline" href="#workflow-executions">Review execution and approvals</a>.{" "}
        {currentRun.career_assessment_id && <button type="button" className="underline" disabled={busy}
          onClick={() => void act(() => load(career, currentRun.career_assessment_id))}>Open the saved assessment</button>}</p>}
      {!!reviews.length && <label>Saved assessment<select className={input} value={reviewId} onChange={(event) => setReviewId(event.target.value)}>
        {reviews.map((item) => <option key={item.id} value={item.id}>{time(item.created)} · {item.focus}</option>)}
      </select></label>}
      {review && <div className="space-y-3">
        <h4 className="font-semibold">Assessment</h4>
        <p>Target roles · {review.roles.join(", ") || "None set"}</p>
        {!!review.preferences.work_modes.length && <p>Work modes · {review.preferences.work_modes.map(title).join(", ")}</p>}
        {!!review.preferences.industries.length && <p>Industries · {review.preferences.industries.join(", ")}</p>}
        {!!Object.keys(review.preferences.regions).length && <p>Regions · {Object.keys(review.preferences.regions).join(", ")}</p>}
        {!!Object.keys(review.memory).length && <p>Context used · {Object.keys(review.memory).map(title).join(" · ")}. <a className="underline" href="#agent-memory">Review memory settings</a></p>}
        <dl className="grid gap-2 sm:grid-cols-2">{Object.entries(review.counts).map(([key, count]) => <div key={key} className="flex flex-wrap gap-2">
          <dt>{labels[key] ?? title(key)}</dt><dd>{count}{review.changes[key] !== undefined && <> ({review.changes[key] > 0 ? "+" : ""}{review.changes[key]} since the prior assessment)</>}</dd>
        </div>)}</dl>
        {review.previous_id && <p className="text-sm">The reviews use rolling discovery and submission windows.{review.updated_preferences && " The profile or its effective preferences changed between reviews."}</p>}
        {!!Object.keys(review.evidence).length && <p>Confirmed evidence · {Object.entries(review.evidence).map(([key, value]) => `${value} ${key}`).join(" · ")}</p>}
        {!!review.goals.length && <p>Learning goals · {review.goals.map((goal) => `${goal.name} (${title(goal.status)})`).join(" · ")}</p>}
        <h4 className="font-semibold">Prioritized recommendations</h4>
        {review.recommendations.length === 0 && <p>There is insufficient current evidence for a recommendation.</p>}
        <ol className="list-decimal space-y-3 pl-6">{review.recommendations.map((item) => {
          const tracked = actions.some((action) => action.recommendation.key === item.key);
          return <li key={item.key}>
            <a className="underline" href={links[item.kind]}>{item.title}</a>
            <p>{item.reason}</p>
            {item.uncertainty && <p className="supporting-text">{item.uncertainty}</p>}
            {item.uncertainty && (item.kind === "opportunities" || item.kind === "resume") &&
              <a href="#adaptive-learning" className="underline">Review strategy settings</a>}
            {!!item.references.length && <details><summary className="cursor-pointer">Source record references</summary>
              <ul className="pl-4">{item.references.map((ref) => <li key={ref}><code className="break-all">{ref}</code></li>)}</ul>
            </details>}
            <button type="button" className={button} disabled={busy || tracked} onClick={() => void act(async () => {
              setActions(await request<Action[]>(path(career) + "/actions", "POST", { review_id: review.id, key: item.key }));
            })}>{tracked ? "In action plan" : "Add to action plan"}</button>
          </li>;
        })}</ol>
      </div>}
      <div className="space-y-2">
        <h4 className="font-semibold">Action plan</h4>
        {actions.length === 0 && <p>Add a recommendation to track your progress.</p>}
        {actions.map((item) => <article className="space-y-2 rounded border p-3" key={item.id}>
          <h5 className="font-medium">{item.recommendation.title}</h5>
          <label>Progress<select className={input} disabled={busy} value={item.changes.at(-1)?.status} onChange={(event) => {
            const status = event.target.value;
            void act(async () => setActions(await request<Action[]>(path(career) + "/actions/" + item.id, "PUT",
              { expected_version: item.version, status })));
          }}>{Object.entries(progress).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
          <details><summary className="cursor-pointer">Progress history</summary><ol className="list-decimal pl-5">
            {item.changes.map((change, index) => <li key={index}>{time(change.at)} · {progress[change.status]}</li>)}
          </ol></details>
        </article>)}
      </div>
      <div id="career-practice" className="space-y-2">
        <h4 className="font-semibold">Interview practice</h4>
        {apps.length === 0 ? <p><a className="underline" href="#applications">Choose or create a tracked application</a> for this profile.</p> :
          <label>Application<select className={input} value={application} disabled={busy} onChange={(event) => {
            const id = event.target.value;
            setApplication(id); setPractice(undefined); setPrompt(undefined); setAnswer(""); setFeedback(undefined);
            if (id) void act(async () => setPractice(await request<Practice>(path(career) + "/practice/" + id)));
          }}><option value="">Choose an application</option>{apps.map((item) => <option key={item.id} value={item.id}>{item.title} · {item.employer}</option>)}</select></label>}
        {practice && <label>Practice question<select className={input} disabled={busy} value={prompt?.id ?? ""} onChange={(event) => {
          setPrompt(practice.questions.find((item) => item.id === event.target.value)); setAnswer(""); setFeedback(undefined);
        }}><option value="">Choose a question</option>{practice.questions.map((item) => <option key={item.id} value={item.id}>{item.question}</option>)}</select></label>}
        {prompt && <form className="space-y-2" onSubmit={(event) => {
          event.preventDefault();
          void act(async () => setFeedback(await request<Feedback>(path(career) + "/practice/" + application, "POST",
            { prompt_id: prompt.id, answer })));
        }}>
          <p>{prompt.question}</p>
          {prompt.evidence.length > 0 ? <ul className="list-disc pl-5">{prompt.evidence.map((fact, index) =>
            <li key={fact.entry_id + index}>{fact.text}</li>)}</ul> : <p>No matching example was found in the current interview brief.</p>}
          <label>Your practice answer<textarea className={input + " w-full"} minLength={12} maxLength={3000} required rows={4}
            value={answer} onChange={(event) => { setAnswer(event.target.value); setFeedback(undefined); }} /></label>
          <button type="submit" className={button} disabled={busy}>Review answer locally</button>
          {feedback && <><p>{feedback.guidance}</p><ul className="list-disc pl-5">{feedback.checks.map((item) =>
            <li key={item.label}>{item.label} · {item.signal ? "Wording cue found" : item.suggestion}</li>)}</ul></>}
        </form>}
      </div>
    </>}
  </section>;
}
