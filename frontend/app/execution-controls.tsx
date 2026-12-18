"use client";

import type { FormEvent } from "react";
import { useState } from "react";

export type Policy = {
  mode: "manual" | "assisted" | "autonomous";
  allow_workspace_reads: boolean;
  routine_autonomy: boolean;
  allow_model_generation: boolean;
  allow_cloud_samples: boolean;
  max_attempts: number;
  max_tools: number;
  approval_seconds: number;
};

export type Controls = { policy: Policy; emergency_stop: boolean };

export type GoalStep = { task: string; after: string[]; available: boolean };
type GoalResult =
  | { kind: "job_catalogue"; open: number; expired: number; unknown: number }
  | { kind: "professional_evidence"; categories: { confirmed: number; entries: number }[] }
  | { kind: "document_inventory"; by_status: Record<string, number> }
  | { kind: "recruitment_summary"; pending: number; matched: number };
export type GoalProgress = { task: string; status: string; reason?: string | null; result?: { result: GoalResult | null } };

const goalNames: Record<string, string> = {
  catalogue: "Check saved job catalogue", ranking: "Rank relevant listings", evidence: "Review confirmed evidence",
  documents: "Check resume inventory", recruitment: "Summarize recruitment activity", semantic: "Review job evidence with local AI",
};
const goalReasons: Record<string, string> = {
  unavailable: "Required capability or evidence was unavailable when planning.",
  read_failed: "The local read could not be completed.",
  using_saved_catalogue: "Ranking continued with saved listings after the catalogue check failed.",
  no_evidence: "A prerequisite review did not complete.",
  review_inputs_changed: "The approved evidence changed. Start a new review to use it.",
  model_unavailable: "Local inference was unavailable before dispatch. The ranking is still available.",
  model_result_invalid: "Local inference returned suggestions that failed validation.",
};

function goalResult(result: GoalResult) {
  switch (result.kind) {
    case "job_catalogue": return `${result.open} open, ${result.expired} expired, ${result.unknown} unknown`;
    case "professional_evidence": return `${result.categories.reduce((count, item) => count + item.confirmed, 0)} confirmed entries reviewed`;
    case "document_inventory": return `${Object.values(result.by_status).reduce((sum, count) => sum + count, 0)} resumes in the document library`;
    case "recruitment_summary": return `${result.matched} matched and ${result.pending} pending review`;
  }
}

export function GoalPlan({ steps, progress, status }: { steps?: GoalStep[]; progress?: GoalProgress[]; status: string }) {
  if (!steps?.length) return null;
  return <section aria-label="Goal plan">
    <h4 className="font-medium">Goal plan</h4>
    <ul className="list-disc pl-5">
      {steps.map((step) => {
        const outcome = progress?.find((item) => item.task === step.task);
        const phase = outcome?.status === "running" && status !== "running" ? "unfinished" : outcome?.status;
        return <li key={step.task}>{goalNames[step.task]} · {phase ?? (step.available ? "pending" : "unavailable")}
          {step.after.length > 0 && <span className="supporting-text"> · After {step.after.map((task) => goalNames[task]).join(" and ")}</span>}
          {outcome?.reason && <p className="supporting-text">{goalReasons[outcome.reason]}</p>}
          {outcome?.result?.result && <p className="supporting-text">{goalResult(outcome.result.result)}</p>}
        </li>;
      })}
    </ul>
  </section>;
}

export type Approval = {
  workflow_id: string;
  status: "pending" | "approved" | "rejected" | "expired" | "dispatching" | "used" | "uncertain" | "cancelled";
  revision: number;
  expires_at: string;
  preview: {
    kind: "local_compute" | "workspace_read" | "model_generation" | "local_preparation";
    objective: string;
    agents: string[];
    tools: string[];
    values: number[];
    provider: "ollama" | "openrouter" | "gemini" | null;
    model: string | null;
    job_id?: string;
    input_digest?: string;
    resume?: { draft_id: string; version: number };
    preparation?: { job_id: string; career_id: string | null; template_version: number | null; issue: string | null }[];
    application?: { application_id: string; version: number };
    application_batch?: { scope: { application_id: string; version: number }; digest: string | null }[];
    career_focus?: string;
    career_id?: string;
    career_thread_id?: string;
    discovery?: { source_ids: string[]; search: { query: string; location: string; company: string } };
  };
};

export type Audit = {
  event: string;
  workflow_id: string | null;
  at: string;
  agents?: string[];
  status: string | null;
  stage: string | null;
  tool: string | null;
  tool_status: string | null;
  agent: string | null;
  provider: string | null;
  provider_ok: boolean | null;
  tokens_in: number | null;
  tokens_out: number | null;
  reported_cost_usd: number | null;
  issue: string | null;
  approval: string | null;
};

const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const readable = (text: string) => text.replaceAll("_", " ");

type Scope = { requirements: string[]; confirmed_skills: string[]; wording?: string[][]; slots?: string[] };
type ReviewScope = (job: string | undefined, digest: string, resume?: Approval["preview"]["resume"]) => Promise<Scope>;

function ApprovalPreview({ approval, busy, decide, reviewScope }: {
  approval: Approval;
  busy: boolean;
  decide: (id: string, body: object) => void;
  reviewScope: ReviewScope;
}) {
  const preview = approval.preview;
  const [scope, setScope] = useState<Scope | null>(null);
  const [scopeMessage, setScopeMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const { job_id: jobId, input_digest: digest, resume } = preview;
  function modify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const provider = form.get("provider");
    const values = form.get("values");
    decide(approval.workflow_id, {
      revision: approval.revision, decision: "modify",
      ...(provider ? { provider } : {}),
      ...(typeof values === "string" ? { values: values.split(",").map((item) => item.trim() ? Number(item) : null) } : {}),
    });
  }

  return (
    <article className="space-y-2 rounded-lg border p-3">
      <h4 className="font-medium capitalize">{readable(preview.kind)} · {approval.status}</h4>
      <p className="supporting-text">Workflow {approval.workflow_id.slice(0, 8)} · Revision {approval.revision} · Expires {new Date(approval.expires_at).toLocaleString()}</p>
      {preview.agents.length > 0 && <p>{preview.agents.map(readable).join(", ")} will use {preview.tools.map(readable).join(", ")}.</p>}
      {preview.preparation && <p>Allow local document preparation for {preview.preparation.length} selected jobs.
        Generated documents await separate review. <a className="underline" href="#workflows">See the preparation report for scope.</a></p>}
      {preview.application && <p>Allow a local readiness check and attachment of current approved documents for application{" "}
        {preview.application.application_id.slice(0, 8)} v{preview.application.version}.</p>}
      {!!preview.application_batch?.length && <div>
        <p>Allow local readiness checks and attachment of current approved documents for these versions.</p>
        <ul className="list-disc pl-5">{preview.application_batch.map(({ scope, digest }) =>
          <li key={scope.application_id}>Application {scope.application_id.slice(0, 8)} v{scope.version}{digest ? "" : " · Unavailable at planning"}</li>)}</ul>
      </div>}
      {preview.career_focus && <p>Allow a local {readable(preview.career_focus)} review for career profile {preview.career_id?.slice(0, 8)}
        {preview.career_thread_id && ` with memory thread ${preview.career_thread_id.slice(0, 8)}`}.</p>}
      {preview.discovery && <p>Review the search filters and selected sources in <a className="underline" href="#ranked-matches">Job discovery</a>.</p>}
      {preview.values.length > 0 && <p>Compute the {preview.objective} of [{preview.values.join(", ")}].{preview.provider && " Return the numeric value."}</p>}
      {preview.provider && <p>Destination {preview.provider} · Model {preview.model} · One zero-cost request. {resume
        ? `Review confirmed wording for resume version ${resume.version} on loopback Ollama.` : preview.job_id
        ? `Review the explicit requirements and confirmed skill labels for job ${preview.job_id.slice(0, 8)} on loopback Ollama.`
        : preview.provider === "openrouter" ? "The sample numbers will be sent to OpenRouter."
          : preview.provider === "gemini" ? "The sample numbers will be sent to Gemini."
            : "The sample stays on the loopback Ollama connection."}</p>}
      {approval.status === "pending" && (
        <>
          {preview.values.length > 0 && (
            <form className="flex flex-wrap items-end gap-2" onSubmit={modify}>
              {preview.provider && <label>Revise destination<select name="provider" className={input} defaultValue={preview.provider}><option value="ollama">Ollama</option><option value="openrouter">OpenRouter</option><option value="gemini">Gemini</option></select></label>}
              <label>Revise sample values<input className={input} name="values" defaultValue={preview.values.join(", ")} required /></label>
              <button className={button} type="submit" disabled={busy}>Save revised preview</button>
            </form>
          )}
          {(jobId || resume) && digest && <>
            <button className={button} type="button" disabled={busy || loading} onClick={async () => {
              setScope(null);
              setScopeMessage("");
              setLoading(true);
              try { setScope(await reviewScope(jobId, digest, resume)); }
              catch (error) { setScopeMessage(error instanceof Error ? error.message : "The review preview could not be loaded."); }
              finally { setLoading(false); }
            }}>{resume ? "Review exact wording options" : "Review exact skill labels"}</button>
            {scope && <div className="supporting-text">
              {resume ? <>
                <p>Confirmed job terms · {scope.confirmed_skills.join(", ") || "None"}</p>
                <ul className="list-disc pl-5">{scope.slots?.map((slot, index) => <li key={slot}>{slot} · {scope.wording?.[index].join(" / ")}</li>)}</ul>
              </> : <>
              <p>Listing requirements · {scope.requirements.join(", ")}</p>
              <p>Confirmed skill labels · {scope.confirmed_skills.join(", ")}</p>
              </>}
            </div>}
            {scopeMessage && <p role="status">{scopeMessage}</p>}
          </>}
          <div className="flex flex-wrap gap-2">
            {!preview.discovery && <button className="profile-save rounded-lg border px-4 py-2" type="button" disabled={busy || Boolean((jobId || resume) && !scope)} onClick={() => decide(approval.workflow_id, { revision: approval.revision, decision: "approve" })}>Approve preview</button>}
            <button className={button} type="button" disabled={busy} onClick={() => decide(approval.workflow_id, { revision: approval.revision, decision: "reject" })}>Reject preview</button>
          </div>
        </>
      )}
    </article>
  );
}

export default function ExecutionControls({ view, control, approvals, events, busy, save, setStop, decide, reviewScope }: {
  view: string;
  control: Controls;
  approvals: Approval[];
  events: Audit[];
  busy: boolean;
  save: (policy: Policy) => void;
  setStop: (engaged: boolean) => void;
  decide: (id: string, body: object) => void;
  reviewScope: ReviewScope;
}) {
  const policy = control.policy;
  function savePolicy(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    save({
      mode: fields.get("mode") as Policy["mode"],
      routine_autonomy: fields.has("routine"),
      allow_workspace_reads: fields.has("workspace"),
      allow_model_generation: fields.has("models"),
      allow_cloud_samples: fields.has("cloud"),
      max_attempts: Number(fields.get("attempts")),
      max_tools: Number(fields.get("tools")),
      approval_seconds: Number(fields.get("expiry")),
    });
  }

  return (
    <div className="space-y-5 border-t pt-4" hidden={!["security", "agent-history", "agent-workflows", "live-activity"].includes(view)}>
      <div hidden={view !== "security" && view !== "live-activity"}>
      <div className="flex flex-wrap items-center gap-3">
        <p role="status">Emergency stop {control.emergency_stop ? "engaged" : "ready"}</p>
        <button className={button} type="button" disabled={busy && control.emergency_stop} onClick={() => setStop(!control.emergency_stop)}>
          {control.emergency_stop ? "Release emergency stop" : "Engage emergency stop"}
        </button>
      </div>
      </div>
      <details id="workflow-permissions" hidden={view !== "security"} open={view === "security" || undefined}>
        <summary className="font-medium">Autonomy and permissions</summary>
        <form key={JSON.stringify(policy)} className="mt-3 space-y-2" onSubmit={savePolicy}>
          <fieldset className="space-y-2" disabled={busy}>
            <legend className="sr-only">Execution policy</legend>
            <label className="block max-w-xs">Execution mode<select name="mode" className={input} defaultValue={policy.mode}><option value="manual">Manual</option><option value="assisted">Assisted</option><option value="autonomous">Autonomous</option></select></label>
            <p className="supporting-text">Manual reviews every run. Routine autonomy uses your existing permissions for public discovery, local analysis and document drafts. Final approvals and cloud model reviews remain separate.</p>
            <label className="profile-check"><input className="profile-checkbox" type="checkbox" name="routine" defaultChecked={policy.routine_autonomy} />Run routine discovery, analysis and drafts without per-run approval</label>
            <label className="profile-check"><input className="profile-checkbox" type="checkbox" name="workspace" defaultChecked={policy.allow_workspace_reads} />Allow local workspace summaries</label>
            <label className="profile-check"><input className="profile-checkbox" type="checkbox" name="models" defaultChecked={policy.allow_model_generation} />Allow approved model samples</label>
            <label className="profile-check"><input className="profile-checkbox" type="checkbox" name="cloud" defaultChecked={policy.allow_cloud_samples} />Allow approved public samples on Gemini or OpenRouter</label>
            <div className="grid gap-2 md:grid-cols-3">
              <label>Maximum attempts<input className={input} type="number" name="attempts" defaultValue={policy.max_attempts} min={1} max={3} required /></label>
              <label>Maximum tool calls<input className={input} type="number" name="tools" defaultValue={policy.max_tools} min={1} max={27} required /></label>
              <label>Approval lifetime (seconds)<input className={input} type="number" name="expiry" defaultValue={policy.approval_seconds} min={5} max={900} required /></label>
            </div>
            <button className={button} type="submit">Save execution policy</button>
          </fieldset>
        </form>
      </details>
      <div id="workflow-approvals" hidden={view !== "agent-workflows"} className="space-y-2">
        <h3 className="font-medium">Approvals</h3>
        {approvals.length === 0 && <p className="supporting-text">No approval requests yet.</p>}
        {approvals.slice(0, 12).map((approval) => <ApprovalPreview key={`${approval.workflow_id}:${approval.revision}`} approval={approval} busy={busy || control.emergency_stop} decide={decide} reviewScope={reviewScope} />)}
      </div>
      <details id="workflow-history" hidden={view !== "agent-history"} open={view === "agent-history" || undefined}>
        <summary className="font-medium">Execution history</summary>
        {events.length === 0 && <p className="supporting-text">No execution events yet.</p>}
        <ul className="supporting-text mt-2 space-y-2">
          {events.map((event, index) => (
            <li key={`${event.at}-${index}`}>
              {new Date(event.at).toLocaleTimeString()} · {readable(event.event)}
              {(event.workflow_id || event.agent || event.tool || event.provider || event.status || event.stage || event.issue || event.approval || event.tool_status) && " · "}
              {[event.workflow_id?.slice(0, 8), event.agent, event.tool, event.provider, event.status, event.stage, event.issue, event.approval, event.tool_status].filter(Boolean).map((part) => readable(part!)).join(" · ")}
              {event.provider_ok !== null && ` · ${event.provider_ok ? "ok" : "failed"}`}
              {(event.tokens_in !== null || event.tokens_out !== null) && ` · tokens in ${event.tokens_in ?? "?"}, out ${event.tokens_out ?? "?"}`}
              {event.reported_cost_usd !== null && ` · reported USD ${event.reported_cost_usd}`}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
