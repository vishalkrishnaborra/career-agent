"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "./session";

type Snapshot = {
  jobs: { seq: number; title: string; location: string; url: string; score: number }[];
  status: { name: string; status: string; count: number | null; checked: number | null; due: number }[];
  tasks: { id: string; title: string; state: string; capability: string; reason: string | null }[];
  worker_seen: number | null;
  sync: { status: string; checked: number } | null;
};
const button = "retry-button rounded-lg border px-4 py-2";
const labels: Record<string, string> = {
  queued: "Waiting for local worker", leased: "Import claimed", completed: "Imported locally",
  released: "Needs local review", expired: "Expired", cancelled: "Cancelled", ok: "Updated", upstream_limited: "Upstream quota or access limit",
  authorization_required: "Authorization required", not_configured: "Not configured",
  partial: "Partial feed. Previous listings retained",
  upstream_unavailable: "Source unavailable. Will retry",
  response_too_large: "Feed exceeds the cloud size limit",
  invalid_feed: "Source returned an invalid feed",
  unavailable: "Unavailable. Will retry",
};
const sources: Record<string, string> = {
  discovery: "Greenhouse", "discovery:lever": "Lever", "discovery:ashby": "Ashby",
  recruitment: "Recruitment monitoring",
};
const interventions: Record<string, string> = {
  running: "Running locally", needs_review: "Open the local workspace to review and approve",
  busy: "Waiting for local capacity", paused: "Check local supervisor or batch pause",
  configure_local_model: "Configure Ollama locally",
  needs_job_evidence: "Refresh the listing locally and confirm relevant skills",
  captcha: "CAPTCHA detected. Continue manually in the local Applications workspace",
  manual_intervention: "Review the application in the local workspace",
  failed: "Execution failed. Review the local record", uncertain: "Outcome uncertain. Reconcile locally before taking action",
  cancelled: "Cancelled locally", unavailable: "Check the local worker automation configuration",
};

export default function CloudWorkspace({ online }: { online: boolean }) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [query, setQuery] = useState("");
  const [term, setTerm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [capability, setCapability] = useState("import");
  const [refreshing, setRefreshing] = useState(true);

  async function read(search: string, signal?: AbortSignal) {
    const response = await apiFetch("/api/cloud?" + new URLSearchParams({ q: search }), { signal });
    if (!response.ok) throw new Error(response.status === 429 || response.status === 503
      ? "Cloud work is temporarily unavailable. Retry later or continue in local FRIDAY."
      : "The cloud workspace could not be loaded.");
    const result = await response.json();
    if (!signal?.aborted) {
      setSnapshot(result);
      setError("");
    }
  }

  useEffect(() => {
    if (!online) return;
    const controller = new AbortController();
    const refresh = async () => {
      setRefreshing(true);
      try { await read(term, controller.signal); }
      catch (reason) {
        if (!controller.signal.aborted) setError(reason instanceof Error && !(reason instanceof TypeError)
          ? reason.message : "Could not reach the cloud workspace.");
      } finally {
        if (!controller.signal.aborted) setRefreshing(false);
      }
    };
    refresh();
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, 60_000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [term, online]);

  async function act(action: () => Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Cloud work is unavailable."); }
    finally { setBusy(false); }
  }

  const reachable = online && !error && !!snapshot;
  const recentWorker = reachable && snapshot.worker_seen !== null && Date.now() - snapshot.worker_seen < 300000;
  const disabled = busy || !online;
  return <div className="cloud-workspace space-y-4 mt-5">
    <nav className="activity-tabs" aria-label="Cloud workspace">
      <a href="#cloud-jobs">Opportunities</a><a href="#cloud-notifications">Notifications</a><a href="#cloud-tasks">Local queue</a>
    </nav>
    <p role="status">{!online ? "Cloud offline" : refreshing && (error || !snapshot)
      ? "Connecting to cloud workspace…" : error ? "Cloud unavailable" : "Cloud connected"}</p>
    <p role="status">{!reachable ? "Local worker status unavailable" : recentWorker
      ? "Local worker contacted recently" : "Local worker unavailable · Local tasks remain queued"}</p>
    {snapshot?.worker_seen && <p className="supporting-text">Last contact {new Date(snapshot.worker_seen).toLocaleString()}</p>}
    {snapshot && <p className="supporting-text">
      {!snapshot.sync ? "No synchronization reported. Check the local worker and its workspace permissions."
        : `${snapshot.sync.status === "ok" ? "Cloud changes applied locally"
          : snapshot.sync.status === "backlog" ? "Applying queued cloud changes"
          : "Synchronization failed. Check the local worker connection and cloud configuration."} · ${new Date(snapshot.sync.checked).toLocaleString()}`}
    </p>}
    {online && error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <section id="cloud-jobs" className="info-panel space-y-3 rounded-xl border p-5">
      <h2 className="text-xl font-semibold">Cloud opportunities</h2>
      <p className="supporting-text">Scheduled public discovery and preliminary title ranking run in the cloud.</p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault(); void act(async () => { await read(query); setTerm(query); });
      }}>
        <label>Rank by title keywords<input className="profile-input block rounded border p-2" maxLength={64}
          value={query} onChange={(event) => setQuery(event.target.value)} /></label>
        <button className={button} disabled={disabled}>Rank and refresh</button>
      </form>
      {snapshot?.jobs.length === 0 && <p>No public listings from the latest discovery runs.</p>}
      <label>Local handoff <select value={capability} onChange={(event) => setCapability(event.target.value)}>
        <option value="import">Listing import</option><option value="documents">Document preparation</option>
        <option value="browser">Browser review</option><option value="inference">Local inference review</option>
      </select></label>
      <ul className="job-feed">{snapshot?.jobs.map((job) => <li className="space-y-2" key={job.seq}>
        <a className="underline" href={job.url} target="_blank" rel="noreferrer">{job.title}</a>
        <p>{job.location}{term && ` · ${job.score} title keyword matches`}</p>
        <button type="button" className={button} disabled={disabled || Boolean(error)} onClick={() => void act(async () => {
          const response = await apiFetch("/api/cloud/queue", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ job_seq: job.seq, capability }) });
          if (!response.ok) throw new Error(response.status === 409 ? "The listing is unavailable or the queue is full." : "Could not queue local import. Retry later.");
          setNotice("Queued for the local worker.");
          await read(term);
        })}>Queue local handoff</button>
      </li>)}</ul>
    </section>
    <section id="cloud-notifications" className="info-panel space-y-2 rounded-xl border p-5">
      <h2 className="text-xl font-semibold">Background notifications</h2>
      {!snapshot?.status.length && <p>No scheduled results yet.</p>}
      <ul>{snapshot?.status.map((item) => <li key={item.name}>
        {sources[item.name] ?? item.name.replace(/^discovery:/, "").replace(":", " · ")} · {labels[item.status] ?? item.status}
        {item.count !== null && (item.name === "recruitment" ? ` · ${item.count === 21 ? "21+" : item.count} recent subject matches` : ` · ${item.count} listings`)}
        {item.checked && ` · Checked ${new Date(item.checked).toLocaleString()}`}
        {item.due > 0 && ` · Next eligible ${new Date(item.due).toLocaleString()}`}
      </li>)}</ul>
    </section>
    <section id="cloud-tasks" className="info-panel space-y-2 rounded-xl border p-5">
      <h2 className="text-xl font-semibold">Local review queue</h2>
      <p className="supporting-text">Imports wait for your local worker. Resumes, private evidence, workflow approvals and application dispatch remain in local FRIDAY.</p>
      <button type="button" className={button} disabled={disabled} onClick={() => void act(() => read(term))}>Refresh task status</button>
      <details><summary>Worker controls</summary>
        <button className={button} type="button" disabled={disabled} onClick={() => void act(async () => {
          const response = await apiFetch("/api/cloud/revoke-worker", { method: "POST" });
          if (!response.ok) throw new Error("Could not revoke the worker.");
          setNotice("Worker access revoked. Rotate the enrollment secret before registering again.");
          await read(term);
        })}>Revoke worker access</button>
      </details>
      {snapshot?.tasks.length === 0 && <p>No recent local tasks.</p>}
      <ul>{snapshot?.tasks.map((task) => <li key={task.id}>{task.title} · {task.capability} · {
        task.reason && ["leased", "released"].includes(task.state) ? interventions[task.reason]
          : task.state === "completed" && task.capability !== "import"
          ? "Completed locally" : labels[task.state] ?? task.state}
        {task.state === "queued" && <button className={button} type="button" disabled={disabled} onClick={() => void act(async () => {
          const response = await apiFetch("/api/cloud/cancel", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: task.id }) });
          if (!response.ok) throw new Error("The task is no longer queued. Refresh its status.");
          await read(term);
        })}>Cancel queued task</button>}</li>)}</ul>
    </section>
  </div>;
}
