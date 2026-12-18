"use client";

import { apiFetch, useHostedWorkspace } from "./session";

import { useEffect, useState } from "react";

type App = { id: string; title: string | null; company: string | null };
type RecordSummary = { id: string; version: number; kind: string; status: string; updated: string };
type Draft = RecordSummary & {
  application_id: string; channel: "gmail" | "linkedin"; recipient: string; subject: string; body: string;
  fact: string | null; versions: { version: number; created: string; subject: string; body: string }[];
};
type Sender = { configured: boolean; granted: boolean; connected: boolean; sender: string | null };
type History = { conversation: { interval_days: number; closed: boolean; due_at: string | null;
  snoozed_until: string | null; reason: string | null; reminder_due: boolean }; items: RecordSummary[] };
type Queue = { drafts: number; due: number; reminders: App[]; pending: { id: string; application_id: string; status: string }[] };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block w-full rounded-lg border p-2";
const name = (app?: App | null) => app ? [app.title, app.company].filter(Boolean).join(" · ") : "Application";

export default function OutreachPanel({ applications, selected, requested, followUps }: {
  followUps: boolean;
  applications: App[]; selected: App | null; requested?: { id: string; application?: string } | null;
}) {
  const hosted = useHostedWorkspace();
  const [sender, setSender] = useState<Sender | null>(null);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [history, setHistory] = useState<History | null>(null);
  const [appId, setAppId] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [oauth, setOauth] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (requested?.application) {
      const { application, id } = requested;
      void act(() => open(application, id));
    }
  }, [requested]);

  async function request<T>(path: string, method = "GET", data?: object): Promise<T> {
    const response = await apiFetch("/api/communications" + path, {
      method, cache: "no-store", headers: {
        ...(data && { "Content-Type": "application/json" }) }, body: data && JSON.stringify(data),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Communication request failed.");
    return payload;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Communication request failed."); }
    finally { setBusy(false); }
  }

  async function refresh(id = appId) {
    const [sending, reminders, messages] = await Promise.all([
      request<Sender>("/gmail/send"), request<Queue>("/outreach"),
      id ? request<History>("/outreach/application/" + id) : Promise.resolve(null),
    ]);
    setSender(sending); setQueue(reminders); setHistory(messages);
    if (sending.connected) setOauth("");
  }

  function show(next: Draft | null) {
    setDraft(next); setSubject(next?.subject ?? ""); setBody(next?.body ?? "");
  }

  async function open(id: string, message?: string) {
    await refresh(id);
    setAppId(id);
    show(message ? await request<Draft>("/outreach/" + message) : null);
  }

  async function change(action: string, data: object = {}) {
    if (!draft) return;
    show(await request<Draft>("/outreach/" + draft.id + action, action ? "POST" : "PUT",
      { expected_version: draft.version, ...data }));
    await refresh();
  }

  const dirty = draft && (subject !== draft.subject || body !== draft.body);
  const editable = draft && ["draft", "approved"].includes(draft.status);
  const scopes = [...new Map([...applications, ...(selected ? [selected] : []), ...(queue?.reminders ?? [])]
    .map((app) => [app.id, app])).values()];

  return <section id="recruiter-outreach" aria-label="Recruiter outreach" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-medium">{followUps ? "Follow-up reminders" : "Recruiter outreach"}</h3>
    <button className={button} type="button" disabled={busy}
      onClick={() => void act(() => !appId && selected ? open(selected.id) : refresh())}>
      {queue ? "Refresh " + (followUps ? "follow-ups" : "outreach") : "Open " + (followUps ? "follow-ups" : "outreach")}
    </button>
    {notice && <p role="status">{notice}</p>}
    {sender && <details hidden={followUps} className="space-y-2">
      <summary>Separate Gmail send permission {sender.sender ? ` · ${sender.sender}` : ""}</summary>
      <p className="text-sm">Connect read-only Gmail first. Sending uses a distinct Google OAuth client and the same mailbox.</p>
      {hosted && <p>Manage Gmail sending authorization in local FRIDAY.</p>}
      {!sender.granted && !hosted && <form className="space-y-2" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const fields = new FormData(form);
        form.reset();
        void act(async () => {
          setSender(await request<Sender>("/gmail/send", "PUT", { client_id: fields.get("id"), client_secret: fields.get("secret") }));
          setOauth("");
        });
      }}>
        <label>Send client ID<input className={input} name="id" required maxLength={255} /></label>
        <label>Send client secret<input className={input} name="secret" required type="password" autoComplete="off" maxLength={255} /></label>
        <button type="submit" className={button} disabled={busy}>Save sending client</button>
      </form>}
      {sender.configured && !sender.granted && !hosted && <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
        const response = await request<{ url: string }>("/gmail/send/authorize", "POST");
        const url = new URL(response.url);
        if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/v2/auth") throw new Error("Unexpected authorization destination.");
        setOauth(url.href);
      })}>Prepare sending consent</button>}
      {oauth && <p><a className="underline" href={oauth} target="_blank" rel="noopener noreferrer">Authorize Gmail sending in Google</a></p>}
      {sender.granted && !hosted && <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
        setSender(await request<Sender>("/gmail/send", "DELETE"));
      })}>Disconnect sending locally</button>}
    </details>}
    {queue && <>
      <p>{queue.due} follow-ups due · {queue.drafts} drafts for review or sending</p>
      <div className="flex flex-wrap gap-2">
        {queue.reminders.map((app) => <button type="button" className={button} key={app.id} disabled={busy}
          onClick={() => void act(() => open(app.id))}>Follow-up due · {name(app)}</button>)}
        {!followUps && queue.pending.map((item) => <button type="button" className={button} key={item.id} disabled={busy}
          onClick={() => void act(() => open(item.application_id, item.id))}>
          {item.status === "approved" ? "Approved draft" : "Review draft"} · {name(scopes.find((app) => app.id === item.application_id))}
        </button>)}
      </div>
      <label>Application<select className={input} value={appId} disabled={busy} onChange={(event) => {
        const id = event.target.value;
        if (id) void act(() => open(id));
        else { setAppId(""); setHistory(null); show(null); }
      }}>
        <option value="">Choose an application</option>
        {appId && !scopes.some((item) => item.id === appId) && <option value={appId}>Current outreach application</option>}
        {scopes.map((app) => <option value={app.id} key={app.id}>{name(app)}</option>)}
      </select></label>
    </>}
    {history && <>
      {history.conversation.reason && <p>Follow-ups paused · {history.conversation.reason}</p>}
      {history.conversation.due_at && <p>Next follow-up · {new Date(history.conversation.due_at).toLocaleString()}</p>}
      <details>
        <summary>Follow-up settings</summary>
        <form key={appId + JSON.stringify(history.conversation)} className="space-y-2" onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          void act(async () => {
            await request("/outreach/application/" + appId, "PUT", {
              interval_days: Number(fields.get("interval")), closed: fields.has("closed"), snooze_days: Number(fields.get("snooze")),
            });
            await refresh();
          });
        }}>
          <label>Days between contacts<input className={input} type="number" min={1} max={90} name="interval" required defaultValue={history.conversation.interval_days} /></label>
          <label>Snooze for days<input className={input} type="number" min={0} max={90} name="snooze" defaultValue={0} /></label>
          {history.conversation.snoozed_until && <p>Currently snoozed until {new Date(history.conversation.snoozed_until).toLocaleString()}</p>}
          <label className="flex gap-2"><input type="checkbox" name="closed" defaultChecked={history.conversation.closed} />Conversation closed</label>
          <button className={button} type="submit" disabled={busy}>Save follow-up settings</button>
        </form>
      </details>
      {!history.conversation.reason && <form hidden={followUps} className="space-y-2" key={appId} onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        void act(async () => {
          show(await request<Draft>("/outreach", "POST", {
            application_id: appId, channel: fields.get("channel"), kind: fields.get("kind"),
            recipient: fields.get("recipient"), name: fields.get("contact"),
          }));
          await refresh();
        });
      }}>
        <label>Channel<select className={input} name="channel"><option value="gmail">Gmail</option><option value="linkedin">LinkedIn (manual)</option></select></label>
        <label>Message type<select className={input} name="kind"><option value="outreach">Initial outreach</option>
          <option value="follow_up" disabled={!history.conversation.reminder_due}>Follow-up</option></select></label>
        <label>Confirmed recipient email or LinkedIn contact<input className={input} name="recipient" required maxLength={254} /></label>
        <label>Confirmed recruiter name, if known<input className={input} name="contact" maxLength={100} /></label>
        <button className={button} type="submit" disabled={busy}>Generate draft</button>
      </form>}
      <details>
        <summary>Communication history · {history.items.length}</summary>
        {history.items.map((item) => <p key={item.id}><button className="underline" type="button" disabled={busy}
          onClick={() => void act(async () => show(await request<Draft>("/outreach/" + item.id)))}>
          {item.kind.replaceAll("_", " ")} · {item.status.replaceAll("_", " ")} · {new Date(item.updated).toLocaleString()}
        </button></p>)}
      </details>
    </>}
    {draft && <section hidden={followUps} className="space-y-2 border-t pt-3" aria-label="Outreach message preview">
      <h4 className="font-medium">Message revision {draft.version} · {draft.status.replaceAll("_", " ")}</h4>
      <p className="break-words">Recipient · {draft.recipient}</p>
      {draft.channel === "gmail" && sender?.sender && <p>Gmail sender · {sender.sender}</p>}
      {draft.fact && <p>Confirmed professional evidence · {draft.fact}</p>}
      <label>Subject<input className={input} value={subject} maxLength={200} readOnly={!editable} onChange={(event) => setSubject(event.target.value)} /></label>
      <label>Message<textarea className={input} value={body} rows={8} maxLength={3000} readOnly={!editable} onChange={(event) => setBody(event.target.value)} /></label>
      <div className="flex flex-wrap gap-2">
        {editable && <>
          <button className={button} type="button" disabled={busy || !dirty || !subject.trim() || !body.trim()}
            onClick={() => void act(() => change("", { subject, body }))}>Save revision</button>
          <button className={button} type="button" disabled={busy || !!dirty || draft.status === "approved" || (draft.channel === "gmail" && !sender?.sender)}
            onClick={() => void act(() => change("/approve", { confirmed: true, sender: draft.channel === "gmail" ? sender?.sender : null }))}>Approve exact message</button>
          <button className={button} type="button" disabled={busy} onClick={() => void act(() => change("/discard"))}>Discard draft</button>
        </>}
        {draft.status === "approved" && draft.channel === "gmail" && <button className={button} type="button"
          disabled={busy || !!dirty || !sender?.connected} onClick={() => void act(() => change("/send"))}>Send approved Gmail message</button>}
        {draft.status === "approved" && draft.channel === "linkedin" && <>
          <button className={button} type="button" disabled={busy || !!dirty} onClick={() => void act(async () => {
            await navigator.clipboard.writeText(draft.body); setNotice("Approved text copied. Send it manually on LinkedIn.");
          })}>Copy approved LinkedIn message</button>
          <button className={button} type="button" disabled={busy || !!dirty} onClick={() => void act(() => change("/manual-sent", { confirmed: true }))}>Record that I sent it</button>
        </>}
        {draft.status === "uncertain" && <button className={button} type="button" disabled={busy}
          onClick={() => void act(() => change("/reconcile"))}>Check Gmail Sent without resending</button>}
      </div>
      {draft.status === "sent" && <p>Gmail accepted this message. Recipient delivery is unverified.</p>}
      <details><summary>Version history</summary>
        {draft.versions.map((revision) => <details key={revision.version}>
          <summary>Revision {revision.version} · {new Date(revision.created).toLocaleString()}</summary>
          <p className="break-words">{revision.subject}</p><p className="whitespace-pre-wrap break-words">{revision.body}</p>
        </details>)}
      </details>
    </section>}
  </section>;
}
