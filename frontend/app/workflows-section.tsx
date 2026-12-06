"use client";

import { useEffect, useState } from "react";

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
};

type Workflow = {
  id: string;
  objective: "sum" | "maximum";
  status: keyof typeof statusLabels;
  stage: (typeof stages)[number];
  completed_stages: (typeof stages)[number][];
  plan: { operation: Workflow["objective"]; item_count: number } | null;
  attempts: number;
  result: number | null;
  errors: { code: string; at: string }[];
};

const objectiveLabels = { sum: "Sum", maximum: "Maximum" };
const sample = [3, 7, -2];
const button = "retry-button rounded-lg border px-4 py-2";

async function workflowRequest(
  backendUrl: string, token: string, route = "", method = "GET", body?: object, signal?: AbortSignal,
) {
  const response = await fetch(`${backendUrl}/api/workflows${route}`, {
    method,
    headers: { Authorization: `Bearer ${token.trim()}`, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "Workflow request failed.");
  }
  return response.json();
}

export default function WorkflowsSection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [runs, setRuns] = useState<Workflow[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [objective, setObjective] = useState<Workflow["objective"]>("sum");
  const [pauseAfterPlan, setPauseAfterPlan] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const selected = runs?.find((run) => run.id === selectedId) ?? runs?.[0];
  const running = runs?.some((run) => run.status === "running") ?? false;

  useEffect(() => {
    if (!running || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result: Workflow[] = await workflowRequest(backendUrl, token, "", "GET", undefined, controller.signal);
        if (!controller.signal.aborted) setRuns(result);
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
  }, [backendUrl, token, running, busy]);

  async function refresh() {
    setRuns(await workflowRequest(backendUrl, token));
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
    const updated: Workflow = await workflowRequest(backendUrl, token, route, "POST", body);
    setRuns((current) => [updated, ...(current ?? []).filter((item) => item.id !== updated.id)]);
    setSelectedId(updated.id);
    await refresh();
  }

  function lock() {
    setRuns(null);
    setToken("");
    setSelectedId(null);
    setMessage("");
  }

  return (
    <section id="workflows" aria-labelledby="workflows-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      <h2 id="workflows-title" className="text-2xl font-medium">Workflows</h2>
      <p className="supporting-text mt-2">Try the supervisor with sample numbers. The workflow runs locally.</p>
      {runs === null ? (
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); void run(refresh); }}>
          <label className="profile-field block max-w-lg">
            Local profile token
            <input autoComplete="off" className="profile-input mt-2 w-full rounded-lg border p-3" disabled={busy} onChange={(event) => setToken(event.target.value)} required type="password" value={token} />
          </label>
          <button className={button} disabled={busy} type="submit">Open workflows</button>
        </form>
      ) : (
        <div className="mt-4 space-y-5">
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            void run(() => change("", { objective, values: sample, pause_after_plan: pauseAfterPlan }));
          }}>
            <label className="profile-field">
              Objective
              <select className="profile-input ml-2 rounded-lg border p-2" value={objective} onChange={(event) => setObjective(event.target.value === "maximum" ? "maximum" : "sum")} disabled={busy}>
                <option value="sum">Sum</option>
                <option value="maximum">Maximum</option>
              </select>
            </label>
            <p className="supporting-text">Sample values are {sample.join(", ")}.</p>
            <label className="profile-check">
              <input checked={pauseAfterPlan} className="profile-checkbox" disabled={busy} onChange={(event) => setPauseAfterPlan(event.target.checked)} type="checkbox" />
              Pause after planning
            </label>
            <button className="profile-save rounded-lg border px-4 py-2" disabled={busy || running} type="submit">Start workflow</button>
          </form>
          {selected && (
            <div className="space-y-3 border-t pt-4">
              <label className="profile-field">
                Recent workflows
                <select className="profile-input ml-2 max-w-full rounded-lg border p-2" value={selected.id} onChange={(event) => setSelectedId(event.target.value)}>
                  {runs.map((item) => <option key={item.id} value={item.id}>{objectiveLabels[item.objective]} · {statusLabels[item.status]} · {item.id.slice(0, 8)}</option>)}
                </select>
              </label>
              <p role="status">Status <strong>{statusLabels[selected.status]}</strong></p>
              <ol className="supporting-text list-decimal pl-5">
                {stages.map((stage) => <li key={stage}>{stageLabels[stage]}{selected.completed_stages.includes(stage) ? " ✓" : selected.stage === stage ? " · Current stage" : ""}</li>)}
              </ol>
              {selected.plan && <p className="supporting-text">Plan {objectiveLabels[selected.plan.operation]} over {selected.plan.item_count} values</p>}
              <p className="supporting-text">Execution attempts {selected.attempts}</p>
              {selected.status === "completed" && <p>Result <strong>{selected.result}</strong></p>}
              {selected.errors.map((error, index) => <p className="supporting-text" key={`${error.at}-${index}`}>{errorLabels[error.code] ?? "Execution issue."}</p>)}
              <div className="flex flex-wrap gap-2">
                {selected.status === "running" && <button className={button} disabled={busy} onClick={() => void run(() => change(`/${selected.id}/pause`))} type="button">Pause workflow</button>}
                {selected.status === "interrupted" && <button className={button} disabled={busy || running} onClick={() => void run(() => change(`/${selected.id}/resume`))} type="button">Resume workflow</button>}
                {(selected.status === "running" || selected.status === "interrupted") && <button className={button} disabled={busy} onClick={() => void run(() => change(`/${selected.id}/cancel`))} type="button">Cancel workflow</button>}
              </div>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button className={button} disabled={busy} onClick={() => void run(refresh)} type="button">Refresh workflows</button>
            <button className={button} disabled={busy} onClick={lock} type="button">Lock workflows</button>
          </div>
        </div>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
