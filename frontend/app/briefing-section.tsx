"use client";

import { useEffect, useRef, useState } from "react";

const categoryLabels = { matches: "Strong job matches", deadlines: "Deadlines and reminders", recruitment: "Recruiter responses", intervention: "Application intervention" };
type Category = keyof typeof categoryLabels;
type Preferences = { timezone: string | null; quiet_start: number | null; quiet_end: number | null; categories: Category[];
  minimum_fit: number; daily_minute: number | null; weekly_day: number; weekly_minute: number | null };
type Summary = { start: string; end: string; snapshot_at: string; discovered: number; applications_created: number;
  recorded_submissions: number; outcomes: Record<string, number>; workflow_approvals: number; document_reviews: number;
  batch_reviews: number; outreach_drafts: number; upcoming_actions: number; interventions: number;
  upcoming_by_kind?: Record<string, number>;
  analytics?: { metrics: { submitted: number; responded: number; interviewed: number; pending: number };
    recommendations: { text: string; evidence: string; link: string }[] };
  guidance?: { profiles_reviewed: number; profiles_with_priority_gaps: number };
  career_reviews?: { reviews: number };
  recommendations: { text: string; link: string }[] };
type Notice = { id: string; kind: string; priority: number; title: string; created: string; read: boolean; link: string | null;
  detail: Partial<Summary> & { score?: number; due?: string; outcome?: string; received?: string; count?: number } };
type Inbox = { items: Notice[]; unread: number; more: boolean; revision: number; preferences: Preferences };
type Opening = { greeting: string; now: string; since: string | null; through: string; total: number;
  jobs: { id: string; title: string | null; company: string | null; score: number }[] };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
const priorities = ["", "Routine", "Important", "High priority"];
const dayNames = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const date = (value: string) => new Date(value).toLocaleString();

function hhmm(value: number | null) {
  return value === null ? "" : [Math.floor(value / 60), value % 60].map((part) => String(part).padStart(2, "0")).join(":");
}
function minutes(entry: FormDataEntryValue | null) {
  if (!entry) return null;
  const [hour, minute] = String(entry).split(":").map(Number);
  return hour * 60 + minute;
}
function Report({ report }: { report: Partial<Summary> }) {
  return <div className="space-y-2">
    {report.start && report.end && <p>{date(report.start)} to {date(report.end)}</p>}
    <p>{report.discovered} listings discovered · {report.applications_created} application records created · {report.recorded_submissions} recorded submissions</p>
    {Object.keys(report.outcomes ?? {}).length > 0 && <ul className="list-disc pl-5">
      {Object.entries(report.outcomes ?? {}).map(([kind, count]) => <li key={kind}>{kind.replaceAll("_", " ")} · {count} matched messages</li>)}
    </ul>}
    <p>At generation · {report.workflow_approvals} workflow approvals · {report.document_reviews} document reviews · {report.batch_reviews} batch reviews · {report.outreach_drafts} outreach drafts</p>
    <p>{report.upcoming_actions} upcoming reminders · {report.interventions} applications needing attention</p>
    {report.upcoming_by_kind && Object.keys(report.upcoming_by_kind).length > 0 && <ul className="list-disc pl-5">
      {Object.entries(report.upcoming_by_kind).map(([kind, count]) => <li key={kind}>{kind.replaceAll("_", " ")} · {count}</li>)}
    </ul>}
    {report.analytics && <div>
      <p>Weekly submission cohort · {report.analytics.metrics.submitted} submitted · {report.analytics.metrics.responded} with a response · {report.analytics.metrics.interviewed} with an interview invitation · {report.analytics.metrics.pending} pending.</p>
      {report.analytics.recommendations.map((item) => <p key={item.text}>{item.text} {item.evidence}</p>)}
      <a className="underline" href="#workflows">Open Workflows to review outcome analytics</a>
    </div>}
    {report.guidance && <p>{report.guidance.profiles_with_priority_gaps} of {report.guidance.profiles_reviewed} reviewed profiles have recurring skill gaps. <a className="underline" href="#workflows">Open Workflows to review career guidance</a></p>}
    {report.career_reviews && <p>{report.career_reviews.reviews} career assessments saved. <a className="underline" href="#workflows">Compare assessments in Workflows</a></p>}
    {report.recommendations?.map((item) => <p key={item.text}><a className="underline" href={item.link}>{item.text}</a></p>)}
  </div>;
}

export default function BriefingSection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [opening, setOpening] = useState<Opening | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [offset, setOffset] = useState(0);
  const visit = useRef<string | null>(null);
  const opened = inbox !== null;

  async function request<T>(path = "", method = "GET", data?: object): Promise<T> {
    const response = await fetch(backendUrl + "/api/briefings" + path, {
      method, cache: "no-store", headers: { Authorization: "Bearer " + token.trim(),
        ...(data && { "Content-Type": "application/json" }) }, body: data && JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Briefing request failed.");
    return result;
  }

  useEffect(() => {
    if (!opened) return;
    let active = true;
    const timer = setInterval(() => {
      fetch(`${backendUrl}/api/briefings?offset=${offset}`, { headers: { Authorization: "Bearer " + token.trim() }, cache: "no-store" })
        .then(async (response) => {
          if (!response.ok) return;
          const data: Inbox = await response.json();
          if (active) setInbox((prior) => prior && prior.revision > data.revision ? prior : data);
        }).catch(() => {});
    }, 30_000);
    return () => { active = false; clearInterval(timer); };
  }, [opened, backendUrl, token, offset]);

  async function act(action: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Briefing request failed."); }
    finally { setBusy(false); }
  }

  async function load(page: number) {
    setInbox(await request<Inbox>(`?offset=${page}`)); setOffset(page);
  }

  const prefs = inbox?.preferences;
  return <section id="briefings" className="info-panel mt-5 space-y-4 rounded-2xl border p-6" aria-label="Briefings and notifications">
    <h2 className="text-2xl font-medium">Briefings and notifications</h2>
    {!inbox ? <form className="space-y-2" onSubmit={(event) => {
      event.preventDefault();
      void act(async () => {
        await load(0);
        visit.current ??= crypto.randomUUID();
        setOpening(await request<Opening>("/open", "POST", { id: visit.current, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }));
      });
    }}>
      <label>Local profile token<input className={input} type="password" autoComplete="off" value={token} required
        onChange={(event) => setToken(event.target.value)} /></label>
      <button type="submit" className={button} disabled={busy}>Open briefings</button>
    </form> : <>
      {opening && <article className="space-y-2 rounded-lg border p-3">
        <h3 className="font-medium">{opening.greeting}</h3>
        <p>{opening.total} relevant {opening.total === 1 ? "job" : "jobs"} discovered {opening.since ? `since ${date(opening.since)}` : "in the 24 hours before this visit"}.</p>
        {opening.jobs.map((job) => <p key={job.id}>
          <a className="underline" href="#job-discovery">{job.title ?? "Saved job"}{job.company ? ` · ${job.company}` : ""} · Estimated fit {Math.round(job.score)}/100</a>
        </p>)}
      </article>}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
          setInbox(await request<Inbox>("/refresh", "POST")); setOffset(0);
        })}>Check for new notifications</button>
        <button type="button" className={button} disabled={busy} onClick={() => {
          setInbox(null); setOpening(null); setToken(""); visit.current = null;
        }}>Lock briefings</button>
      </div>
      {prefs && <details>
        <summary>Notification preferences</summary>
        <form key={inbox.revision} className="mt-2 space-y-2" onSubmit={(event) => {
          event.preventDefault(); const fields = new FormData(event.currentTarget);
          void act(async () => {
            setInbox(await request<Inbox>("/preferences", "PUT", {
              revision: inbox.revision, timezone: fields.get("timezone") || null,
              categories: fields.getAll("category"), minimum_fit: Number(fields.get("fit")),
              quiet_start: minutes(fields.get("quiet-start")), quiet_end: minutes(fields.get("quiet-end")),
              daily_minute: minutes(fields.get("daily")), weekly_day: Number(fields.get("weekday")), weekly_minute: minutes(fields.get("weekly")),
            })); setOffset(0);
          });
        }}>
          <label>IANA timezone, or blank to use the scheduler timezone<input name="timezone" className={input} maxLength={80} defaultValue={prefs.timezone ?? ""} /></label>
          <div className="flex flex-wrap gap-3">
            <label>Quiet hours start<input name="quiet-start" type="time" className={input} defaultValue={hhmm(prefs.quiet_start)} /></label>
            <label>Quiet hours end<input name="quiet-end" type="time" className={input} defaultValue={hhmm(prefs.quiet_end)} /></label>
            <label>Daily briefing time<input name="daily" type="time" className={input} defaultValue={hhmm(prefs.daily_minute)} /></label>
            <label>Weekly report day<select name="weekday" className={input} defaultValue={prefs.weekly_day}>
              {dayNames.map((day, index) => <option key={day} value={index}>{day}</option>)}
            </select></label>
            <label>Weekly report time<input name="weekly" type="time" className={input} defaultValue={hhmm(prefs.weekly_minute)} /></label>
            <label>Minimum estimated job fit<input name="fit" type="number" className={input} min={0} max={100} required defaultValue={prefs.minimum_fit} /></label>
          </div>
          <p className="text-sm">Leave a report time blank to stop generating that report.</p>
          {(Object.keys(categoryLabels) as Category[]).map((category) => <label key={category} className="flex gap-2">
            <input type="checkbox" name="category" value={category} defaultChecked={prefs.categories.includes(category)} />{categoryLabels[category]}
          </label>)}
          <button type="submit" className={button} disabled={busy}>Save notification preferences</button>
        </form>
      </details>}
      <h3 className="font-medium">Notification center · {inbox.unread} unread</h3>
      {!inbox.items.length && <p>No notifications on this page.</p>}
      {inbox.items.map((item) => <article key={item.id} className="space-y-2 rounded-lg border p-3">
        <h4 className="font-medium">{item.link ? <a className="underline" href={item.link}>{item.title}</a> : item.title}</h4>
        <p className="text-sm">{priorities[item.priority]} · {item.read ? "Read" : "Unread"} · {date(item.created)}</p>
        {item.detail.score !== undefined && <p>Estimated fit · {Math.round(item.detail.score)}/100</p>}
        {item.detail.due && <p>Due {date(item.detail.due)}</p>}
        {item.detail.received && <p>{item.detail.outcome ? `${item.detail.outcome} · ` : ""}Received {date(item.detail.received)}</p>}
        {item.detail.count !== undefined && <p>{item.detail.count} applications need manual attention.</p>}
        {(item.kind === "daily" || item.kind === "weekly") && <Report report={item.detail} />}
        <div className="flex gap-2">
          {[item.read ? "unread" : "read", "dismiss"].map((action) => <button key={action} type="button" className={button} disabled={busy}
            onClick={() => void act(async () => {
              await request(`/notifications/${item.id}`, "POST", { action });
              await load(offset);
            })}>{action === "dismiss" ? "Dismiss" : item.read ? "Mark unread" : "Mark read"}</button>)}
        </div>
      </article>)}
      {offset > 0 && <button type="button" className={button} disabled={busy} onClick={() => void act(() => load(offset - 40))}>Previous</button>}
      {inbox.more && <button type="button" className={button} disabled={busy} onClick={() => void act(() => load(offset + 40))}>Next</button>}
    </>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
