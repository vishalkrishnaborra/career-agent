"use client";

import { apiFetch, useHostedWorkspace } from "./session";

import { useState } from "react";

type Application = { id: string; title: string | null; company: string | null };
type Status = { configured: boolean; connected: boolean; syncing: boolean; audit: { at: string; event: string; count: number }[] };
type Mail = {
  id: string; subject: string; kind: string; decision: string; received: string; action: string | null;
  application_id: string | null; candidates: string[];
  dates: { value: string; kind: string; timezone_confirmed: boolean }[];
};
type Queue = { items: Mail[]; more: boolean };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block w-full rounded-lg border p-2";

export default function RecruitmentPanel({ applications, onReview }: {
  applications: Application[]; onReview: () => Promise<void>;
}) {
  const hosted = useHostedWorkspace();
  const [status, setStatus] = useState<Status | null>(null);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [offset, setOffset] = useState(0);
  const [authorize, setAuthorize] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function request<T>(path: string, method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api/communications" + path, {
      method, cache: "no-store", headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
      }, body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The Gmail request failed.");
    return data;
  }

  async function load(page = 0) {
    const [connection, items] = await Promise.all([
      request<Status>("/gmail"), request<Queue>(`/review?offset=${page}`),
    ]);
    setStatus(connection);
    setQueue(items);
    setOffset(page);
    if (connection.connected) setAuthorize("");
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "The Gmail request failed."); }
    finally { setBusy(false); }
  }

  async function review(id: string, applicationId: string | null) {
    await request("/review/" + id, "PUT", { application_id: applicationId });
    await Promise.all([load(), onReview()]);
  }

  return <section id="recruitment-email" aria-label="Recruitment email" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-medium">Recruitment email</h3>
    <div className="flex flex-wrap gap-2">
      <button type="button" className={button} disabled={busy} onClick={() => void act(() => load())}>
        {status ? "Refresh Gmail status" : "Open Gmail settings and review"}
      </button>
      {status?.connected && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
        const result = await request<{ processed: number; recruitment: number; more: boolean }>("/gmail/sync", "POST");
        await Promise.all([load(), onReview()]);
        setMessage(`Checked ${result.processed} messages and found ${result.recruitment} recruitment updates.` +
          (result.more ? " Synchronize again to continue." : ""));
      })}>Synchronize Gmail</button>}
      {status?.connected && !hosted && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
        await request("/gmail", "DELETE");
        setAuthorize("");
        await load();
      })}>Disconnect Gmail locally</button>}
    </div>
    {status && <p className="text-sm">{status.connected ? "Connected with read-only access." : "Gmail is disconnected."}</p>}
    {hosted && <p className="text-sm">Manage Gmail authorization in local FRIDAY.</p>}
    {status && !status.connected && !hosted && <details>
      <summary>Configure Google OAuth client</summary>
      <form className="mt-2 space-y-2" onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const fields = new FormData(form);
        form.reset();
        void act(async () => {
          setStatus(await request<Status>("/gmail", "PUT", { client_id: fields.get("clientId"), client_secret: fields.get("clientSecret") }));
          setAuthorize("");
        });
      }}>
        <label className="block">OAuth client ID<input className={input} name="clientId" maxLength={255} required /></label>
        <label className="block">OAuth client secret<input className={input} name="clientSecret" type="password" autoComplete="off" maxLength={255} required /></label>
        <button type="submit" className={button} disabled={busy}>Save OAuth client</button>
      </form>
    </details>}
    {status?.configured && !status.connected && !hosted && <button type="button" className={button} disabled={busy} onClick={() => void act(async () => {
      const result = await request<{ url: string }>("/gmail/authorize", "POST");
      const url = new URL(result.url);
      if (url.origin !== "https://accounts.google.com" || url.pathname !== "/o/oauth2/v2/auth") throw new Error("Unexpected authorization destination.");
      setAuthorize(url.href);
    })}>Prepare Google authorization</button>}
    {authorize && <p><a className="underline" href={authorize} target="_blank" rel="noopener noreferrer">Continue to Google</a></p>}
    {message && <p role="status">{message}</p>}
    {queue && <div className="space-y-2">
      <h4 className="font-medium">Recruitment review</h4>
      {queue.items.length === 0 && <p>No recruitment messages to review.</p>}
      {queue.items.map((item) => <article className="space-y-1 rounded-lg border p-3" key={item.id}>
        <p className="break-words" dir="auto">{item.subject || "Email without a subject"}</p>
        <p className="text-sm">{item.kind} · {item.decision} · {new Date(item.received).toLocaleString()}</p>
        {item.action && <p>{item.action}</p>}
        {item.dates.map((date) => <p className="text-sm" key={date.value}>
          {date.kind} · {date.value}{!date.timezone_confirmed && " · Verify time and timezone"}
        </p>)}
        {item.decision === "pending" && <form className="flex flex-wrap gap-2" onSubmit={(event) => {
          event.preventDefault();
          const id = new FormData(event.currentTarget).get("application");
          if (typeof id === "string" && id) void act(() => review(item.id, id));
        }}>
          <label>Match to application<select className={input} name="application" required
            defaultValue={item.candidates.length === 1 && applications.some((app) => app.id === item.candidates[0]) ? item.candidates[0] : ""}>
            <option value="">Choose an application</option>
            {applications.map((app) => <option key={app.id} value={app.id}>
              {app.title || "Untitled role"} · {app.company || "Unknown employer"}{item.candidates.includes(app.id) ? " (suggested)" : ""}
            </option>)}
          </select></label>
          <button type="submit" className={button} disabled={busy}>Confirm match</button>
          <button type="button" className={button} disabled={busy} onClick={() => void act(() => review(item.id, null))}>Dismiss</button>
        </form>}
      </article>)}
      {offset > 0 && <button type="button" className={button} disabled={busy} onClick={() => void act(() => load(offset - 20))}>Previous email page</button>}
      {queue.more && <button type="button" className={button} disabled={busy} onClick={() => void act(() => load(offset + 20))}>Next email page</button>}
    </div>}
    {status?.audit.length ? <details>
      <summary>Gmail activity</summary>
      <ul>{status.audit.map((event, index) => <li className="text-sm" key={index}>
        {new Date(event.at).toLocaleString()} · {event.event.replaceAll("_", " ")}
        {event.count > 0 ? ` · ${event.count} updates` : ""}
      </li>)}</ul>
    </details> : null}
  </section>;
}
