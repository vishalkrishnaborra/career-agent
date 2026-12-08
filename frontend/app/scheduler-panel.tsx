"use client";

import { useEffect, useState } from "react";

const labels = { discovery: "Discover and rank jobs", gmail: "Read Gmail updates", alerts: "Check deadlines and reminders", preparation: "Prepare local application drafts" };
type Task = keyof typeof labels;
type Rule = { enabled: boolean; minutes: number; priority: number; daily_limit: number };
type Settings = { paused: boolean; timezone: string; quiet_start: number | null; quiet_end: number | null;
  concurrency: number; adaptive_discovery: boolean; minimum_fit: number; tasks: Record<Task, Rule> };
type View = { revision: number; now: string; allowed: boolean; settings: Settings;
  tasks: Record<Task, { next: string | null; running: boolean; used: number }>;
  alerts: { id: string; kind: string; due: string; title?: string | null }[];
  ranked: { target: string; score: number; ranked_at: string; title?: string | null }[];
  history: { task: Task; status: string; count: number; started: string; ended: string | null }[];
};
const kinds = Object.keys(labels) as Task[];
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
const alertNames: Record<string, string> = {
  interview: "Interview", assessment: "Assessment", deadline: "Recruitment deadline", follow_up: "Follow-up due", job_deadline: "Job deadline",
};

function timeField(value: number | null) {
  return value === null ? "" : [Math.floor(value / 60), value % 60].map((part) => String(part).padStart(2, "0")).join(":");
}

function minuteField(value: FormDataEntryValue | null) {
  if (!value) return null;
  const [hours, minutes] = String(value).split(":").map(Number);
  return hours * 60 + minutes;
}

async function request(backendUrl: string, token: string, path = "", method = "GET", body?: object): Promise<View> {
  const response = await fetch(backendUrl + "/api/scheduler" + path, {
    method, headers: { Authorization: "Bearer " + token.trim(), ...(body && { "Content-Type": "application/json" }) },
    body: body && JSON.stringify(body), cache: "no-store",
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Scheduler request failed.");
  return result;
}

export default function SchedulerPanel({ backendUrl, token }: { backendUrl: string; token: string }) {
  const [view, setView] = useState<View | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const loaded = view !== null;
  useEffect(() => {
    if (!loaded) return;
    let live = true;
    const timer = setInterval(() => {
      void request(backendUrl, token).then((data) => {
        if (live) setView((prior) => prior && prior.revision > data.revision ? prior : data);
      }).catch(() => {});
    }, 15_000);
    return () => { live = false; clearInterval(timer); };
  }, [backendUrl, token, loaded]);

  async function act(action: () => Promise<void>) {
    setBusy(true); setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Scheduler request failed."); }
    finally { setBusy(false); }
  }

  async function save(settings: Settings) {
    if (view) setView(await request(backendUrl, token, "", "PUT", { ...settings, revision: view.revision }));
  }

  const format = (value: string) => new Date(value).toLocaleString(undefined, {
    timeZone: view?.settings.timezone, timeZoneName: "short",
  });
  return <section aria-label="Background scheduler" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-medium">Background scheduler</h3>
    <button className={button} type="button" disabled={busy}
      onClick={() => void act(async () => setView(await request(backendUrl, token)))}>{view ? "Refresh scheduler" : "Open scheduler"}</button>
    {message && <p role="status">{message}</p>}
    {view && <>
      <p>System time · {format(view.now)}</p>
      <p>{view.settings.paused ? "Paused" : view.allowed ? "Enabled" : "Waiting for supervisor permission"}</p>
      {!view.allowed && <p className="text-sm">Background tasks require Autonomous mode, workspace reads, and a released emergency stop.</p>}
      <button type="button" className={button} disabled={busy}
        onClick={() => void act(() => save({ ...view.settings, paused: !view.settings.paused }))}>
        {view.settings.paused ? "Resume scheduler" : "Pause scheduler"}</button>
      <form className="space-y-3" key={view.revision} onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const tasks = Object.fromEntries(kinds.map((task) => [task, {
          enabled: fields.has(task), minutes: Number(fields.get(task + "-minutes")),
          priority: Number(fields.get(task + "-priority")), daily_limit: Number(fields.get(task + "-limit")),
        }])) as Record<Task, Rule>;
        void act(() => save({ ...view.settings, tasks, timezone: String(fields.get("timezone")),
          quiet_start: minuteField(fields.get("quiet-start")), quiet_end: minuteField(fields.get("quiet-end")),
          concurrency: Number(fields.get("concurrency")), minimum_fit: Number(fields.get("fit")),
          adaptive_discovery: fields.has("adaptive"),
        }));
      }}>
        <div className="flex flex-wrap gap-3">
          <label>IANA timezone<input className={input} name="timezone" maxLength={80} required
            defaultValue={view.revision ? view.settings.timezone : Intl.DateTimeFormat().resolvedOptions().timeZone} /></label>
          <label>Quiet hours start<input className={input} name="quiet-start" type="time" defaultValue={timeField(view.settings.quiet_start)} /></label>
          <label>Quiet hours end<input className={input} name="quiet-end" type="time" defaultValue={timeField(view.settings.quiet_end)} /></label>
          <label>Concurrent tasks<select className={input} name="concurrency" defaultValue={view.settings.concurrency}><option>1</option><option>2</option></select></label>
          <label>Minimum estimated fit for drafts<input className={input} name="fit" type="number" min={0} max={100} required defaultValue={view.settings.minimum_fit} /></label>
        </div>
        <label className="flex gap-2"><input name="adaptive" type="checkbox" defaultChecked={view.settings.adaptive_discovery} />Adapt discovery to recent posting patterns</label>
        {kinds.map((task) => <fieldset className="space-y-2 rounded border p-2" key={task}>
          <legend>{labels[task]}</legend>
          <div className="flex flex-wrap items-end gap-3">
            <label><input type="checkbox" name={task} defaultChecked={view.settings.tasks[task].enabled} /> Enabled</label>
            <label>Interval in minutes<input className={input} type="number" name={task + "-minutes"} required min={5} max={10080} defaultValue={view.settings.tasks[task].minutes} /></label>
            <label>Priority<input className={input} type="number" name={task + "-priority"} required min={1} max={5} defaultValue={view.settings.tasks[task].priority} /></label>
            <label>Daily run limit<input className={input} type="number" name={task + "-limit"} required min={1} max={48} defaultValue={view.settings.tasks[task].daily_limit} /></label>
          </div>
          <p className="text-sm">{view.tasks[task].running ? "Running" : view.tasks[task].next && !view.settings.paused && view.allowed ?
            `Next eligible run · ${format(view.tasks[task].next)}` : "Waiting"} · {view.tasks[task].used} runs today (UTC)</p>
        </fieldset>)}
        <button className={button} type="submit" disabled={busy}>Save scheduling settings</button>
      </form>
      {view.ranked.length > 0 && <details>
        <summary>Latest ranked jobs · {format(view.ranked[0].ranked_at)}</summary>
        <ol>{view.ranked.map((job) => <li key={job.target}>
          <a className="underline" href="#job-discovery">{job.title ?? "Saved job"} · Estimated fit {Math.round(job.score)}/100</a>
        </li>)}</ol>
      </details>}
      <h4 className="font-medium">Alerts</h4>
      {!view.alerts.length && <p>No unread scheduling alerts.</p>}
      {view.alerts.map((alert) => <p key={alert.id} className="flex flex-wrap items-center gap-2">
        <a className="underline" href={alert.kind === "job_deadline" ? "#job-discovery" : "#applications"}>
          {alertNames[alert.kind] ?? alert.kind}{alert.title ? ` · ${alert.title}` : ""} · {format(alert.due)}</a>
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          await request(backendUrl, token, `/alerts/${alert.id}/read`, "POST");
          setView(await request(backendUrl, token));
        })}>Mark read</button>
      </p>)}
      <details><summary>Execution history</summary>
        {view.history.map((run, index) => <p className="text-sm" key={run.task + run.started + index}>
          {format(run.started)} · {labels[run.task]} · {run.status} · {run.count} changes</p>)}
      </details>
    </>}
  </section>;
}
