"use client";

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import Mascot from "./mascot";
import WorkspaceShell, { useWorkspaceFragment, WorkspaceNotice } from "./workspace-shell";
import { apiFetch, useDashboardSession } from "./session";

type Snapshot = {
  jobs: { seq?: number; title: string; location: string; url: string; score: number }[];
  status: { name: string; status: string; count: number | null; checked: number | null; due: number }[];
  tasks: { id: string; title: string; state: string; capability: string; reason: string | null }[];
  worker_seen: number | null;
  sync: { status: string; checked: number } | null;
  private_ranking?: boolean;
};
type RankedItem = { title: string | null; company: string | null; eligibility: string; score: number };
const button = "retry-button rounded-lg border px-4 py-2";
const labels: Record<string, string> = {
  queued: "Waiting for local worker", leased: "Claimed by local worker", completed: "Imported locally",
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

const pages = {
  home: { id: "home", label: "Home" },
  explore: { id: "cloud-jobs", label: "Explore" },
  notifications: { id: "cloud-notifications", label: "Notifications" },
  queue: { id: "cloud-tasks", label: "Local queue" },
  diagnostics: { id: "diagnostics", label: "Diagnostics" },
  appearance: { id: "appearance", label: "Appearance" },
  security: { id: "security", label: "Security" },
};

const groups = [
  { label: "Main", workspaces: [{ label: "Home", pages: [pages.home] }] },
  { label: "Career", workspaces: [
    { label: "Opportunities", pages: [pages.explore] },
    { label: "Notifications", pages: [pages.notifications] },
  ] },
  { label: "System", workspaces: [
    { label: "Agent Activity", pages: [pages.queue, pages.diagnostics] },
    { label: "Settings", pages: [pages.appearance, pages.security] },
  ] },
];

const publicGroups = [
  groups[0],
  { label: "Career", workspaces: [{ label: "Opportunities", pages: [pages.explore] }] },
  { label: "System", workspaces: [{ label: "Settings", pages: [pages.appearance] }] },
];

const capabilityLabels = {
  import: "Listing import", documents: "Document preparation", browser: "Browser review", inference: "Local inference review",
};

export default function CloudWorkspace({ online, appearance, diagnostics, session }: {
  online: boolean; appearance: ReactNode; diagnostics: ReactNode; session: ReactNode;
}) {
  const fragment = useWorkspaceFragment();
  const publicView = useDashboardSession() === "public";
  const navigation = publicView ? publicGroups : groups;
  const current = navigation.flatMap((group) => group.workspaces.flatMap((workspace) => workspace.pages))
    .find((page) => page.id === fragment) ?? pages.home;
  const home = current === pages.home;
  const readsCloud = current !== pages.appearance && current !== pages.security;
  const content = useRef<HTMLDivElement>(null);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [query, setQuery] = useState("");
  const [term, setTerm] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [capability, setCapability] = useState("import");
  const [refreshing, setRefreshing] = useState(true);
  const [revision, setRevision] = useState(0);
  const [readId, setReadId] = useState<string>();
  const [ranking, setRanking] = useState<RankedItem[]>();
  const [rankingError, setRankingError] = useState("");

  useEffect(() => {
    if (!readId || !online || publicView) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const response = await apiFetch("/api/cloud/private-reads/" + readId, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.status === 202) {
          timer = setTimeout(check, 10000);
          return;
        }
        const result = await response.json();
        if (controller.signal.aborted) return;
        if (!response.ok) throw new Error(result.error ?? "Personal ranking is unavailable.");
        setRanking(result.items);
        setReadId(undefined);
      } catch (error) {
        if (controller.signal.aborted) return;
        setRankingError(error instanceof Error ? error.message : "Could not load personal ranking.");
        setReadId(undefined);
      }
    }
    void check();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [readId, online, publicView]);

  useEffect(() => {
    if (!fragment) return;
    content.current?.querySelector<HTMLElement>("#destination-heading")?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [fragment]);

  useEffect(() => {
    if (!online || !readsCloud) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh(initial = false) {
      if (initial || !document.hidden) {
        setRefreshing(true);
        try {
          const path = publicView ? "/api/public/listings" : "/api/cloud";
          const response = await apiFetch(path + "?" + new URLSearchParams({ q: term }), {
            signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]),
          });
          if (!response.ok) throw new Error(response.status === 429 || response.status === 503
            ? "Cloud work is temporarily unavailable. Retry later or continue in local FRIDAY."
            : "The cloud workspace could not be loaded.");
          const result: Snapshot = await response.json();
          if (!controller.signal.aborted) {
            setSnapshot(publicView ? { jobs: result.jobs, status: [], tasks: [], worker_seen: null, sync: null } : result);
            setLoadError("");
          }
        } catch (reason) {
          if (!controller.signal.aborted) setLoadError(reason instanceof DOMException && reason.name === "TimeoutError"
            ? "The cloud request timed out. Refresh the workspace to retry."
            : reason instanceof Error && !(reason instanceof TypeError) ? reason.message : "Could not reach the cloud workspace.");
        } finally {
          if (!controller.signal.aborted) setRefreshing(false);
        }
      }
      if (!controller.signal.aborted && !publicView) timer = setTimeout(refresh, 60_000);
    }
    void refresh(true);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [revision, term, online, readsCloud, publicView]);

  async function act(action: () => Promise<void>) {
    setBusy(true); setActionError(""); setNotice("");
    try { await action(); setRevision((value) => value + 1); }
    catch (reason) { setActionError(reason instanceof Error && !(reason instanceof TypeError) ? reason.message : "Cloud work is unavailable."); }
    finally { setBusy(false); }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const keyword = query.trim();
    if (term === keyword) setRevision((value) => value + 1);
    else setTerm(keyword);
    if (home) window.location.hash = pages.explore.id;
  }

  const reachable = online && !loadError && !!snapshot;
  const recentWorker = reachable && snapshot.worker_seen !== null && Date.now() - snapshot.worker_seen < 300000;
  const disabled = busy || !online;
  const waiting = online && refreshing && !snapshot && !loadError;
  const connection = !online ? "Cloud offline" : waiting ? "Connecting to cloud workspace…" : loadError ? "Cloud unavailable" : "Cloud connected";
  const worker = !reachable ? "Local worker status unavailable" : recentWorker ? "Local worker contacted recently" : "Local worker unavailable";
  const workerSummary = <div className="cloud-status">
    <p role="status">{connection}</p>
    <p role="status">{worker}</p>
    {snapshot?.worker_seen && <p className="supporting-text">Last contact {new Date(snapshot.worker_seen).toLocaleString()}</p>}
  </div>;
  const searchForm = <form className={home ? "conversation-composer cloud-search" : "cloud-search"} onSubmit={search}>
    <label htmlFor="cloud-rank">Rank by title keywords</label>
    <div className="cloud-search-controls">
      <input id="cloud-rank" className="profile-input rounded-lg border p-2" maxLength={64}
        value={query} onChange={(event) => setQuery(event.target.value)} />
      <button className={button} disabled={disabled || refreshing}>{home ? "Explore listings" : "Rank and refresh"}</button>
    </div>
  </form>;

  return <WorkspaceShell groups={navigation} current={current.id} context={home ? undefined : "Cloud workspace"} title={current.label}
    hideTitle={home} contentRef={content}>
    {home ? <div className="conversation-workspace cloud-home" data-welcome="true">
      <div className="conversation-empty">
        <Mascot state={waiting ? "working" : !online || loadError ? "offline" : "idle"} />
        <h2>Cloud workspace</h2>
        <p className="supporting-text">{publicView ? "Explore public job listings." : "Explore public listings and queue work for your local worker."}</p>
      </div>
      {searchForm}
      <section className="conversation-brief" aria-label="Cloud and local status">
        {publicView ? <p role="status">{connection}</p> : workerSummary}
        {!publicView && <div className="conversation-brief-actions">
          <a href="#cloud-notifications">Background notifications</a>
          <a href="#cloud-tasks">Local queue</a>
        </div>}
      </section>
    </div> : null}

    <div className="cloud-workspace space-y-4">
      {readsCloud && online && loadError && <WorkspaceNotice tone="error">
        {loadError} <button type="button" className={button} onClick={() => setRevision((value) => value + 1)}>Retry</button>
      </WorkspaceNotice>}
      {actionError && <WorkspaceNotice tone="error">{actionError}</WorkspaceNotice>}
      {notice && <WorkspaceNotice>{notice}</WorkspaceNotice>}
      {!home && waiting && current !== pages.diagnostics && readsCloud && <WorkspaceNotice>Loading cloud records…</WorkspaceNotice>}

      {current === pages.explore && <section className="info-panel cloud-panel">
        <p className="supporting-text">Scheduled public discovery and preliminary title ranking run in the cloud.</p>
        {searchForm}
        {!publicView && snapshot?.private_ranking && <section aria-label="Personal ranking">
          <button type="button" className={button} disabled={disabled || !!readId} onClick={() => void act(async () => {
            setRanking(undefined);
            setRankingError("");
            const response = await apiFetch("/api/cloud/private-reads/ranking", { method: "POST" });
            if (!response.ok) throw new Error("Could not queue personal ranking. Try again later.");
            setReadId((await response.json()).id);
          })}>Rank with my preferences</button>
          {readId && <p role="status">Waiting for the local worker to rank your listings.</p>}
          {rankingError && <p role="alert">{rankingError}</p>}
          {ranking?.length === 0 && <p>No listings match your saved filters.</p>}
          {!!ranking?.length && <ul className="cloud-records">{ranking.map((item, index) => <li key={index}>
            <strong>{item.title ?? "Untitled listing"} · {item.company ?? "Unknown company"}</strong>
            <p>Fit {item.score}/100 · {item.eligibility}</p>
          </li>)}</ul>}
        </section>}
        {snapshot?.jobs.length === 0 && <p className="supporting-text">No public listings from the latest discovery runs.</p>}
        {!publicView && !!snapshot?.jobs.length && <label className="cloud-handoff">Local handoff
          <select className="profile-input rounded-lg border p-2" value={capability} onChange={(event) => setCapability(event.target.value)}>
            {Object.entries(capabilityLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>}
        <ul className="job-feed">{snapshot?.jobs.map((job) => <li className="space-y-2" key={job.seq ?? job.url}>
          <a className="underline" href={job.url} target="_blank" rel="noreferrer">{job.title}</a>
          <p>{job.location}{term && ' · ' + job.score + ' title keyword matches'}</p>
          {!publicView && <button type="button" className={button} disabled={disabled || Boolean(loadError)} onClick={() => void act(async () => {
            const response = await apiFetch("/api/cloud/queue", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ job_seq: job.seq, capability }) });
            if (!response.ok) throw new Error(response.status === 409 ? "The listing is unavailable or the queue is full." : "Could not queue local import. Retry later.");
            setNotice("Queued for the local worker.");
          })}>Queue local handoff</button>}
        </li>)}</ul>
      </section>}

      {current === pages.notifications && <section className="info-panel cloud-panel">
        <p className="supporting-text">Discovery results and recruitment subject counts from cloud schedules.</p>
        {snapshot?.status.length === 0 && <p className="supporting-text">No scheduled results yet.</p>}
        <ul className="cloud-records">{snapshot?.status.map((item) => <li key={item.name}>
          <strong>{sources[item.name] ?? item.name.replace(/^discovery:/, "").replace(":", " · ")}</strong>
          <p>{labels[item.status] ?? item.status}
            {item.count !== null && (item.name === "recruitment" ? ' · ' + (item.count === 21 ? "21+" : item.count) + ' recent subject matches' : ' · ' + item.count + ' listings')}
          </p>
          {item.checked && <p className="supporting-text">Checked {new Date(item.checked).toLocaleString()}</p>}
          {item.due > 0 && <p className="supporting-text">Next eligible {new Date(item.due).toLocaleString()}</p>}
        </li>)}</ul>
      </section>}

      {current === pages.queue && <section className="info-panel cloud-panel">
        {workerSummary}
        <p className="supporting-text">Queued work waits for your local worker. Open local FRIDAY to review private evidence, approve exact documents or authorize application dispatch.</p>
        <button type="button" className={button} disabled={disabled || refreshing} onClick={() => setRevision((value) => value + 1)}>Refresh task status</button>
        {snapshot?.tasks.length === 0 && <p className="supporting-text">No recent local tasks.</p>}
        <ul className="cloud-records">{snapshot?.tasks.map((task) => <li key={task.id}>
          <strong>{task.title}</strong>
          <p>{capabilityLabels[task.capability as keyof typeof capabilityLabels] ?? task.capability} · {
            task.capability === "documents" && task.reason === "unavailable" ? "Listing imported. Start document preparation in the local workspace."
              : task.reason && ["leased", "released"].includes(task.state) ? interventions[task.reason] ?? labels[task.state]
              : task.state === "completed" && task.capability !== "import" ? "Completed locally" : labels[task.state] ?? task.state
          }</p>
          {task.state === "queued" && <button className={button} type="button" disabled={disabled} onClick={() => void act(async () => {
            const response = await apiFetch("/api/cloud/cancel", { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ id: task.id }) });
            if (!response.ok) throw new Error("The task is no longer queued. Refresh its status.");
          })}>Cancel queued task</button>}
        </li>)}</ul>
      </section>}

      {current === pages.diagnostics && <section className="info-panel cloud-panel">
        {diagnostics}
        {workerSummary}
        {snapshot && <p className="supporting-text">
          {!snapshot.sync ? "No synchronization reported. Check the local worker and its workspace permissions."
            : (snapshot.sync.status === "ok" ? "Cloud changes applied locally" : snapshot.sync.status === "backlog"
              ? "Applying queued cloud changes" : "Synchronization failed. Check the local worker connection and cloud configuration.")
              + " · " + new Date(snapshot.sync.checked).toLocaleString()}
        </p>}
        <button type="button" className={button} disabled={disabled || refreshing} onClick={() => setRevision((value) => value + 1)}>Refresh worker status</button>
      </section>}

      <div hidden={current !== pages.appearance}>{appearance}</div>
      <div hidden={current !== pages.security}>
        {session}
        <details className="info-panel cloud-panel">
          <summary>Worker controls</summary>
          <p className="supporting-text">Revoking access prevents this worker from claiming new tasks.</p>
          <button className={button} type="button" disabled={disabled} onClick={() => void act(async () => {
            const response = await apiFetch("/api/cloud/revoke-worker", { method: "POST" });
            if (!response.ok) throw new Error("Could not revoke the worker.");
            setSnapshot((previous) => previous ? { ...previous, worker_seen: null, sync: null } : previous);
            setNotice("Worker access revoked. Rotate the enrollment secret before registering again.");
          })}>Revoke worker access</button>
        </details>
      </div>
    </div>
  </WorkspaceShell>;
}
