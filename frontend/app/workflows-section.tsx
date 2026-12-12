"use client";

import { apiFetch } from "./session";

import SchedulerPanel from "./scheduler-panel";
import MemoryPanel from "./memory-panel";
import LearningPanel from "./learning-panel";
import AnalyticsPanel from "./analytics-panel";
import CareerGuidancePanel from "./career-guidance-panel";
import CareerWorkflowsPanel from "./career-workflows-panel";
import AgentActivityView from "./agent-activity";
import { agentLabels, type Agent } from "./activity-model";

import { useEffect, useRef, useState } from "react";
import ExecutionControls, { GoalPlan } from "./execution-controls";
import type { Approval, Audit, Controls, GoalProgress, GoalStep } from "./execution-controls";

const stages = ["planning", "execution", "validation", "completion"] as const;
const stageLabels = {
  planning: "Planning",
  execution: "Execution",
  validation: "Validation",
  completion: "Completion",
};
const statusLabels = {
  running: "Running",
  interrupted: "Paused",
  awaiting_approval: "Awaiting approval",
  completed: "Completed",
  cancelled: "Cancelled",
  failed: "Failed",
  timed_out: "Timed out",
};
const errorLabels: Record<string, string> = {
  interrupted: "Execution was interrupted.",
  provider_unavailable: "The provider was unavailable.",
  rate_limited: "The provider limited request frequency.",
  provider_error: "The provider could not complete execution.",
  attempt_timeout: "An execution attempt timed out.",
  deadline: "The workflow reached its time limit.",
  attempt_limit: "The workflow reached its attempt limit.",
  invalid_result: "The result failed validation.",
  execution_error: "Execution failed.",
  routing_paused: "Waiting for an eligible model route.",
  permission_denied: "Execution permission or its configured limit prevented this action.",
  approval_expired: "The approval expired.",
  approval_rejected: "The preview was rejected.",
  emergency_stop: "Execution paused after emergency stop.",
  delivery_uncertain: "A model request may have been sent. This workflow will not resend it.",
};

const objectiveLabels = { career_review: "Career review", ...agentLabels, sum: "Sum", maximum: "Maximum", job_semantics: "Job skill review", discover_opportunities: "Opportunity discovery", resume_rewrite: "Resume wording review", prepare_documents: "Document preparation", prepare_application: "Application preparation", adaptive_goal: "Multi-step goal" };
const deferredLabels = {
  job_search: "Finding live job listings",
  scheduled_discovery: "Refreshing boards on a schedule",
  job_fit: "Scoring fit for a specific listing",
  resume_generation: "Tailoring or generating a résumé",
  application_submission: "Preparing or submitting an application",
  external_communication: "Drafting or sending messages",
  career_recommendations: "Generating career recommendations",
};
const toolLabels = {
  preferences: "Career preferences",
  professional_evidence: "Professional evidence",
  document_inventory: "Document inventory",
  job_catalogue: "Local job listings",
  job_matching: "Local job matching",
  recruitment_summary: "Recruitment review counts",
  refresh_job_source: "Refresh job source",
  rank_opportunities: "Rank opportunities",
  evaluate_preparation_job: "Evaluate target job",
  prepare_job_documents: "Prepare and validate documents",
  prepare_application_record: "Prepare application record",
  coordinate_career_review: "Coordinate career review",
  review_job_evidence: "Review job evidence",
};
const toolStatuses = {
  succeeded: "Completed",
  denied: "Permission denied",
  invalid_input: "Invalid input",
  invalid_output: "Invalid output",
  failed: "Read failed",
  timed_out: "Timed out",
};
type ToolResult =
  | { kind: "preferences"; profile_exists: boolean; target_roles: number; preferred_countries: number; preferred_locations: number; work_modes: string[] }
  | { kind: "professional_evidence"; categories: { category: string; entries: number; confirmed: number; confirmed_with_evidence: number }[] }
  | { kind: "document_inventory"; category: string; by_status: Record<string, number> }
  | { kind: "job_catalogue"; open: number; expired: number; unknown: number; enabled_sources: number }
  | { kind: "job_matching"; eligible: number; uncertain: number; ineligible: number; best_score: number | null }
  | { kind: "recruitment_summary"; pending: number; matched: number; outreach_drafts?: number; follow_ups_due?: number; calendar_records?: number; unread_notifications?: number };
type Report = {
  memory?: Record<string, number>;
  learned?: string;
  outcomes?: { submitted: number; responded: number; interviewed: number; offered: number; pending: number };
  guidance?: { sample: number; with_skills: number; priority_gaps: number; adjacent_roles: number };
  agent: Agent;
  deferred: keyof typeof deferredLabels | null;
  tools: { tool: keyof typeof toolLabels; status: keyof typeof toolStatuses; result: ToolResult | null }[];
};

type Workflow = {
  id: string;
  objective: keyof typeof objectiveLabels;
  status: keyof typeof statusLabels;
  stage: (typeof stages)[number];
  completed_stages: (typeof stages)[number][];
  plan: { operation: Workflow["objective"]; item_count: number; delegates: Agent[]; goal_steps?: GoalStep[] } | null;
  goal_progress?: GoalProgress[];
  attempts: number;
  result: number | null;
  job_id?: string;
  resume?: { draft_id: string; version: number };
  rewrite_result?: { choices: { slot: number; option: number }[] };
  semantic_result?: { pairs: { requirement: number; skill: number }[] };
  retry_after: string | null;
  errors: { code: string; at: string }[];
  specialist_reports: Report[];
  specialist_summary: { agents: number; successful_tools: number; unsuccessful_tools: number } | null;
  updated_at: string;
  application?: { application_id: string; version: number };
  application_batch?: { application_id: string; version: number }[];
  career_assessment_id?: string;
};

type TargetJob = { id: string; title: string | null; company: string | null };
type PreparationOptions = { careers: { id: string; name: string }[]; shortlisted: TargetJob[] };
type PreparedDocument = { version: number; status: string; render_id: string | null; issues?: string[] };
type PreparationRow = {
  job_id: string; title: string | null; company: string | null; phase: string; draft_id: string | null;
  issues: string[]; missing: number; missing_information: string[];
  resume: PreparedDocument | null; letter: PreparedDocument | null;
  career: string | null; career_version: number | null; template: string | null; template_version: number | null;
};
const preparationIssues: Record<string, string> = {
  job_unavailable: "Target job unavailable", career_required: "Choose a career profile",
  template_required: "Select a locked template", scope_changed: "The approved job, career profile, or template changed",
  evaluation_failed: "Job evaluation failed",
  resume_failed: "Resume preparation failed", resume_validation: "Review the resume PDF validation",
  letter_failed: "Cover letter preparation failed", letter_validation: "Review the cover letter validation",
  target_information: "Job title or company required", confirmed_evidence: "Confirmed evidence required",
  unsupported_wording: "Unsupported wording", listing_changed: "Target listing changed", stale_evidence: "Evidence changed",
};

const sample = [3, 7, -2];
const button = "retry-button rounded-lg border px-4 py-2";

function ToolDetails({ result }: { result: ToolResult }) {
  switch (result.kind) {
    case "recruitment_summary":
      return <p className="supporting-text">Matched {result.matched} · Needs review {result.pending}
        {result.outreach_drafts !== undefined && ` · Outreach drafts ${result.outreach_drafts} · Follow-ups due ${result.follow_ups_due}`}
        {result.calendar_records !== undefined && ` · Calendar records ${result.calendar_records}`}
        {result.unread_notifications !== undefined && <> · <a className="underline" href="#briefings">{result.unread_notifications} unread notifications</a></>}</p>;
    case "job_matching":
      return <p className="supporting-text">Recent listings · Eligible {result.eligible} · Uncertain {result.uncertain} · Ineligible {result.ineligible}
        {result.best_score !== null && ` · Highest local fit ${result.best_score}/100`}. Private authorization checks are available in <a className="underline" href="#ranked-matches">Job matching</a>.</p>;
    case "job_catalogue":
      return <p className="supporting-text">Open {result.open} · Expired {result.expired} · Unknown {result.unknown} · Enabled boards {result.enabled_sources} · <a className="underline" href="#job-discovery">Browse jobs</a></p>;
    case "preferences":
      if (!result.profile_exists) return <p className="supporting-text">No profile has been saved.</p>;
      return (
        <p className="supporting-text">
                  Target roles {result.target_roles} · Weighted countries {result.preferred_countries} · Preferred locations {result.preferred_locations}
          {result.work_modes.length > 0 && ` · ${result.work_modes.map((mode) => mode.replaceAll("_", "-")).join(", ")}`}
        </p>
      );
    case "professional_evidence":
      return (
        <ul className="supporting-text list-disc pl-5">
          {result.categories.map((item) => <li key={item.category}>{item.category} · {item.entries} entries, {item.confirmed} confirmed, {item.confirmed_with_evidence} confirmed with evidence</li>)}
        </ul>
      );
    case "document_inventory":
      return Object.keys(result.by_status).length > 0 ? (
        <ul className="supporting-text list-disc pl-5">
          {Object.entries(result.by_status).map(([status, count]) => <li key={status}>{count} {result.category} · {status.replaceAll("_", " ")}</li>)}
        </ul>
      ) : <p className="supporting-text">No documents in this category.</p>;
  }
}

async function workflowRequest(
  route = "", method = "GET", body?: object, signal?: AbortSignal,
) {
  const response = await apiFetch(`/api/workflows${route}`, {
    method,
    headers: { ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "Workflow request failed.");
  }
  return response.status === 204 ? null : response.json();
}

async function workflowSnapshot(signal?: AbortSignal, includeHistory = true) {
  const [runs, control, approvals, history] = await Promise.all(
    [
      ...["", "/control", "/approvals"].map((path) => workflowRequest(path, "GET", undefined, signal)),
      includeHistory ? workflowRequest("/history", "GET", undefined, signal) : Promise.resolve(null),
    ],
  );
  return { runs: runs as Workflow[], control: control as Controls, approvals: approvals as Approval[], history: history as Audit[] | null };
}

export default function WorkflowsSection({ view, active }: { view: string; active: boolean }) {
  const workflow = view === "agent-workflows";
  const live = view === "live-activity";
  const [memoryScope, setMemoryScope] = useState<{ career_id: string | null; thread_id: string | null }>({ career_id: null, thread_id: null });
  const [runs, setRuns] = useState<Workflow[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [objective, setObjective] = useState<Workflow["objective"]>("career_review");
  const [pauseAfterPlan, setPauseAfterPlan] = useState(true);
  const [useLearnedPause, setUseLearnedPause] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [control, setControl] = useState<Controls | null>(null);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [history, setHistory] = useState<Audit[]>([]);
  const [activity, setActivity] = useState<{ id: string | null; events: Audit[] } | null>(null);
  const [activityStale, setActivityStale] = useState(false);
  const [modelProvider, setModelProvider] = useState("");
  const [command, setCommand] = useState("Prepare resumes for shortlisted jobs");
  const [options, setOptions] = useState<PreparationOptions | null>(null);
  const [pickedJobs, setPickedJobs] = useState<string[]>([]);
  const [incomingJobs, setIncomingJobs] = useState<TargetJob[]>([]);
  const [careerId, setCareerId] = useState("");
  const [report, setReport] = useState<{ id: string; jobs: PreparationRow[] } | null>(null);
  const requestId = useRef<{ body: string; id: string } | null>(null);
  const selected = runs?.find((run) => run.id === selectedId) ?? runs?.[0];
  const reportId = selected?.objective === "prepare_documents" ? selected.id : null;
  const reportUpdated = reportId ? selected?.updated_at : null;
  const running = runs?.some((run) => run.status === "running") ?? false;
  const sampleObjective = objective === "sum" || objective === "maximum";

  useEffect(() => {
    function selectJob(event: Event) {
      const jobs = (event as CustomEvent<TargetJob[]>).detail;
      if (!jobs?.length) return;
      setIncomingJobs(jobs);
      setPickedJobs(jobs.map((job) => job.id));
      setCommand("Prepare documents for selected jobs");
    }
    window.addEventListener("friday:queue-preparation", selectJob);
    function selectWorkflow(event: Event) { setSelectedId((event as CustomEvent<string>).detail); }
    window.addEventListener("friday:open-workflow", selectWorkflow);
    return () => {
      window.removeEventListener("friday:queue-preparation", selectJob);
      window.removeEventListener("friday:open-workflow", selectWorkflow);
    };
  }, []);

  useEffect(() => {
    if (!reportId || !reportUpdated) return;
    const controller = new AbortController();
    void workflowRequest(`/${reportId}/preparation`, "GET", undefined, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setReport({ id: reportId, jobs: data.jobs }); })
      .catch(() => { if (!controller.signal.aborted) setMessage("The preparation report could not be loaded."); });
    return () => controller.abort();
  }, [reportId, reportUpdated]);

  function applySnapshot(snapshot: Awaited<ReturnType<typeof workflowSnapshot>>) {
    setRuns(snapshot.runs);
    setControl(snapshot.control);
    setApprovals(snapshot.approvals);
    if (snapshot.history) setHistory(snapshot.history);
  }

  useEffect(() => {
    if (live || !running || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await workflowSnapshot(controller.signal);
        if (!controller.signal.aborted) applySnapshot(result);
      } catch {
        if (!controller.signal.aborted) setMessage("Live status is unavailable. Refresh to try again.");
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 750);
    }
    timer = setTimeout(poll, 750);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [running, busy, live]);

  useEffect(() => {
    if (!active || !live || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      let delay = 4000;
      try {
        if (!document.hidden) {
          const snapshot = await workflowSnapshot(controller.signal, false);
          const current = snapshot.runs.find((item) => item.id === selectedId) ?? snapshot.runs[0];
          const events: Audit[] = current ? await workflowRequest(
            "/history?" + new URLSearchParams({ workflow_id: current.id }), "GET", undefined, controller.signal,
          ) : [];
          if (controller.signal.aborted) return;
          applySnapshot(snapshot);
          setActivity({ id: current?.id ?? null, events: events.filter((event) => event.workflow_id === current?.id) });
          setActivityStale(false);
          if (snapshot.runs.some((item) => item.status === "running")) delay = 1000;
        }
      } catch {
        if (!controller.signal.aborted) setActivityStale(true);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, delay);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [active, live, busy, selectedId]);

  useEffect(() => {
    if (!active || view !== "agent-history") return;
    const controller = new AbortController();
    void workflowRequest("/history", "GET", undefined, controller.signal)
      .then((events) => { if (!controller.signal.aborted) setHistory(events); })
      .catch(() => { if (!controller.signal.aborted) setMessage("Execution history is unavailable. Refresh to try again."); });
    return () => controller.abort();
  }, [active, view]);

  async function refresh() {
    applySnapshot(await workflowSnapshot());
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try {
      await action();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Workflow request failed.");
    } finally {
      setBusy(false);
    }
  }

  async function change(route: string, body?: object) {
    const updated: Workflow = await workflowRequest(route, "POST", body);
    setRuns((current) => [updated, ...(current ?? []).filter((item) => item.id !== updated.id)]);
    setSelectedId(updated.id);
    await refresh();
  }

  async function loadOptions() {
    const response = await apiFetch("/api/tailoring", {
      cache: "no-store",
    });
    if (!response.ok) throw new Error("The preparation selection could not be loaded.");
    setOptions(await response.json());
  }

  async function submitPreparation() {
    const body = { command, job_ids: pickedJobs, career_id: careerId || null };
    const fingerprint = JSON.stringify(body);
    const id = requestId.current?.body === fingerprint ? requestId.current.id : crypto.randomUUID();
    requestId.current = { body: fingerprint, id };
    await change("/prepare", { ...body, request_id: id });
    requestId.current = null;
  }

  function lock() {
    setRuns(null);
    setSelectedId(null);
    setMessage("");
    setControl(null);
    setApprovals([]);
    setHistory([]);
    setActivity(null);
    setActivityStale(false);
    setModelProvider("");
    setOptions(null);
    setReport(null);
    setPickedJobs([]);
    setIncomingJobs([]);
    setCareerId("");
    setMemoryScope({ career_id: null, thread_id: null });
    requestId.current = null;
  }

  return (
    <section id="workflows" aria-labelledby="destination-heading" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      {live && <div id="workflow-executions" className="space-y-4">
        {selected && <label className="agent-run-picker">
          Workflow
          <select className="profile-input rounded-lg border p-2" value={selected.id} onChange={(event) => setSelectedId(event.target.value)}>
            {runs?.map((item) => <option key={item.id} value={item.id}>{objectiveLabels[item.objective]} · {statusLabels[item.status]} · {item.id.slice(0, 8)}</option>)}
          </select>
        </label>}
        <AgentActivityView run={selected} events={activity?.id === selected?.id ? activity?.events ?? [] : []}
          loaded={activity !== null && activity.id === (selected?.id ?? null)}
          pendingApproval={selected?.status === "awaiting_approval" && approvals.some((item) =>
            item.workflow_id === selected.id && item.status === "pending" && Date.parse(item.expires_at) > Date.now())}
          stale={activityStale}
          describeTool={(id) => toolLabels[id as keyof typeof toolLabels] ?? id.replaceAll("_", " ")}
          describeIssue={(id) => errorLabels[id] ?? "Execution issue."} />
      </div>}
      {runs === null ? !live && (
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); void run(refresh); }}>
          <button data-open-workspace className={button} disabled={busy} type="submit">Open workflows</button>
        </form>
      ) : (
        <div className="mt-4 space-y-5">
          <div hidden={view !== "automation-settings"}><SchedulerPanel /></div>
          <div hidden={view !== "knowledge-memory"}><MemoryPanel context={memoryScope} onScope={setMemoryScope} /></div>
          <div hidden={view !== "learning-roadmap"}><LearningPanel /></div>
          <div hidden={view !== "performance"}><AnalyticsPanel /></div>
          <div hidden={view !== "skill-gaps" && view !== "learning-roadmap"}><CareerGuidancePanel roadmap={view === "learning-roadmap"} /></div>
          <div hidden={view !== "career-overview"}>
          <CareerWorkflowsPanel runs={runs} memory={memoryScope} onStarted={async (id) => {
            setSelectedId(id);
            await refresh();
          }} />
          </div>
          <div hidden={!workflow} className="space-y-5">
          <form id="prepare-documents" className="space-y-3 border-b pb-4" onSubmit={(event) => { event.preventDefault(); void run(submitPreparation); }}>
            <label className="profile-field block max-w-xl">Preparation command
              <input className="profile-input mt-1 w-full rounded-lg border p-2" value={command} maxLength={200}
                required disabled={busy} onChange={(event) => setCommand(event.target.value)} />
            </label>
            <p className="supporting-text">Use the shortlist or select up to six jobs. Review the job and template scope before running.</p>
            <div className="flex flex-wrap gap-2">
              <button className={button} type="button" disabled={busy} onClick={() => void run(loadOptions)}>Load jobs and career profiles</button>
              <button className={button} type="submit" disabled={busy || running || control?.emergency_stop}>Plan document preparation</button>
            </div>
            {(options || incomingJobs.length > 0) && <label className="profile-field block max-w-xl">Selected jobs
              <select className="profile-input mt-1 w-full rounded-lg border p-2" multiple size={Math.min(6, Math.max(2, (options?.shortlisted.length ?? 0) + 1))}
                value={pickedJobs} disabled={busy} onChange={(event) => {
                  const selection = Array.from(event.target.selectedOptions, (option) => option.value);
                  setPickedJobs(selection);
                  setCommand(selection.length ? "Prepare documents for selected jobs" : "Prepare resumes for shortlisted jobs");
                }}>
                {incomingJobs.filter((job) => !options?.shortlisted.some((item) => item.id === job.id)).map((job) =>
                  <option key={job.id} value={job.id}>{job.title ?? "Selected job"} · {job.company ?? "Unknown employer"}</option>)}
                {options?.shortlisted.map((job) => <option key={job.id} value={job.id}>{job.title ?? "Untitled job"} · {job.company ?? "Unknown employer"}</option>)}
              </select>
            </label>}
            {options && <label className="profile-field block max-w-xl">Career profile for this batch
              <select className="profile-input mt-1 w-full rounded-lg border p-2" value={careerId} disabled={busy}
                onChange={(event) => setCareerId(event.target.value)}>
                <option value="">Match each job to a career profile</option>
                {options.careers.map((career) => <option key={career.id} value={career.id}>{career.name}</option>)}
              </select>
            </label>}
          </form>
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            const body = {
              objective, ...(sampleObjective ? { values: sample } : {}),
              ...(!useLearnedPause || sampleObjective ? { pause_after_plan: pauseAfterPlan } : {}),
              ...(!sampleObjective && (memoryScope.career_id || memoryScope.thread_id) ? {
                memory_career_id: memoryScope.career_id, memory_thread_id: memoryScope.thread_id,
              } : {}),
              ...(sampleObjective && control?.policy.allow_model_generation && modelProvider ? { model_provider: modelProvider } : {}),
            };
            const fingerprint = JSON.stringify(body);
            const id = requestId.current?.body === fingerprint ? requestId.current.id : crypto.randomUUID();
            requestId.current = { body: fingerprint, id };
            void run(async () => {
              await change("", { ...body, request_id: id });
              requestId.current = null;
            });
          }}>
            <label className="profile-field">
              Objective
              <select className="profile-input ml-2 max-w-full rounded-lg border p-2" value={objective} onChange={(event) => setObjective(event.target.value as Workflow["objective"])} disabled={busy}>
                <option value="career_review">Career review (all specialists)</option>
                {Object.entries(agentLabels).map(([agent, label]) => <option key={agent} value={agent}>{label}</option>)}
                <optgroup label="Local samples">
                  <option value="sum">Sum</option>
                  <option value="maximum">Maximum</option>
                </optgroup>
              </select>
            </label>
            {sampleObjective && <p className="supporting-text">Sample values are {sample.join(", ")}.</p>}
            {sampleObjective && control?.policy.allow_model_generation && (
              <label className="profile-field block max-w-xs">Execution destination
                <select className="profile-input ml-2 rounded-lg border p-2" disabled={busy} value={modelProvider} onChange={(event) => setModelProvider(event.target.value)}>
                  <option value="">Deterministic local sample</option>
                  <option value="ollama">Ollama with approval</option>
                  {control.policy.allow_cloud_samples && <option value="openrouter">OpenRouter with approval</option>}
                  {control.policy.allow_cloud_samples && <option value="gemini">Gemini with approval</option>}
                </select>
              </label>
            )}
            <label className="profile-check">
              <input checked={pauseAfterPlan} className="profile-checkbox" disabled={busy || (useLearnedPause && !sampleObjective)} onChange={(event) => setPauseAfterPlan(event.target.checked)} type="checkbox" />
              Pause after planning
            </label>
            {!sampleObjective && <label className="profile-check">
              <input checked={useLearnedPause} className="profile-checkbox" disabled={busy}
                onChange={(event) => setUseLearnedPause(event.target.checked)} type="checkbox" /> Use approved pause preference
            </label>}
            <button className="profile-save rounded-lg border px-4 py-2" disabled={busy || running || control?.emergency_stop} type="submit">Start workflow</button>
          </form>
          </div>
          <div hidden={!workflow && !live && view !== "career-overview"}>
          {selected && (
            <div className="space-y-3 border-t pt-4">
              <label className="profile-field" hidden={live}>
                Recent workflows
                <select className="profile-input ml-2 max-w-full rounded-lg border p-2" value={selected.id} onChange={(event) => setSelectedId(event.target.value)}>
                  {runs.map((item) => <option key={item.id} value={item.id}>{objectiveLabels[item.objective]} · {statusLabels[item.status]} · {item.id.slice(0, 8)}</option>)}
                </select>
              </label>
              <p role="status" hidden={live}>Status <strong>{statusLabels[selected.status]}</strong></p>
              <ol hidden={live} className="supporting-text list-decimal pl-5">
                {stages.map((stage) => <li key={stage}>{stageLabels[stage]}{selected.completed_stages.includes(stage) ? " ✓" : selected.stage === stage ? " · Current stage" : ""}</li>)}
              </ol>
              {selected.plan?.delegates.length ? (
                <div>
                  <h3 className="font-medium">Delegated specialists</h3>
                  <ul className="supporting-text list-disc pl-5">
                    {selected.plan.delegates.map((agent) => <li key={agent}>{agentLabels[agent]}</li>)}
                  </ul>
                </div>
              ) : selected.plan && <p className="supporting-text">{selected.resume ? `Wording review for resume version ${selected.resume.version}` : selected.job_id
                ? `Skill review for job ${selected.job_id.slice(0, 8)}`
                : `Plan ${objectiveLabels[selected.plan.operation]} over ${selected.plan.item_count} values`}</p>}
              <p className="supporting-text">Execution attempts {selected.attempts}</p>
              {!live && <GoalPlan steps={selected.plan?.goal_steps} progress={selected.goal_progress} status={selected.status} />}
              {selected.application && <p>Application {selected.application.application_id.slice(0, 8)} · v{selected.application.version} ·{" "}
                <a className="underline" href="#applications">Open application workspace</a></p>}
              {!!selected.application_batch?.length && <p>{selected.application_batch.length} application records ·{" "}
                <a className="underline" href="#application-preparation-progress" onClick={() =>
                  window.dispatchEvent(new CustomEvent("friday:open-application-preparation", { detail: selected.id }))}>
                  Open preparation progress</a></p>}
              {report && report.id === reportId && <div className="space-y-2">
                <h3 className="font-medium">Preparation report</h3>
                <button className={button} type="button" disabled={busy} onClick={() => void run(async () => {
                  const data = await workflowRequest(`/${selected.id}/preparation`);
                  setReport({ id: selected.id, jobs: data.jobs });
                })}>Refresh document status</button>
                <ul className="space-y-2">{report.jobs.map((job) => <li className="rounded-lg border p-3" key={job.job_id}>
                  <p>{job.title ?? "Target job"} · {job.company ?? job.job_id.slice(0, 8)} · {job.phase}</p>
                  {job.career && <p>Career profile {job.career} v{job.career_version}
                    {job.template && ` · Template ${job.template} v${job.template_version}`}</p>}
                  {job.resume && <p>Resume v{job.resume.version} · {job.resume.status.replaceAll("_", " ")}
                    {job.resume.render_id ? " · PDF ready" : " · PDF pending"}</p>}
                  {job.letter && <p>Cover letter v{job.letter.version} · {job.letter.status}
                    {job.letter.render_id ? " · PDF ready" : " · PDF pending"}</p>}
                  {job.missing_information.length > 0
                    ? <p>Missing qualifications · {job.missing_information.join(", ")}</p>
                    : job.missing > 0 && <p>{job.missing} qualifications need review.</p>}
                  {[...new Set([...job.issues, ...(job.letter?.issues ?? [])])].map((issue) =>
                    <p className="supporting-text" key={issue}>{preparationIssues[issue] ?? issue}</p>)}
                  {job.draft_id && <a className="underline" href="#resume-drafts" onClick={() =>
                    window.dispatchEvent(new CustomEvent("friday:open-prepared-draft", { detail: job.draft_id }))}>Open prepared documents</a>}
                </li>)}</ul>
              </div>}
              {selected.status === "completed" && selected.result !== null && <p>Result <strong>{selected.result}</strong></p>}
              {selected.status === "completed" && selected.semantic_result && <p>{selected.semantic_result.pairs.length} possible skill equivalents. View them in <a className="underline" href="#ranked-matches">Job matching</a> using review ID {selected.id}.</p>}
              {selected.status === "completed" && selected.rewrite_result && <p>Reviewed wording can be applied in <a className="underline" href="#resume-tailoring">Resume preparation</a> using workflow ID {selected.id}.</p>}
              {selected.specialist_summary && (
                <p role="status">Specialist reports {selected.specialist_summary.agents} · Tools completed {selected.specialist_summary.successful_tools} · Tools unsuccessful {selected.specialist_summary.unsuccessful_tools}</p>
              )}
              {selected.specialist_reports.length > 0 && (
                <div className="space-y-3">
                  <h3 className="font-medium">Tool results</h3>
                  {selected.specialist_reports.map((report) => (
                    <details className="border rounded-lg p-3" key={report.agent}>
                      <summary>{agentLabels[report.agent]}</summary>
                      {report.memory && <p className="supporting-text">
                        {Object.entries(report.memory).map(([kind, count]) => `${count} ${kind}`).join(" · ")} memory entries in scope
                      </p>}
                      {report.learned && <p className="supporting-text">Approved learned preference · {report.learned.replaceAll("_", " ")}</p>}
                      {report.outcomes && <p className="supporting-text">90-day submission cohort · {report.outcomes.submitted} submitted · {report.outcomes.responded} with a response · {report.outcomes.interviewed} with an interview invitation · {report.outcomes.offered} with an offer · {report.outcomes.pending} pending. <a className="underline" href="#analytics">View outcome analytics</a></p>}
                      {report.guidance && <p className="supporting-text">{report.guidance.sample} relevant listings · {report.guidance.with_skills} with skill requirements · {report.guidance.priority_gaps} priority gaps · {report.guidance.adjacent_roles} adjacent roles. <a className="underline" href="#career-guidance">Review career guidance</a></p>}
                      <ul className="mt-2 space-y-2">
                        {report.tools.map((tool) => (
                          <li key={tool.tool}>
                            <p>{toolLabels[tool.tool]} · {toolStatuses[tool.status]}</p>
                            {tool.result && <ToolDetails result={tool.result} />}
                          </li>
                        ))}
                      </ul>
                      {report.deferred && <p className="supporting-text mt-2">Deferred to a later milestone · {deferredLabels[report.deferred]}</p>}
                    </details>
                  ))}
                </div>
              )}
              {selected.errors.map((error, index) => <p className="supporting-text" key={`${error.at}-${index}`}>{errorLabels[error.code] ?? "Execution issue."}</p>)}
              {selected.retry_after && <p className="supporting-text">Retry after {new Date(selected.retry_after).toLocaleString()}</p>}
              <div className="flex flex-wrap gap-2">
                {selected.status === "running" && <button className={button} disabled={busy} onClick={() => void run(() => change(`/${selected.id}/pause`))} type="button">Pause workflow</button>}
                {selected.status === "interrupted" && <button className={button} disabled={busy || running || control?.emergency_stop} onClick={() => void run(() => change(`/${selected.id}/resume`))} type="button">Resume workflow</button>}
                {(selected.status === "running" || selected.status === "interrupted" || selected.status === "awaiting_approval") && <button className={button} disabled={busy} onClick={() => void run(() => change(`/${selected.id}/cancel`))} type="button">Cancel workflow</button>}
              </div>
            </div>
          )}
          </div>
          {control && <ExecutionControls view={view} control={control} approvals={approvals} events={history} busy={busy}
            reviewScope={async (jobId, digest, resume) => {
              const path = resume
                ? `/api/tailoring/drafts/${resume.draft_id}/rewrite-input?version=${resume.version}&digest=${digest}`
                : `/api/jobs/matching/${jobId}/semantic-input?digest=${digest}`;
              const response = await apiFetch(path, {
                cache: "no-store",
              });
              const data = await response.json().catch(() => ({}));
              if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The skill preview is unavailable.");
              return resume ? { requirements: [], confirmed_skills: data.keywords, slots: data.slots, wording: data.wording } : data;
            }}
            save={(policy) => void run(async () => {
              await workflowRequest("/control", "PUT", policy);
              await refresh();
              setMessage("Execution policy saved.");
            })}
            setStop={(engaged) => void run(async () => {
              await workflowRequest("/emergency", "POST", { engaged });
              await refresh();
            })}
            decide={(id, body) => void run(async () => {
              await workflowRequest(`/${id}/approval`, "POST", body);
              setSelectedId(id);
              await refresh();
            })}
          />}
          <div className="flex flex-wrap gap-2">
            <button className={button} disabled={busy} onClick={() => void run(refresh)} type="button">Refresh workflows</button>
            <button hidden={!workflow} className={button} disabled={busy} onClick={lock} type="button">Close workflows</button>
          </div>
        </div>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
