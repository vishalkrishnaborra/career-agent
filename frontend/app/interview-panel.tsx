"use client";

import { apiFetch, useHostedWorkspace } from "./session";

import { useEffect, useRef, useState } from "react";

type App = { id: string; title: string | null; company: string | null };
type Event = { kind: string; title: string; start: string; end: string; timezone: string; meeting_link: string | null; reminders: number[] };
type Record = { id: string; application_id: string; source: string | null; version: number; status: string; event: Event; published: Event | null };
type Source = { id: string; subject: string; application_id: string | null; available_types: string[];
  meeting_link: string | null; dates: { kind: string; value: string; timezone_confirmed: boolean }[] };
type Connection = { configured: boolean; connected: boolean; account: string | null };
type Preview = { approval: string; action: "save" | "cancel"; conflicts: number; calendar: string; event: Event };
type Brief = { role: string; employer: string; description: string; industries: string[];
  evidence: { text: string; entry_id: string; field: string }[]; prompts: string[] };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block w-full rounded-lg border p-2";
const local = (value: string, timezone?: string) => new Date(value).toLocaleString(undefined, timezone ? { timeZone: timezone, timeZoneName: "short" } : undefined);

export default function InterviewPanel({ applications, requested }: {
  applications: App[];
  requested?: { id: string } | null;
}) {
  const hosted = useHostedWorkspace();
  const [grant, setGrant] = useState<Connection | null>(null);
  const [data, setData] = useState<{ items: Record[]; sources: Source[] } | null>(null);
  const [record, setRecord] = useState<Record | null>(null);
  const [source, setSource] = useState<Source | null>(null);
  const [formKey, setFormKey] = useState(0);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [brief, setBrief] = useState<Brief | null>(null);
  const [auth, setAuth] = useState("");
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [notice, setNotice] = useState("");
  const startRef = useRef<HTMLInputElement>(null);
  const endRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (requested) void act(async () => {
      const dashboard = await refresh();
      const item = dashboard.items.find((row) => row.id === requested.id);
      if (item) open(item);
      else setNotice("This calendar record is unavailable. Refresh the review queue.");
    });
  }, [requested]);

  async function request<T>(path: string, method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api/communications" + path, {
      method, cache: "no-store", headers: {
        ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Calendar request failed.");
    return result;
  }

  async function act(action: () => Promise<unknown>) {
    setBusy(true); setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Calendar request failed."); }
    finally { setBusy(false); }
  }

  async function refresh() {
    const [connection, dashboard] = await Promise.all([
      request<Connection>("/calendar"), request<{ items: Record[]; sources: Source[] }>("/interviews"),
    ]);
    setGrant(connection); setData(dashboard);
    if (connection.connected) setAuth("");
    return dashboard;
  }

  function open(item: Record | null, mail: Source | null = null) {
    setRecord(item); setSource(mail); setPreview(null); setBrief(null); setDirty(false);
    setFormKey((key) => key + 1);
  }

  async function makePreview(action: "save" | "cancel") {
    if (record) setPreview(await request<Preview>(`/interviews/${record.id}/preview`, "POST", { expected_version: record.version, action }));
  }

  async function change(action: "apply" | "reconcile" | "discard") {
    if (!record) return;
    const payload = { expected_version: record.version,
      ...(action === "apply" && preview ? { action: preview.action, approval: preview.approval, confirmed: true } : {}),
    };
    const result = await request<Record>(`/interviews/${record.id}/${action}`, "POST", payload);
    open(result); await refresh();
  }

  const event = record?.event;
  const editable = !record || !["uncertain", "cancelled", "dispatching"].includes(record.status);
  const appId = record?.application_id ?? source?.application_id;
  const kinds = source?.available_types ?? (record?.source ? [record.event.kind] : ["interview", "assessment", "deadline"]);
  const upcoming = (data?.items ?? []).filter((item) => item.status !== "cancelled" &&
    new Date((item.published ?? item.event).end) >= new Date());
  const upcomingIds = new Set(upcoming.map((item) => item.id));

  return <section id="interviews-and-deadlines" aria-label="Interviews and deadlines" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-medium">Interviews and deadlines</h3>
    <button className={button} type="button" disabled={busy} onClick={() => void act(refresh)}>{data ? "Refresh interviews" : "Open interviews"}</button>
    {notice && <p role="status">{notice}</p>}
    {grant && <details>
      <summary>Google Calendar {grant.account ? `· ${grant.account}` : "· Disconnected"}</summary>
      {hosted && <p>Manage Calendar authorization in local FRIDAY.</p>}
      {!grant.connected && !hosted && <form className="space-y-2" onSubmit={(e) => {
        e.preventDefault(); const form = e.currentTarget; const fields = new FormData(form); form.reset();
        void act(async () => {
          setGrant(await request<Connection>("/calendar", "PUT", { client_id: fields.get("client"), client_secret: fields.get("secret") }));
          setAuth("");
        });
      }}>
        <label>Separate Calendar OAuth client ID<input className={input} name="client" required maxLength={255} /></label>
        <label>Calendar OAuth client secret<input className={input} name="secret" required type="password" autoComplete="off" maxLength={255} /></label>
        <button className={button} disabled={busy} type="submit">Save Calendar client</button>
      </form>}
      {!grant.connected && grant.configured && !hosted && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
        const result = await request<{ url: string }>("/calendar/authorize", "POST");
        const url = new URL(result.url);
        if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/v2/auth") throw new Error("Unexpected authorization destination.");
        setAuth(url.href);
      })}>Prepare Calendar authorization</button>}
      {auth && <p><a className="underline" href={auth} target="_blank" rel="noopener noreferrer">Continue to Google</a></p>}
      {grant.connected && !hosted && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
        await request("/calendar", "DELETE"); setPreview(null); await refresh();
      })}>Disconnect Calendar locally</button>}
    </details>}
    {data && <>
      <h4 className="font-medium">Upcoming</h4>
      {!upcoming.length && <p>No upcoming items.</p>}
      {upcoming.map((item) => <p key={item.id}><button type="button" className="underline" onClick={() => open(item)}>
        {(item.published ?? item.event).title} · {local((item.published ?? item.event).start)} · {item.status}</button></p>)}
      <details><summary>Past and cancelled records</summary>
        {data.items.filter((item) => !upcomingIds.has(item.id)).map((item) => <p key={item.id}>
          <button type="button" className="underline" onClick={() => open(item)}>{item.event.title} · {item.status}</button></p>)}
      </details>
      <h4 className="font-medium">Recruitment emails to review</h4>
      {data.sources.map((mail) => <article key={mail.id} className="rounded-lg border p-2">
        <p>{mail.subject}</p>
        {mail.dates.length ? mail.dates.map((date) => <p key={date.value}>{date.kind} · {date.value}
          {!date.timezone_confirmed && " · Confirm time and timezone"}</p>) : <p>Confirm the date and time in the source email.</p>}
        {mail.application_id ? <button type="button" className={button} onClick={() => open(null, mail)}>Review proposed event</button>
          : <p>Match this message in Recruitment email first.</p>}
      </article>)}
      <button type="button" className={button} onClick={() => open(null)}>New local event</button>
      {source?.dates.filter((date) => /^20\d\d-\d\d-\d\d[T ]\d\d:\d\d/.test(date.value)).map((date) =>
        <div className="flex flex-wrap items-center gap-2" key={date.value}>
          <span>{date.value}</span>
          {([["start", startRef], ["end", endRef]] as const).map(([label, ref]) =>
            <button type="button" className={button} key={label} onClick={() => {
              if (ref.current) ref.current.value = date.value.replace(" ", "T");
              setDirty(true); setPreview(null);
            }}>Use as {label}</button>)}
        </div>)}
      <form key={formKey} className="space-y-2" onChange={() => { setDirty(true); setPreview(null); }} onSubmit={(e) => {
        e.preventDefault(); const fields = new FormData(e.currentTarget);
        const reminders = String(fields.get("reminders") ?? "").trim();
        const item = { kind: fields.get("kind"), title: fields.get("title"), start: fields.get("start"), end: fields.get("end"),
          timezone: fields.get("timezone"), meeting_link: fields.get("link") || null,
          reminders: reminders ? reminders.split(",").map((number) => Number(number.trim())) : [] };
        void act(async () => {
          const updated = record
            ? await request<Record>(`/interviews/${record.id}`, "PUT", { ...item, expected_version: record.version })
            : await request<Record>("/interviews", "POST", { ...item, application_id: appId ?? fields.get("application"), source: source?.id ?? null });
          open(updated); await refresh();
        });
      }}>
        {!appId && <label>Application<select className={input} name="application" required>
          <option value="">Choose an application</option>
          {applications.map((app) => <option key={app.id} value={app.id}>{app.title} · {app.company}</option>)}
        </select></label>}
        <label>Type<select className={input} name="kind" defaultValue={event?.kind ?? kinds[0]} disabled={!editable}>
          {kinds.map((kind) => <option key={kind} value={kind}>{kind}</option>)}</select></label>
        <label>Title<input className={input} name="title" defaultValue={event?.title ?? source?.subject} maxLength={200} required readOnly={!editable} /></label>
        <p className="text-sm">Enter a complete time such as 2027-03-28T14:00 or include an explicit UTC offset. Use the source email to confirm both times.</p>
        <label>Start<input ref={startRef} className={input} name="start" required defaultValue={event?.start ?? ""} readOnly={!editable} /></label>
        <label>End<input ref={endRef} className={input} name="end" required defaultValue={event?.end ?? ""} readOnly={!editable} /></label>
        <label>IANA timezone<input className={input} name="timezone" required defaultValue={event?.timezone ?? ""}
          placeholder={Intl.DateTimeFormat().resolvedOptions().timeZone} readOnly={!editable} /></label>
        <label>Meeting URL, if confirmed<input className={input} name="link" type="url" defaultValue={event?.meeting_link ?? source?.meeting_link ?? ""} readOnly={!editable} /></label>
        <label>Popup reminders in minutes, comma-separated<input className={input} name="reminders" defaultValue={event?.reminders.join(",") ?? ""} readOnly={!editable} /></label>
        {editable && <button type="submit" className={button} disabled={busy}>Save local event draft</button>}
      </form>
      {record && <div className="flex flex-wrap gap-2">
        {editable && <button className={button} type="button" disabled={busy || dirty || !grant?.connected}
          onClick={() => void act(() => makePreview("save"))}>Preview and check conflicts</button>}
        {editable && record.published && <button className={button} type="button" disabled={busy || !grant?.connected}
          onClick={() => void act(() => makePreview("cancel"))}>Preview Calendar cancellation</button>}
        {record.status === "uncertain" && <button className={button} type="button" disabled={busy || !grant?.connected}
          onClick={() => void act(() => change("reconcile"))}>Check outcome without repeating the change</button>}
        {record.status === "draft" && !record.published && <button className={button} type="button" disabled={busy}
          onClick={() => void act(() => change("discard"))}>Dismiss local draft</button>}
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          setBrief(await request<Brief>(`/interviews/brief/${record.application_id}`));
        })}>Open preparation brief</button>
      </div>}
      {preview && <div className="space-y-1 rounded-lg border p-3">
        <p>{preview.action === "cancel" ? "Cancel" : "Save"} {preview.event.title} on the primary calendar for {preview.calendar}.</p>
        <p>{local(preview.event.start, preview.event.timezone)} – {local(preview.event.end, preview.event.timezone)}</p>
        <p>Popup reminders · {preview.event.reminders.join(", ") || "None"}</p>
        {preview.event.meeting_link && <p className="break-all">{preview.event.meeting_link}</p>}
        <p>{preview.conflicts ? `${preview.conflicts} conflicts found` : "No blocking conflicts reported"}</p>
        <button className={button} type="button" disabled={busy || preview.conflicts > 0} onClick={() => void act(() => change("apply"))}>
          {preview.action === "cancel" ? "Authorize and cancel this event" : "Authorize and save this exact event"}</button>
      </div>}
      {brief && <article className="space-y-2 rounded-lg border p-3">
        <h4>{brief.role} · {brief.employer}</h4>
        {brief.industries.length > 0 && <p>{brief.industries.join(", ")}</p>}
        <p className="whitespace-pre-wrap">{brief.description}</p>
        {brief.evidence.map((fact, index) => <p key={fact.entry_id + index}>Confirmed evidence · {fact.text}</p>)}
        {brief.prompts.map((prompt) => <p key={prompt}>{prompt}</p>)}
      </article>}
    </>}
  </section>;
}
