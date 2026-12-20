"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "./session";
import type { Approval, Controls } from "./execution-controls";
import { WorkspaceNotice } from "./workspace-shell";

const button = "retry-button rounded-lg border px-3 py-2";
const link = "underline";
const card = "space-y-2 rounded-lg border p-4";

async function read<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await apiFetch("/api/" + path, { cache: "no-store", signal });
  if (!response.ok) throw new Error("Review data is unavailable.");
  return response.json();
}

function useRead<T>(active: boolean, load: (signal: AbortSignal) => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    load(controller.signal).then((result) => {
      if (!controller.signal.aborted) { setData(result); setError(false); }
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, [active, refresh]);
  return { data, error, reload: () => setRefresh((value) => value + 1) };
}

type Connection = { configured: boolean; connected: boolean };
type Provider = { provider: string; label: string; connection: string; zero_cost_verified: boolean; free_tier_confirmed: boolean;
  cost_alert: boolean; blocked_until: number | null; quota: { remaining_requests: number | null; remaining_tokens: number | null } | null };
const integrations = [
  ["Gmail inbox", "communications/gmail", "recruitment-email"],
  ["Gmail sending", "communications/gmail/send", "recruiter-outreach"],
  ["Google Calendar", "communications/calendar", "interviews-and-deadlines"],
] as const;

export function SettingsDirectory({ active, integrationsOnly }: { active: boolean; integrationsOnly: boolean }) {
  const { data, error, reload } = useRead(active, async (signal) => {
    const all = await Promise.allSettled([
      read<{ onboarding_complete: boolean }>("onboarding/state", signal),
      read<{ can_complete: boolean }>("onboarding/review", signal),
      read<{ id: string; locked: boolean; is_default: boolean }[]>("templates", signal),
      read<{ careers: { id: string }[] }>("learning", signal),
      read<Provider[]>("ai/providers", signal),
      read<Controls>("workflows/control", signal),
      read<{ allowed: boolean; settings: { paused: boolean; timezone: string; tasks: Record<string, { enabled: boolean }> } }>("scheduler", signal),
      Promise.allSettled(integrations.map(([, path]) => read<Connection>(path, signal))),
    ] as const);
    return all;
  });
  useEffect(() => {
    window.addEventListener("friday-onboarding-confirmed", reload);
    return () => window.removeEventListener("friday-onboarding-confirmed", reload);
  }, [reload]);
  function value<T>(result: PromiseSettledResult<T> | undefined) { return result?.status === "fulfilled" ? result.value : null; }
  const onboarding = value(data?.[0]);
  const review = value(data?.[1]);
  const templates = value(data?.[2]);
  const learning = value(data?.[3]);
  const providers = value(data?.[4]);
  const control = value(data?.[5]);
  const scheduler = value(data?.[6]);
  const connections = value(data?.[7]);
  function connectionStatus(state: Connection | null) {
    return !state ? "Status unavailable" : state.connected ? "Connected" : state.configured ? "Authorization pending" : "Optional setup";
  }
  const checklist = [
    ["Profile review", !onboarding || !review ? "Status unavailable" : onboarding.onboarding_complete && review.can_complete ? "Confirmed" : "Review outstanding items", "onboarding"],
    ["Career profiles", !learning ? "Status unavailable" : learning.careers.length ? "Configured" : "Choose a career profile", "career-profile-settings"],
    ["Resume template", !templates ? "Status unavailable" : templates.some((item) => item.locked && item.is_default) ? "Locked default available" : "Review and set a locked default", "resume-templates"],
    ["Background permissions", !control ? "Status unavailable" : control.emergency_stop ? "Emergency stop engaged" : control.policy.mode === "autonomous" && control.policy.allow_workspace_reads ? "Local reads permitted" : "Review autonomy and local reads", "workflow-permissions"],
    ["Scheduled tasks", !scheduler ? "Status unavailable" : scheduler.settings.paused ? "Paused" : !scheduler.allowed ? "Blocked by supervisor policy" : Object.values(scheduler.settings.tasks).some((task) => task.enabled) ? "Enabled tasks can run" : "No tasks enabled", "scheduler"],
  ] as const;
  return <section id="settings-directory" className="info-panel space-y-4 rounded-2xl border p-6">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <button className={button} type="button" onClick={reload}>Refresh readiness</button>
    </div>
    <nav hidden={integrationsOnly} aria-label="General configuration">
      {[["onboarding", "Guided onboarding"], ["career-profile-settings", "Career profiles"], ["briefing-preferences", "Notifications"]].map(([id, name]) =>
        <a className={link} key={id} href={`#${id}`}>{name}</a>)}
    </nav>
    {error && <p role="status">Some readiness information could not be refreshed.</p>}
    {!data && !error && <p role="status">Checking configuration…</p>}
    <section id="integration-readiness" hidden={!integrationsOnly} className={card}>
      <h3 className="font-medium">Integration readiness</h3>
      <ul className="space-y-2">{integrations.map(([name, , anchor], index) => <li key={anchor}>
        <a href={`#${anchor}`} className={link}>{name}</a> · {connectionStatus(value(connections?.[index]))}
      </li>)}</ul>
      <p className="supporting-text">Connect Google only when you are ready to authorize each separate permission.</p>
      {providers && <ul className="space-y-1">{providers.map((provider) => <li key={provider.label}>
        {provider.label} · {provider.cost_alert ? "Blocked by a cost alert"
          : (provider.blocked_until && provider.blocked_until * 1000 > Date.now()) ||
            provider.quota?.remaining_requests === 0 || provider.quota?.remaining_tokens === 0 ? "Temporarily blocked by quota or cooldown"
          : provider.connection !== "connected" ? provider.connection.replaceAll("_", " ")
          : provider.zero_cost_verified ? "Connection and zero-cost eligibility verified"
          : provider.provider === "gemini" && provider.free_tier_confirmed ? "Connected · Free tier confirmed by you"
          : "Review zero-cost eligibility"}
        {" · "}<a className={link} href="#ai-settings">Review provider settings</a>
      </li>)}</ul>}
    </section>
    <section id="activation-checklist" hidden={integrationsOnly} className={card}>
      <h3 className="font-medium">Background activation checklist</h3>
      <ul className="space-y-2">{checklist.map(([name, status, anchor]) => <li key={anchor}>
        <a href={`#${anchor}`} className={link}>{name}</a> · {status}
      </li>)}</ul>
      {scheduler && <p>Schedule timezone · {scheduler.settings.timezone}</p>}
      <p className="supporting-text">Review the timezone, quiet hours and individual tasks in Scheduling. Resume the schedule there when ready. Sending, submission, calendar changes and cloud requests still require their own approvals.</p>
    </section>
  </section>;
}

type Draft = { id: string; version: number; job_title: string; status: string };
type Appointment = { id: string; version: number; status: string; event: { title: string } };
type Outreach = { pending: { id: string; application_id: string; status: string }[] };
type Batch = { pending_reviews: { id: string; count: number }[] };

export function ApprovalCenter({ active, resumeOnly }: { active: boolean; resumeOnly: boolean }) {
  const { data, error, reload } = useRead(active, (signal) => Promise.allSettled([
    read<Approval[]>("workflows/approvals", signal), read<{ drafts: Draft[]; more_drafts: boolean }>("tailoring", signal),
    read<Batch>("applications/batches", signal), read<Outreach>("communications/outreach", signal),
    read<{ items: Appointment[] }>("communications/interviews", signal),
  ] as const));
  const [category, setCategory] = useState("all");
  function handoff(event: string, detail: unknown) {
    window.dispatchEvent(new CustomEvent(event, { detail }));
  }
  function section(key: string, title: string, anchor: string, consequence: string, content?: React.ReactNode) {
    const selected = resumeOnly ? "resumes" : category;
    if (selected !== "all" && selected !== key) return null;
    return <section className="approval-summary" key={key}>
      <h3 className="font-medium">{title}</h3>
      <p className="supporting-text">{consequence}</p>
      {content}
      <a className={link} href={`#${anchor}`}>Open {title.toLowerCase()} review</a>
    </section>;
  }
  return <section id="approval-center" className="info-panel space-y-4 rounded-2xl border p-6">
    <div className="flex flex-wrap items-end gap-3">
      <label hidden={resumeOnly}>Category <select className="profile-input rounded border p-2" value={category} onChange={(event) => setCategory(event.target.value)}>
        {Object.entries({ all: "All approvals", workflow: "Supervisor workflows", resumes: "Resumes and letters",
          applications: "Applications", outreach: "Communications", calendar: "Calendar changes", learning: "Learned preferences" }).map(([id, name]) =>
          <option key={id} value={id}>{name}</option>)}
      </select></label>
      <button className={button} type="button" onClick={reload}>Refresh approvals</button>
    </div>
    {!data && !error && <WorkspaceNotice>Loading review queues…</WorkspaceNotice>}
    {(error || data?.some((result) => result.status === "rejected")) &&
      <WorkspaceNotice tone="warning">Some queues are unavailable. Open their review panels or refresh to retry.</WorkspaceNotice>}
    <div className="space-y-3">
    {section("workflow", "Supervisor workflows", "workflow-approvals", "Check the exact scope and destination before authorizing a workflow.",
      data?.[0].status === "fulfilled" && <ul>{data[0].value.filter((item) => item.status === "pending").map((item) => <li key={item.workflow_id}>
        <a className={link} href="#workflow-approvals" onClick={() => handoff("friday:open-workflow", item.workflow_id)}>
          {item.preview.objective.replaceAll("_", " ")} · review {item.revision}
        </a>
      </li>)}</ul>)}
    {section("resumes", "Resumes and letters", "resume-drafts", "Review content and each exact PDF. Select reviewed versions in the editor for batch approval.",
      data?.[1].status === "fulfilled" && <ul>{data[1].value.drafts.filter((item) => item.status !== "rejected").slice(0, 12).map((item) =>
        <li key={item.id}><a className={link} href="#resume-drafts" onClick={() => handoff("friday:open-prepared-draft", item.id)}>
          {item.job_title} · v{item.version}</a></li>)}</ul>)}
    {section("applications", "Applications", "application-batches", "Review the exact destination, answers and documents. Confirm data transfer and authorize each selected submission before starting a batch.",
      data?.[2].status === "fulfilled" && <ul>{data[2].value.pending_reviews.map((item) => <li key={item.id}>
        <a className={link} href="#application-batches" onClick={() => handoff("friday:open-approval-record", { kind: "batch", id: item.id })}>
          Batch {item.id.slice(0, 8)} · {item.count} awaiting authorization</a>
      </li>)}</ul>)}
    {section("outreach", "Communications", "recruiter-outreach", "Approve the exact recipient, subject and body. Gmail sending is a separate action.",
      data?.[3].status === "fulfilled" && <ul>{data[3].value.pending.map((item) => <li key={item.id}>
        <a className={link} href="#recruiter-outreach" onClick={() => handoff("friday:open-approval-record",
          { kind: "outreach", id: item.id, application: item.application_id })}>
          Message {item.id.slice(0, 8)} · {item.status}</a>
      </li>)}</ul>)}
    {section("calendar", "Calendar changes", "interviews-and-deadlines", "Check the event, time zone, calendar and conflicts before authorizing each change.",
      data?.[4].status === "fulfilled" && <ul>{data[4].value.items.filter((item) => item.status === "draft").slice(0, 12).map((item) => <li key={item.id}>
        <a className={link} href="#interviews-and-deadlines" onClick={() => handoff("friday:open-approval-record", { kind: "interview", id: item.id })}>
          {item.event.title} · v{item.version}</a>
      </li>)}</ul>)}
    {section("learning", "Learned preferences", "adaptive-learning", "Review supporting and conflicting evidence before applying a scoped preference change.")}
    </div>
  </section>;
}
