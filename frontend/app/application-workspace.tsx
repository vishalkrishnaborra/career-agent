"use client";

import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./session";

export type TrackerCard = {
  id: string; job_id: string; version: number; title: string | null; company: string | null;
  lane: string; deadline: string | null; execution_status: string | null; intervention: string | null;
  recruitment?: { kind: string; received: string } | null;
  upcoming?: { kind: string; at: string } | null;
};
type Scope = { application_id: string; version: number };
type Target = { scope: Scope; digest: string | null };
type Run = {
  id: string; status: string; application_batch?: Scope[];
  application_results?: { application_id: string; prepared: boolean; issue: string | null }[];
};
type Approval = { workflow_id: string; revision: number; expires_at: string; status: string;
  preview: { application_batch?: Target[] } };

const button = "retry-button rounded-lg border px-3 py-2";
const lanes = [
  ["draft", "Drafts"], ["prepared", "Prepared"], ["intervention", "Needs intervention"],
  ["submitted", "Submitted"], ["interview", "Interviews and assessments"], ["outcome", "Decisions"],
] as const;
const readable = (value: string) => value.replaceAll("_", " ");
const date = (value: string) => new Date(value).toLocaleString();
const label = (item: TrackerCard) => [item.title ?? "Application", item.company].filter(Boolean).join(" · ");

export function ApplicationBoard({ cards, busy, selected, setSelected, open }: {
  cards: TrackerCard[]; busy: boolean; selected: string[];
  setSelected: (ids: string[]) => void; open: (id: string) => void;
}) {
  const [filter, setFilter] = useState("all");
  return <section className="space-y-3" aria-labelledby="application-board-title">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 id="application-board-title" className="text-lg font-semibold">Application board</h3>
      <label>Status <select className="profile-input rounded border p-2" value={filter} onChange={(event) => setFilter(event.target.value)}>
        <option value="all">All statuses</option>
        {lanes.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select></label>
    </div>
    {filter === "all" && !cards.length && <p className="supporting-text application-board-empty">No applications on this page.</p>}
    <div className="application-board" role="region" aria-label="Application statuses" hidden={filter === "all" && !cards.length}>
      {lanes.filter(([key]) => filter === "all" || key === filter).map(([key, name]) => {
        const entries = cards.filter((item) => item.lane === key);
        return <section className="application-lane" key={key} aria-label={name} data-empty={filter === "all" && entries.length === 0}>
          <h4 className="font-semibold">{name} <span className="supporting-text">({entries.length})</span></h4>
          {entries.length === 0 && <p className="supporting-text">No records on this page.</p>}
          {entries.map((item) => <article key={item.id} className="application-card">
            <button type="button" className="text-left font-medium underline" disabled={busy}
              onClick={() => open(item.id)}>{label(item)}</button>
            {item.recruitment && <p className="supporting-text capitalize">{readable(item.recruitment.kind)} · {date(item.recruitment.received)}</p>}
            {item.deadline && <p className="supporting-text">Listing deadline · {date(item.deadline)}</p>}
            {item.upcoming && <p className="supporting-text capitalize">{readable(item.upcoming.kind)} · {date(item.upcoming.at)}</p>}
            {item.intervention && <p className="supporting-text capitalize">{readable(item.intervention)}</p>}
            {["draft", "prepared", "intervention"].includes(item.lane) && <label className="profile-check">
              <input type="checkbox" aria-label={`Select ${label(item)} for preparation`} checked={selected.includes(item.id)}
                disabled={busy || (selected.length >= 6 && !selected.includes(item.id))}
                onChange={(event) => setSelected(event.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id))} />
              Select for preparation
            </label>}
          </article>)}
        </section>;
      })}
    </div>
  </section>;
}

async function workflow<T>(path: string, body?: object): Promise<T> {
  const response = await apiFetch("/api/workflows" + path, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : {});
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Workflow status is unavailable.");
  return data;
}

export function ApplicationPreparationMonitor({ id, cards, open, finished }: {
  id: string; cards: TrackerCard[]; open: (id: string) => void; finished: () => void;
}) {
  const [run, setRun] = useState<Run>();
  const [approval, setApproval] = useState<Approval>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const onFinished = useRef(finished);
  useEffect(() => { onFinished.current = finished; }, [finished]);
  const path = "/" + id;

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await workflow<Run>(path);
        if (!active) return;
        setRun(next);
        setError("");
        if (next.status === "awaiting_approval") {
          const approvals = await workflow<Approval[]>("/approvals");
          if (active) setApproval(approvals.find((item) => item.workflow_id === id));
        } else setApproval(undefined);
        if (!active) return;
        if (next.status === "completed") onFinished.current();
        if (["awaiting_approval", "running"].includes(next.status)) timer = setTimeout(poll, 1100);
      } catch (reason) {
        if (active) {
          setError(reason instanceof Error ? reason.message : "Progress is unavailable.");
          timer = setTimeout(poll, 2500);
        }
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [id, path, revision]);

  async function control(action: string, body: object = {}) {
    setBusy(true);
    try {
      await workflow(path + "/" + action, body);
      setRevision((value) => value + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Workflow action failed.");
    } finally { setBusy(false); }
  }

  function name(identifier: string) {
    const item = cards.find((card) => card.id === identifier);
    return item ? label(item) : "Application " + identifier.slice(0, 8);
  }
  const targets = run?.application_batch ?? [];
  return <section className="space-y-3 rounded-lg border p-3" aria-label="Application preparation progress">
    <h4 className="font-semibold">Application preparation</h4>
    <p role="status" className="capitalize">{run ? readable(run.status) : "Loading workflow"}</p>
    {targets.length > 0 && <progress className="w-full" max={targets.length} value={run?.application_results?.length ?? 0}
      aria-label="Application preparations processed" />}
    {approval?.status === "pending" && approval.preview.application_batch && <div className="space-y-2">
      <p>Review the selected application versions before approving local preparation. Expires {date(approval.expires_at)}.</p>
      <ul className="list-disc pl-5">{approval.preview.application_batch.map(({ scope, digest }) => <li key={scope.application_id}>
        {name(scope.application_id)} · Version {scope.version}{digest ? "" : " · Unavailable at planning"}
      </li>)}</ul>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="button" disabled={busy} onClick={() => void control("approval", { revision: approval.revision, decision: "approve" })}>Approve preparation scope</button>
        <button className={button} type="button" disabled={busy} onClick={() => void control("approval", { revision: approval.revision, decision: "reject" })}>Reject preparation scope</button>
      </div>
    </div>}
    {run && targets.length > 0 && <ul className="space-y-1">
      {targets.map((target) => {
        const result = run.application_results?.find((item) => item.application_id === target.application_id);
        return <li key={target.application_id} className="flex flex-wrap gap-2">
          <button className="underline" type="button" onClick={() => open(target.application_id)}>{name(target.application_id)}</button>
          <span>{result?.prepared ? "Prepared for review" : result?.issue ?? "Pending preparation"}</span>
        </li>;
      })}
    </ul>}
    <div className="flex flex-wrap gap-2">
      {run?.status === "interrupted" && <button className={button} type="button" disabled={busy} onClick={() => void control("resume")}>Run approved preparation</button>}
      {run?.status === "running" && <button className={button} type="button" disabled={busy} onClick={() => void control("pause")}>Pause preparation</button>}
      {run && ["interrupted", "running", "awaiting_approval"].includes(run.status) &&
        <button className={button} type="button" disabled={busy} onClick={() => void control("cancel")}>Cancel preparation</button>}
      <a href="#workflow-executions" className="underline" onClick={() =>
        window.dispatchEvent(new CustomEvent("friday:open-workflow", { detail: id }))}>Open workflow history</a>
    </div>
    {error && <p role="alert">{error}</p>}
  </section>;
}
