"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { GoalPlan, type Approval, type GoalStep, type GoalProgress } from "./execution-controls";
import { apiFetch, useHostedWorkspace } from "./session";
import Mascot from "./mascot";
import { uploadEvidence, documentAccept, documentCategories } from "./document-upload";

type Thread = { id: string; updated?: string };

function ConversationPdf({ href, label }: { href: string; label: string }) {
  const hosted = useHostedWorkspace();
  const [error, setError] = useState("");
  if (!hosted) return <a className="underline" target="_blank" rel="noreferrer" href={href}>{label}</a>;
  async function openPdf() {
    const tab = window.open("about:blank", "_blank");
    if (!tab) { setError("Allow a new tab to open the PDF."); return; }
    tab.opener = null;
    setError("");
    try {
      const response = await apiFetch(href);
      if (!response.ok || response.headers.get("Content-Type") !== "application/pdf") throw new Error();
      const url = URL.createObjectURL(await response.blob());
      tab.location.replace(url);
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch {
      tab.close();
      setError("The PDF could not be loaded.");
    }
  }
  return <span><button type="button" className="underline" onClick={() => void openPdf()}>{label}</button>
    {error && <span role="alert"> {error}</span>}</span>;
}
type Job = { id: string; title: string | null; company: string | null; score?: number; eligibility?: string };
type Turn = { id: string; text: string; intent: string; note: string | null; workflow_id: string | null;
  target_turn: string | null; selected_job: string | null; action: string | null; retryable: boolean };
type Options = { careers: { id: string; name: string }[]; sources: { id: string; name: string }[]; applications: Job[] };
type Draft = { job_id: string; title: string | null; draft_id: string | null; issues: string[];
  resume: { version: number; render_id: string | null; status: string } | null;
  letter: { version: number; render_id: string | null; status: string } | null };
type Run = { id: string; status: string; stage: string; agents: string[]; completed_stages: string[]; tool_calls: number; issues: string[];
  approval: Approval | null; activity: { at: string; tool: string; tool_status: string | null }[];
  discovery: { total: number; matches: Job[] } | null; sources: { source_id: string; status: string; added: number }[];
  documents?: Draft[]; application?: Job & { ready: boolean; unanswered: number; concerns: string[] };
  career?: { roles: string[]; recommendations: { key: string; title: string; reason: string; uncertainty?: string }[] };
  goal_steps?: GoalStep[]; goal_progress?: GoalProgress[]; semantic_suggestions?: number | null;
  summary?: string | null;
};

const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
type HomeBrief = { greeting: string; discovered: number; applications_created: number; recorded_submissions: number;
  workflow_approvals: number; document_reviews: number; batch_reviews: number; outreach_drafts: number;
  upcoming_actions: number; interventions: number };
const words = (value: string) => value.replaceAll("_", " ");
const date = (value?: string) => value ? new Date(value).toLocaleString() : "New conversation";
const requested = (type: string, detail: string | Job) => window.dispatchEvent(new CustomEvent(type, { detail }));

async function request<T>(path: string, method = "GET", payload?: object, signal?: AbortSignal): Promise<T> {
  const response = await apiFetch("/api/conversations" + path, {
    method, headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined, signal,
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "The conversation request failed.");
  return body;
}

function RunCard({ run, turn, busy, control, choose }: {
  run: Run; turn: Turn; busy: boolean; control: (action: string, revision?: number) => void; choose: (job: Job) => void;
}) {
  const approval = run.approval;
  const running = run.status === "running";
  const interrupted = run.status === "interrupted";
  return <div className="conversation-run space-y-3">
    <p role="status" className="capitalize">{words(run.status)}</p>
    {run.summary && <p>{run.summary}</p>}
    <details>
    <summary>Execution details</summary>
    <div className="space-y-3 pt-2">
    <p className="supporting-text">{words(run.stage)} · {run.tool_calls} tool calls</p>
    {running && <progress aria-label="Workflow stages completed" value={run.completed_stages.length} max={4} className="w-full" />}
    {!!run.agents.length && <p className="supporting-text">Agents · {run.agents.map(words).join(", ")}</p>}
    {!!run.issues.length && <p className="supporting-text">Workflow issues · {run.issues.map(words).join(", ")}</p>}
    <GoalPlan steps={run.goal_steps} progress={run.goal_progress} status={run.status} />
    {run.semantic_suggestions != null && <p>{run.semantic_suggestions} possible skill equivalents from local AI. Review them in Workflows.</p>}
    {!!run.activity.length && <details><summary>Agent activity</summary><ul className="list-disc pl-5">
      {run.activity.map((item, index) => <li key={index}>{words(item.tool)} · {item.tool_status ? words(item.tool_status) : "started"}</li>)}
    </ul></details>}
    </div></details>
    {approval?.status === "pending" && <details className="conversation-approval">
      <summary>Review required</summary>
      <div className="space-y-2 pt-2">
      <p>{words(approval.preview.kind)} · {approval.preview.tools.map(words).join(", ")}</p>
      <p>Revision {approval.revision} · Expires {date(approval.expires_at)}</p>
      <details open><summary>Exact approval scope</summary>
        <pre className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(approval.preview, null, 2)}</pre>
      </details>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={busy} onClick={() => control("approve", approval.revision)}>Approve this scope</button>
        <button type="button" className={button} disabled={busy} onClick={() => control("reject", approval.revision)}>Reject</button>
      </div>
    </div></details>}
    <div className="flex flex-wrap items-center gap-2">
      {running && <button type="button" className={button} disabled={busy} onClick={() => control("pause")}>Pause</button>}
      {interrupted && <button type="button" className={button} disabled={busy} onClick={() => control("resume")}>Resume</button>}
      {(running || interrupted || run.status === "awaiting_approval") &&
        <button type="button" className={button} disabled={busy} onClick={() => control("cancel")}>Cancel</button>}
      {turn.action && <p className="supporting-text">Requested action · {words(turn.action)}</p>}
      <a className="underline" href="#workflow-executions" onClick={() => requested("friday:open-workflow", run.id)}>Open workflow</a>
    </div>
    {!!run.sources.length && <ul className="list-disc pl-5">{run.sources.map((source) =>
      <li key={source.source_id}>Source {source.source_id.slice(0, 8)} · {words(source.status)} · {source.added} added</li>)}</ul>}
    {run.discovery && <details open>
      <summary>{run.discovery.total} matching listings · Estimated local fit</summary>
      <p><a className="underline" href="#ranked-matches">Open Opportunities</a></p>
      {run.discovery.matches.map((item, index) => <article className="conversation-result space-y-1" key={item.id}>
        <p className="font-medium">{index + 1}. {item.title ?? "Untitled listing"} · {item.company ?? "Unknown employer"}</p>
        <p className="supporting-text">Fit {item.score}/100 · Eligibility {item.eligibility}</p>
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" className={button} onClick={() => choose(item)}>Use this job in conversation</button>
          <a href="#listing-details" className="underline" onClick={() => requested("friday:open-listing", item.id)}>Open job details</a>
        </div>
      </article>)}
    </details>}
    {run.documents?.map((item) => <article className="conversation-result space-y-1" key={item.job_id}>
      <p className="font-medium">{item.title ?? "Selected job"}</p>
      {item.issues.length > 0 && <p>Needs review · {item.issues.map(words).join(", ")}</p>}
      {item.resume && <p>Resume version {item.resume.version} · {words(item.resume.status)}</p>}
      {item.letter && <p>Cover letter version {item.letter.version} · {words(item.letter.status)}</p>}
      <div className="flex flex-wrap gap-3">
        {item.draft_id && <a className="underline" href="#resume-drafts"
          onClick={() => requested("friday:open-prepared-draft", item.draft_id!)}>Review prepared documents</a>}
        {item.draft_id && item.resume?.render_id && <ConversationPdf label="Preview resume PDF"
          href={`/api/tailoring/drafts/${item.draft_id}/comparison-pdf?version=${item.resume.version}`} />}
        {item.draft_id && item.letter?.render_id && <ConversationPdf label="Preview cover letter PDF"
          href={`/api/tailoring/drafts/${item.draft_id}/letter/${item.letter.render_id}?version=${item.letter.version}`} />}
      </div>
    </article>)}
    {run.application && <div className="space-y-1">
      <p>Current readiness · {run.application.ready ? "Ready for review" : "Needs attention"} · {run.application.unanswered} unanswered</p>
      {!!run.application.concerns.length && <p>{run.application.concerns.map(words).join(", ")}</p>}
      <a href="#application-preparation" className="underline"
        onClick={() => requested("friday:open-application-record", run.application!.id)}>Review application and resolve questions</a>
    </div>}
    {run.career && <div className="space-y-2">
      <p>Career review · {run.career.roles.join(", ") || "No target roles selected"}</p>
      <ul className="list-disc pl-5">{run.career.recommendations.slice(0, 5).map((item) =>
        <li key={item.key}><strong>{item.title}</strong><p>{item.reason}</p>
          {item.uncertainty && <p className="supporting-text">{item.uncertainty}</p>}</li>)}</ul>
      <a className="underline" href="#career-workflows">Open career reviews</a>
    </div>}
  </div>;
}

export default function ConversationPanel({ activeWorkspace, home }: { activeWorkspace: boolean; home: boolean }) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [thread, setThread] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [active, setActive] = useState("");
  const [run, setRun] = useState<Run>();
  const [text, setText] = useState("");
  const [job, setJob] = useState<Job>();
  const [clearJob, setClearJob] = useState(false);
  const [career, setCareer] = useState("");
  const [application, setApplication] = useState("");
  const [sources, setSources] = useState<string[]>([]);
  const [options, setOptions] = useState<Options>();
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [brief, setBrief] = useState<HomeBrief>();
  const [briefUnavailable, setBriefUnavailable] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [category, setCategory] = useState("resume");
  const [attachmentNote, setAttachmentNote] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const composerForm = useRef<HTMLFormElement>(null);
  const pending = useRef<{ thread: string; key: string; id: string; home: boolean } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void request<Thread[]>("", "GET", undefined, controller.signal)
      .then((items) => { if (!controller.signal.aborted) setThreads(items); })
      .catch(() => { if (!controller.signal.aborted) setError("Conversation history is unavailable."); });
    const handler = (event: Event) => { setJob((event as CustomEvent<Job>).detail); setClearJob(false); };
    window.addEventListener("friday:discuss-job", handler);
    return () => { controller.abort(); window.removeEventListener("friday:discuss-job", handler); };
  }, []);

  const welcome = home || !turns.length;
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!activeWorkspace || !viewport) return;
    let frame = 0;
    function keepComposerVisible() {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => {
        const form = composerForm.current;
        const field = composer.current;
        if (!form || !field || document.activeElement !== field || !viewport ||
            viewport.scale !== 1 || !window.matchMedia("(max-width: 52rem)").matches) return;
        const bottom = viewport.offsetTop + viewport.height;
        const send = form.querySelector<HTMLButtonElement>('button[type="submit"]');
        if (!send) return;
        const input = field.getBoundingClientRect();
        const needed = send.getBoundingClientRect().bottom - bottom + 12;
        const available = input.top - viewport.offsetTop - 12;
        const offset = Math.min(needed, available);
        if (needed > 0 && offset > 0) window.scrollBy(0, offset);
      });
    }
    viewport.addEventListener("resize", keepComposerVisible);
    return () => {
      viewport.removeEventListener("resize", keepComposerVisible);
      window.cancelAnimationFrame(frame);
    };
  }, [activeWorkspace]);
  useEffect(() => {
    if (!activeWorkspace || !home) return;
    const controller = new AbortController();
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    let inFlight = false;
    let retry: ReturnType<typeof setTimeout>;
    async function loadBrief() {
      if (inFlight || controller.signal.aborted) return;
      clearTimeout(retry);
      inFlight = true;
      try {
        const response = await apiFetch("/api/briefings/home?" + new URLSearchParams({ timezone }), {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
        });
        if (!response.ok) throw new Error("Briefing unavailable");
        const summary: HomeBrief = await response.json();
        if (!controller.signal.aborted) {
          setBrief(summary);
          setBriefUnavailable(false);
        }
      } catch {
        if (!controller.signal.aborted) {
          setBriefUnavailable(true);
          retry = setTimeout(() => void loadBrief(), 15000);
        }
      } finally {
        inFlight = false;
      }
    }
    void loadBrief();
    window.addEventListener("online", loadBrief);
    window.addEventListener("focus", loadBrief);
    return () => {
      controller.abort();
      clearTimeout(retry);
      window.removeEventListener("online", loadBrief);
      window.removeEventListener("focus", loadBrief);
    };
  }, [activeWorkspace, home]);

  const selected = turns.find((item) => item.id === active);
  const expectedWorkflow = selected?.workflow_id ?? turns.find((item) => item.id === selected?.target_turn)?.workflow_id;
  const currentRun = run && run.id === expectedWorkflow ? run : undefined;
  const attached = !!(selected?.workflow_id || selected?.target_turn);
  useEffect(() => {
    if (!thread || !active || !attached) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function update() {
      try {
        const next = await request<Run>(`/${thread}/turns/${active}`, "GET", undefined, controller.signal);
        if (controller.signal.aborted) return;
        setRun(next);
        setPollError("");
        if (["running", "awaiting_approval"].includes(next.status)) timer = setTimeout(update, 1100);
      } catch {
        if (!controller.signal.aborted) {
          setPollError("Live status is unavailable. Retrying.");
          timer = setTimeout(update, 2500);
        }
      }
    }
    void update();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [thread, active, attached, reload]);

  async function act(action: () => Promise<void>) {
    setError(""); setBusy(true);
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Conversation request failed."); }
    finally { setBusy(false); }
  }

  async function open(id: string) {
    const items = await request<Turn[]>("/" + id);
    setThread(id); setTurns(items); setRun(undefined); setPollError("");
    setActive(items.findLast((item) => item.workflow_id || item.target_turn)?.id ?? "");
    setJob(undefined); setClearJob(false); setCareer(""); setApplication(""); setSources([]); setText(""); pending.current = null;
  }

  async function create() {
    const item = await request<Thread>("", "POST");
    setThreads((prior) => [item, ...prior]);
    setThread(item.id); setTurns([]); setActive(""); setRun(undefined);
    return item.id;
  }

  function updateTurn(item: Turn) {
    setTurns((previous) => previous.some((entry) => entry.id === item.id)
      ? previous.map((entry) => entry.id === item.id ? item : entry) : [...previous, item]);
    setRun(undefined); setPollError(""); setActive(item.id); setReload((prior) => prior + 1);
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    await act(async () => {
      const id = home ? (pending.current?.home ? pending.current.thread : await create()) : thread || await create();
      const scope = { text: text.trim(), job_id: job?.id ?? null, career_id: career || null,
        application_id: application || null, source_ids: sources, clear_job: clearJob };
      const key = JSON.stringify(scope);
      if (pending.current?.thread !== id || pending.current.key !== key) {
        pending.current = { thread: id, key, id: crypto.randomUUID(), home };
      }
      const item = await request<Turn>(`/${id}/messages`, "POST", { ...scope, request_id: pending.current.id });
      pending.current = null;
      setText(""); setSources([]); setClearJob(false);
      updateTurn(item);
      if (home) window.location.hash = "conversations";
    });
  }

  function control(item: Turn, action: string, revision?: number) {
    void act(async () => {
      const result = await request<Run | Turn>(`/${thread}/turns/${item.id}`, "POST", { action, revision });
      if ("workflow_id" in result) updateTurn(result);
      else { setRun(result); setReload((prior) => prior + 1); }
    });
  }

  function saveAttachment() {
    if (!file) return;
    void act(async () => {
      await uploadEvidence(file, category);
      setFile(null);
      setAttachmentNote("Saved to your evidence library.");
      if (picker.current) picker.current.value = "";
    });
  }

  const examples = job
    ? ["Evaluate this job", "Prepare a resume for this job", "How can I improve my career strategy?"]
    : ["Find internships", "Find jobs and review my evidence", "How can I improve my career strategy?"];
  const approvals = (brief?.workflow_approvals ?? 0) + (brief?.document_reviews ?? 0) + (brief?.batch_reviews ?? 0);

  return <div className="conversation-workspace" data-welcome={welcome}>
    <details className="conversation-toolbar" hidden={home}>
      <summary>Conversations</summary>
      <div className="flex flex-wrap items-end gap-3 pt-2">
      {!!threads.length && <label>Conversation history<select className={input} value={thread} disabled={busy} onChange={(event) => {
        if (event.target.value) void act(() => open(event.target.value));
      }}>
        <option value="">Choose a saved conversation</option>
        {threads.map((item) => <option key={item.id} value={item.id}>{date(item.updated)} · {item.id.slice(0, 6)}</option>)}
      </select></label>}
      <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
        await create(); setJob(undefined); setClearJob(false); setCareer(""); setApplication(""); setSources([]); setText(""); pending.current = null;
      })}>New conversation</button>
      </div>
    </details>
    {welcome && <div className="conversation-empty">
      <Mascot state={busy ? "working" : "idle"} />
      <h2>{home ? brief?.greeting ?? "Welcome to FRIDAY" : "Welcome to FRIDAY"}</h2>
    </div>}
    <ol className="space-y-3" aria-label="Conversation history" hidden={home}>
      {turns.map((item) => <li key={item.id} className="conversation-turn space-y-3">
        <p className="break-words font-medium">{item.text}</p>
        {item.note && <p>{item.note}</p>}
        {item.intent === "onboarding" && <a href="#onboarding" className="underline">Continue guided onboarding</a>}
        {item.retryable && <button type="button" className={button} disabled={busy}
          onClick={() => control(item, "retry")}>Retry starting workflow</button>}
        {(item.workflow_id || item.target_turn) && (item.id === active
          ? currentRun ? <RunCard run={currentRun} turn={item} busy={busy} control={(action, revision) => control(item, action, revision)}
            choose={(choice) => { setJob(choice); setClearJob(false); composer.current?.focus(); }} />
            : <p role="status">{pollError || "Loading workflow status…"}</p>
          : <button className={button} type="button" onClick={() => {
            setRun(undefined); setPollError(""); setActive(item.id);
          }}>View workflow result</button>)}
        {item.intent === "application" && !item.workflow_id && <a href="#application-preparation" className="underline"
          onClick={() => { if (job) requested("friday:prepare-application", job); }}>Open Applications</a>}
      </li>)}
    </ol>
    <form ref={composerForm} onSubmit={(event) => void send(event)} className="conversation-composer" aria-busy={busy}>
      {!clearJob && (job || (!home && turns.at(-1)?.selected_job)) && <p>Selected job · {job?.title ?? "Previous job selection"} <button type="button" className="underline"
        onClick={() => { setJob(undefined); setClearJob(true); }}>Clear</button></p>}
      <label className="sr-only" htmlFor="conversation-input">Ask FRIDAY</label>
      <textarea id="conversation-input" ref={composer} className={input + " w-full"} rows={3} required minLength={2}
        placeholder="Ask FRIDAY anything about your career" maxLength={400} value={text} onChange={(event) => setText(event.target.value)} />
      <div className="conversation-composer-tools">
      <input type="file" hidden ref={picker} accept={documentAccept} onChange={(event) => {
        setFile(event.target.files?.[0] ?? null); setAttachmentNote("");
      }} />
      <button className="conversation-tool" type="button" disabled={busy} onClick={() => picker.current?.click()}>Attach evidence</button>
      <details className="conversation-advanced">
        <summary>Advanced</summary>
        {!options ? <button className={button} type="button" disabled={busy} onClick={() => void act(async () =>
          setOptions(await request<Options>("/options")))}>Load workspace choices</button> : <div className="space-y-2">
          <label>Career profile<select className={input} value={career} onChange={(event) => setCareer(event.target.value)}>
            <option value="">Use conversation context</option>
            {options.careers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label>
          <label>Existing application<select className={input} value={application} onChange={(event) => setApplication(event.target.value)}>
            <option value="">Use conversation context</option>
            {options.applications.map((item) => <option key={item.id} value={item.id}>{item.title} · {item.company}</option>)}
          </select></label>
          {!!options.sources.length && <fieldset><legend>Refresh sources on the next discovery command (optional)</legend>
            {options.sources.map((item) => <label className="profile-check" key={item.id}>
              <input type="checkbox" checked={sources.includes(item.id)} disabled={!sources.includes(item.id) && sources.length >= 4}
                onChange={(event) => setSources(event.target.checked ? [...sources, item.id] : sources.filter((id) => id !== item.id))} />
              {item.name}
            </label>)}</fieldset>}
        </div>}
      </details>
      <button className="profile-save rounded-lg border px-4 py-2" type="submit" disabled={busy}>{busy ? "Working…" : "Send message"}</button>
      </div>
      {file && <div className="conversation-attachment">
        <p>{file.name} will be saved to your local evidence library for review.</p>
        <label>Category<select className={input} value={category} onChange={(event) => setCategory(event.target.value)}>
          {Object.entries(documentCategories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <button className={button} type="button" disabled={busy} onClick={saveAttachment}>Save attachment</button>
        <button className="conversation-tool" type="button" disabled={busy} onClick={() => {
          setFile(null); if (picker.current) picker.current.value = "";
        }}>Remove</button>
      </div>}
      {attachmentNote && <p role="status">{attachmentNote} <a className="underline" href="#documents">Open Documents</a></p>}
    </form>
    {error && <p role="alert">{error}</p>}
    {welcome && <>
      <div className="conversation-suggestions" aria-label="Suggested messages">
        {examples.map((example) => <button type="button" key={example}
          onClick={() => { setText(example); composer.current?.focus(); }}>{example}</button>)}
      </div>
      {home && <section className="conversation-brief" aria-labelledby="today-brief">
        <h3 id="today-brief">Today’s briefing</h3>
        {brief ? <p>{brief.discovered} new listings · {brief.applications_created} application records · {brief.recorded_submissions} recorded submissions</p>
          : !briefUnavailable && <p>Loading today’s activity…</p>}
        {briefUnavailable && <p role="status">{brief ? "Showing the last briefing. " : "Today’s briefing could not be loaded. "}
          FRIDAY will retry automatically.</p>}
        <div className="conversation-brief-actions">
          {!!brief?.interventions && <a href="#application-intervention">{brief.interventions} need attention</a>}
          {!!approvals && <a href="#approval-center">{approvals} pending reviews</a>}
          {!!brief?.outreach_drafts && <a href="#recruiter-outreach">{brief.outreach_drafts} outreach drafts</a>}
          {!!brief?.upcoming_actions && <a href="#interviews-and-deadlines">{brief.upcoming_actions} upcoming reminders</a>}
          <a href="#briefings">Open briefings</a>
        </div>
      </section>}
    </>}
  </div>;
}
