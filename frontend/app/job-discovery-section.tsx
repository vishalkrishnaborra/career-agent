"use client";

import { useState } from "react";
import type { FormEvent } from "react";

const groups = {
  early_stage: "Early-stage startup", growth_stage: "Growth-stage company", mid_sized: "Mid-sized business",
  unicorn: "Unicorn", maang: "MAANG", enterprise: "Established enterprise", research: "Research organization",
  non_tech: "Non-tech employer", other: "Other",
};
const providers = { greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby" };
const statuses = {
  never: "Awaiting refresh", running: "Refreshing", complete: "Complete", unchanged: "Unchanged",
  partial: "Partial refresh", rate_limited: "Rate limited", unavailable: "Unavailable", restricted: "Access restricted",
  invalid: "Unexpected response", timeout: "Timed out", paused: "Paused",
};

type Source = {
  id: string; provider: keyof typeof providers; board: string; region: "global" | "eu";
  company: string; employer_group: keyof typeof groups; enabled: boolean; status: keyof typeof statuses;
  last_checked: string | null; next_allowed: string | null;
};
type Summary = {
  id: string; title: string | null; company: string | null; locations: string[];
  status: "open" | "expired" | "unknown"; last_seen: string; observation_count: number;
};
type Posting = {
  details: {
    title: string | null; company: string | null; locations: string[]; description: string | null;
    employment_type: string | null; workplace_type: string | null; eligibility: string | null;
    work_authorization: string | null; sponsorship: string | null; posting_date: string | null;
    deadline: string | null; application_url: string | null; posting_url: string | null;
    compensation: { summary: string | null; minimum: number | null; maximum: number | null; currency: string | null; interval: string | null } | null;
  };
  status: Summary["status"];
  observations: {
    reference: string; provider: keyof typeof providers | "manual"; last_seen: string; active: boolean;
    posting_url: string | null; application_url: string | null;
  }[];
};
type Refresh = { source: Source; received: number; added: number; updated: number; closed: number; skipped: number };
const PAGE_SIZE = 20;
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const displayDate = (value: string | null) => value ? new Date(value).toLocaleString() : "Unknown";
const providerName = (provider: Posting["observations"][number]["provider"]) => provider === "manual" ? "Manual import" : providers[provider];

function Listing({ job }: { job: Posting }) {
  const details = job.details;
  const pay = details.compensation;
  const amount = pay && [pay.minimum, pay.maximum].filter((value) => value !== null).join(" to ");
  const values = [
    ["Status", job.status], ["Location", details.locations.join(", ")],
    ["Employment type", details.employment_type], ["Workplace", details.workplace_type?.replaceAll("_", " ")],
    ["Compensation", pay?.summary || (amount ? [pay?.currency, amount, pay?.interval].filter(Boolean).join(" ") : null)],
    ["Eligibility", details.eligibility], ["Work authorization", details.work_authorization],
    ["Sponsorship", details.sponsorship?.replaceAll("_", " ")], ["Posted", displayDate(details.posting_date)],
    ["Application deadline", displayDate(details.deadline)],
  ];
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <h3 className="font-medium">{details.title ?? "Untitled listing"} · {details.company ?? "Unknown company"}</h3>
      <dl className="grid gap-2 md:grid-cols-2">
        {values.map(([label, value]) => <div key={label}><dt className="font-medium">{label}</dt><dd className="supporting-text">{value || "Unknown"}</dd></div>)}
      </dl>
      <p className="supporting-text whitespace-pre-wrap">{details.description || "No description provided."}</p>
      <div className="flex flex-wrap gap-4">
        {details.posting_url && <a className="underline" href={details.posting_url} target="_blank" rel="noreferrer">View original posting</a>}
        {details.application_url && details.application_url !== details.posting_url && <a className="underline" href={details.application_url} target="_blank" rel="noreferrer">Open application page</a>}
      </div>
      <ul className="supporting-text list-disc pl-5">
        {job.observations.map((item) => <li key={item.reference}>
          {providerName(item.provider)} · Last seen {displayDate(item.last_seen)}{!item.active && " · Removed from source"}
          {item.posting_url && <> · <a className="underline" href={item.posting_url} target="_blank" rel="noreferrer">Source posting</a></>}
        </li>)}
      </ul>
    </div>
  );
}

export default function JobDiscoverySection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [sources, setSources] = useState<Source[] | null>(null);
  const [listings, setListings] = useState<Summary[]>([]);
  const [selected, setSelected] = useState<Posting | null>(null);
  const [provider, setProvider] = useState<keyof typeof providers>("greenhouse");
  const [filter, setFilter] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function request<T>(path = "", method = "GET", body?: object): Promise<T> {
    const response = await fetch(`${backendUrl}/api/jobs${path}`, {
      method, cache: "no-store",
      headers: { Authorization: `Bearer ${token.trim()}`, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(typeof error.detail === "string" ? error.detail : "The discovery request failed.");
    }
    return response.json();
  }

  async function browse(nextFilter = filter, nextOffset = offset) {
    const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(nextOffset) });
    if (nextFilter) query.set("status", nextFilter);
    setListings(await request<Summary[]>(`?${query}`));
    setFilter(nextFilter);
    setOffset(nextOffset);
    setSelected(null);
  }

  async function refresh() {
    const entries = await request<Source[]>("/sources");
    await browse();
    setSources(entries);
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try {
      await action();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "The discovery request failed.");
    } finally {
      setBusy(false);
    }
  }

  function addSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    void run(async () => {
      await request("/sources", "POST", {
        provider, board: fields.get("board"), company: fields.get("company"),
        employer_group: fields.get("employer_group"), region: fields.get("region") ?? "global",
        permission_confirmed: fields.has("permission"),
      });
      setSources(await request<Source[]>("/sources"));
      form.reset();
      setProvider("greenhouse");
      setMessage("Job source added.");
    });
  }

  function importJob(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const payload = Object.fromEntries(
      [...fields].map(([key, value]) => [key, String(value).trim()]).filter(([, value]) => value),
    );
    void run(async () => {
      const job = await request<Posting>("/manual", "POST", payload);
      await browse("", 0);
      setSelected(job);
      form.reset();
      setMessage("Listing saved.");
    });
  }

  return (
    <section id="job-discovery" aria-labelledby="job-discovery-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      <h2 id="job-discovery-title" className="text-2xl font-medium">Job discovery</h2>
      {sources === null ? (
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); void run(refresh); }}>
          <label className="profile-field block max-w-lg">
            Local profile token
            <input autoComplete="off" className={input} disabled={busy} onChange={(event) => setToken(event.target.value)} required type="password" value={token} />
          </label>
          <button className={button} disabled={busy} type="submit">Open job discovery</button>
        </form>
      ) : (
        <div className="mt-4 space-y-5">
          <details>
            <summary className="font-medium">Add a job source</summary>
            <form className="mt-3 space-y-3" onSubmit={addSource}>
              <fieldset className="space-y-3" disabled={busy}>
                <legend className="sr-only">Public board settings</legend>
                <div className="grid gap-3 md:grid-cols-2">
                  <label>Provider<select className={input} value={provider} onChange={(event) => setProvider(event.target.value as keyof typeof providers)}>
                    {Object.entries(providers).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                  <label>Board name<input className={input} name="board" required maxLength={80} /></label>
                  <label>Company<input className={input} name="company" required maxLength={240} /></label>
                  <label>Employer group<select className={input} name="employer_group" defaultValue="other">
                    {Object.entries(groups).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                  {provider === "lever" && <label>Lever region<select className={input} name="region"><option value="global">Global</option><option value="eu">EU</option></select></label>}
                </div>
                <label className="profile-check"><input className="profile-checkbox" name="permission" type="checkbox" required />I’ve checked that this public board permits my use.</label>
                <button className={button} type="submit">Add source</button>
              </fieldset>
            </form>
          </details>

          <div className="space-y-2">
            <h3 className="font-medium">Sources</h3>
            {sources.length === 0 && <p className="supporting-text">Add a permitted public board to discover jobs.</p>}
            {sources.map((source) => (
              <article className="space-y-2 rounded-lg border p-3" key={source.id}>
                <p className="font-medium">{source.company} · {providers[source.provider]} · {source.board}{source.region === "eu" && " · EU"}</p>
                <p className="supporting-text">{groups[source.employer_group]} · {source.enabled ? statuses[source.status] : "Disabled"} · Last checked {displayDate(source.last_checked)}</p>
                {source.next_allowed && new Date(source.next_allowed).getTime() > Date.now() && <p className="supporting-text">Next refresh after {displayDate(source.next_allowed)}</p>}
                <div className="flex flex-wrap gap-2">
                  <button className={button} disabled={busy || !source.enabled} onClick={() => void run(async () => {
                    const result = await request<Refresh>(`/sources/${source.id}/refresh`, "POST");
                    setSources((current) => current?.map((item) => item.id === source.id ? result.source : item) ?? []);
                    await browse(filter, 0);
                    setMessage(`${statuses[result.source.status]} · Added ${result.added}, updated ${result.updated}, removed from source ${result.closed}, unreadable ${result.skipped}.`);
                  })} type="button">Refresh board</button>
                  <button className={button} disabled={busy} onClick={() => void run(async () => {
                    const updated = await request<Source>(`/sources/${source.id}`, "PATCH", { enabled: !source.enabled });
                    setSources((current) => current?.map((item) => item.id === source.id ? updated : item) ?? []);
                  })} type="button">{source.enabled ? "Disable source" : "Enable source"}</button>
                </div>
              </article>
            ))}
          </div>

          <details className="border-t pt-4">
            <summary className="font-medium">Import a listing manually</summary>
            <form className="mt-3 space-y-3" onSubmit={importJob}>
              <fieldset className="space-y-3" disabled={busy}>
                <legend className="sr-only">Manual listing details</legend>
                <p className="supporting-text">Paste a public HTTPS job link or description. FRIDAY saves the text and link locally.</p>
                <div className="grid gap-3 md:grid-cols-2">
                  <label>Job link<input className={input} name="posting_url" type="url" maxLength={2048} /></label>
                  <label>Title<input className={input} name="title" maxLength={240} /></label>
                  <label>Company<input className={input} name="company" maxLength={240} /></label>
                  <label>Application deadline<input className={input} name="deadline" type="date" /></label>
                </div>
                <label className="block">Description<textarea className={input} name="description" maxLength={24000} rows={4} /></label>
                <button className={button} type="submit">Save listing</button>
              </fieldset>
            </form>
          </details>

          <div className="space-y-3 border-t pt-4">
            <h3 className="font-medium">Discovered jobs</h3>
            <label>Status
              <select className="profile-input ml-2 rounded-lg border p-2" disabled={busy} value={filter} onChange={(event) => {
                const next = event.target.value;
                void run(() => browse(next, 0));
              }}>
                <option value="">All listings</option><option value="open">Open</option><option value="unknown">Unknown</option><option value="expired">Expired</option>
              </select>
            </label>
            {listings.length === 0 && <p className="supporting-text">No listings on this page.</p>}
            <ul className="divide-y">
              {listings.map((job) => <li className="py-2" key={job.id}>
                <button className="text-left font-medium underline" disabled={busy} onClick={() => void run(async () => { setSelected(await request<Posting>(`/${job.id}`)); })} type="button">
                  {job.title ?? "Untitled listing"} · {job.company ?? "Unknown company"}
                </button>
                <p className="supporting-text capitalize">{job.status} · {job.locations.join(", ") || "Location unknown"}</p>
              </li>)}
            </ul>
            <div className="flex gap-2">
              <button className={button} disabled={busy || offset === 0} onClick={() => void run(() => browse(filter, Math.max(0, offset - PAGE_SIZE)))} type="button">Previous jobs</button>
              <button className={button} disabled={busy || listings.length < PAGE_SIZE} onClick={() => void run(() => browse(filter, offset + PAGE_SIZE))} type="button">Next jobs</button>
            </div>
            {selected && <Listing job={selected} />}
            <button className={button} disabled={busy} type="button" onClick={() => {
              setToken(""); setSources(null); setListings([]); setSelected(null); setMessage(""); setFilter(""); setOffset(0);
            }}>Lock job discovery</button>
          </div>
        </div>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
