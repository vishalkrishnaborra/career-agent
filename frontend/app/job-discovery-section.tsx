"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import JobMatchingPanel from "./job-matching-panel";

const groups = {
  early_stage: "Early-stage startup", growth_stage: "Growth-stage company", mid_sized: "Mid-sized business",
  unicorn: "Unicorn", maang: "MAANG", enterprise: "Established enterprise", research: "Research organization",
  non_tech: "Non-tech employer", semiconductor: "Semiconductor", aerospace: "Aerospace", other: "Other",
};
const providers = {
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", smartrecruiters: "SmartRecruiters",
  github: "GitHub internships", career_rss: "Employer RSS",
};
const platforms = {
  linkedin: ["LinkedIn", "https://www.linkedin.com/jobs/"], indeed: ["Indeed", "https://www.indeed.com/"],
  glassdoor: ["Glassdoor", "https://www.glassdoor.com/Job/"], wellfound: ["Wellfound", "https://wellfound.com/jobs"],
  handshake: ["Handshake", "https://joinhandshake.com/"], naukri: ["Naukri", "https://www.naukri.com/"],
};
const manualLabels: Record<string, string> = {
  ...Object.fromEntries(Object.entries(platforms).map(([key, [label]]) => [key, label])),
  career_page: "Employer careers page", github: "GitHub", other: "Other platform",
};
const statuses = {
  never: "Awaiting refresh", running: "Refreshing", complete: "Complete", unchanged: "Unchanged",
  partial: "Partial refresh", rate_limited: "Rate limited", unavailable: "Unavailable", restricted: "Access restricted",
  invalid: "Unexpected response", timeout: "Timed out", paused: "Paused",
};

type Board = { provider: keyof typeof providers; board: string; region: "global" | "eu" };
type Employer = {
  id: string; name: string; career_url: string; industries: string[]; markets: string[];
  categories: (keyof typeof groups)[]; boards: Board[]; enabled: boolean;
};
type Source = Board & {
  id: string;
  company: string; employer_group: keyof typeof groups; enabled: boolean; status: keyof typeof statuses;
  last_checked: string | null; last_complete: string | null; next_allowed: string | null; message: string | null;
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
    reference: string; provider: keyof typeof providers | "manual"; source_id: string; last_seen: string; active: boolean;
    posting_url: string | null; application_url: string | null;
  }[];
};
type Refresh = { source: Source; received: number; added: number; updated: number; closed: number; skipped: number };
const PAGE_SIZE = 20;
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const displayDate = (value: string | null) => value ? new Date(value).toLocaleString() : "Unknown";
const providerName = ({ provider, source_id }: Posting["observations"][number]) =>
  provider === "manual" ? manualLabels[source_id.split(":")[1]] || "Manual import" : providers[provider];
const matchesText = (query: string, ...values: string[]) => values.join(" ").toLowerCase().includes(query.trim().toLowerCase());
const sameBoard = (left: Board, right: Board) =>
  left.provider === right.provider && left.region === right.region && left.board.toLowerCase() === right.board.toLowerCase();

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
          {providerName(item)} · Last seen {displayDate(item.last_seen)}{!item.active && " · Removed from source"}
          {item.posting_url && <> · <a className="underline" href={item.posting_url} target="_blank" rel="noreferrer">Source posting</a></>}
        </li>)}
      </ul>
    </div>
  );
}

export default function JobDiscoverySection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [sources, setSources] = useState<Source[] | null>(null);
  const [employers, setEmployers] = useState<Employer[]>([]);
  const [employerQuery, setEmployerQuery] = useState("");
  const [market, setMarket] = useState("");
  const [category, setCategory] = useState("");
  const [employerState, setEmployerState] = useState("");
  const [sourceQuery, setSourceQuery] = useState("");
  const [sourceProvider, setSourceProvider] = useState("");
  const [sourceState, setSourceState] = useState("");
  const [sourceDraft, setSourceDraft] = useState<(Board & { company: string; group: keyof typeof groups }) | null>(null);
  const [manualPlatform, setManualPlatform] = useState("");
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

  async function startReview(jobId: string, requestId: string) {
    const response = await fetch(`${backendUrl}/api/workflows`, {
      method: "POST", cache: "no-store",
      headers: { Authorization: `Bearer ${token.trim()}`, "Content-Type": "application/json" },
      body: JSON.stringify({ objective: "job_semantics", job_id: jobId, model_provider: "ollama", request_id: requestId }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "The review could not be started.");
    return result.id as string;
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
    const [entries, directory] = await Promise.all([request<Source[]>("/sources"), request<Employer[]>("/employers")]);
    await browse();
    setEmployers(directory);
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
      setSourceDraft(null);
      setProvider("greenhouse");
      setMessage("Job source added.");
    });
  }

  function addEmployer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const list = (name: string) => String(fields.get(name)).split(",").map((value) => value.trim()).filter(Boolean);
    void run(async () => {
      const employer = await request<Employer>("/employers", "POST", {
        name: fields.get("name"), career_url: fields.get("career_url"), industries: list("industries"),
        markets: list("markets"), categories: fields.getAll("categories"),
      });
      setEmployers((current) => [...current, employer].sort((left, right) => left.name.localeCompare(right.name)));
      form.reset();
      setMessage("Employer added.");
    });
  }

  function prepareSource(board: Board, company: string, group: keyof typeof groups = "other") {
    setProvider(board.provider);
    setSourceDraft({ ...board, company, group });
    requestAnimationFrame(() => {
      const details = document.querySelector<HTMLDetailsElement>("#add-job-source");
      if (details) {
        details.open = true;
        details.scrollIntoView({ block: "nearest" });
      }
    });
  }

  const visibleEmployers = employers.filter((employer) =>
    matchesText(employerQuery, employer.name, ...employer.industries, ...employer.markets, ...employer.categories.map((key) => groups[key]))
    && (!market || employer.markets.includes(market))
    && (!category || employer.categories.some((item) => item === category))
    && (!employerState || employer.enabled === (employerState === "enabled")));
  const visibleSources = sources?.filter((source) =>
    matchesText(sourceQuery, source.company, source.board, providers[source.provider])
    && (!sourceProvider || source.provider === sourceProvider)
    && (!sourceState || (sourceState === "disabled" ? !source.enabled : sourceState === "enabled" ? source.enabled : source.status === sourceState)));

  function importJob(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const payload: Record<string, unknown> = {};
    const requirements: Record<string, unknown> = {};
    for (const [field, raw] of fields) {
      const value = String(raw).trim();
      if (!value) continue;
      if (field === "locations") {
        payload.locations = value.split(";").map((location) => location.trim()).filter(Boolean);
      } else if (!field.startsWith("requirement_")) {
        payload[field] = value;
      } else {
        const name = field.slice("requirement_".length);
        if (["required_skills", "preferred_skills", "countries"].includes(name)) {
          requirements[name] = value.split(",").map((item) => item.trim()).filter(Boolean);
        } else if (["minimum_years", "graduation_from", "graduation_through"].includes(name)) {
          requirements[name] = Number(value);
        } else if (name === "student_required" || name === "authorization_required") {
          requirements[name] = value === "yes";
        } else {
          requirements[name] = value;
        }
      }
    }
    if (Object.keys(requirements).length) payload.requirements = requirements;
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
            <summary className="font-medium">Employer directory ({employers.length})</summary>
            <div className="mt-3 grid gap-3 md:grid-cols-4">
              <label>Search employers<input className={input} value={employerQuery} onChange={(event) => setEmployerQuery(event.target.value)} /></label>
              <label>Market<select className={input} value={market} onChange={(event) => setMarket(event.target.value)}>
                <option value="">All markets</option>
                {[...new Set(employers.flatMap((employer) => employer.markets))].sort().map((value) => <option key={value}>{value}</option>)}
              </select></label>
              <label>Category<select className={input} value={category} onChange={(event) => setCategory(event.target.value)}>
                <option value="">All categories</option>
                {Object.entries(groups).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
              </select></label>
              <label>Status<select className={input} value={employerState} onChange={(event) => setEmployerState(event.target.value)}>
                <option value="">Any status</option><option value="enabled">Enabled</option><option value="disabled">Disabled</option>
              </select></label>
            </div>
            <div className="mt-3 grid gap-2 md:grid-cols-2">
              {visibleEmployers.length === 0 && <p className="supporting-text">No employers match your filters.</p>}
              {visibleEmployers.map((employer) => <article className="space-y-2 rounded-lg border p-3" key={employer.id}>
                <h3 className="font-medium">{employer.name}</h3>
                <p className="supporting-text">{[...employer.industries, ...employer.categories.map((key) => groups[key])].join(" · ")}</p>
                <p className="supporting-text">{employer.markets.join(", ")}</p>
                <div className="flex flex-wrap items-center gap-2">
                  {employer.enabled && <a className="underline" href={employer.career_url} target="_blank" rel="noreferrer">Open careers page</a>}
                  {employer.boards.map((board) => {
                    const configured = sources.some((source) => sameBoard(source, board));
                    return <button key={`${board.provider}/${board.region}/${board.board}`} className={button}
                      disabled={busy || configured || !employer.enabled}
                      onClick={() => prepareSource(board, employer.name, employer.categories[0])} type="button">
                      {configured ? `${providers[board.provider]} configured` : `Set up ${providers[board.provider]}`}
                    </button>;
                  })}
                  <button className={button} disabled={busy} onClick={() => void run(async () => {
                    const updated = await request<Employer>(`/employers/${employer.id}`, "PATCH", { enabled: !employer.enabled });
                    setEmployers((current) => current.map((item) => item.id === updated.id ? updated : item));
                  })} type="button">{employer.enabled ? "Disable employer" : "Enable employer"}</button>
                </div>
              </article>)}
            </div>
            <details className="mt-4">
              <summary className="font-medium">Add an employer</summary>
              <form className="mt-3 space-y-3" onSubmit={addEmployer}>
                <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
                  <legend className="sr-only">Employer details</legend>
                  <label>Company<input className={input} name="name" required maxLength={240} /></label>
                  <label>Careers page<input className={input} name="career_url" type="url" required maxLength={2048} /></label>
                  <label>Industries (comma separated)<input className={input} name="industries" required /></label>
                  <label>Markets (comma separated)<input className={input} name="markets" required /></label>
                  <label>Categories<select className={input} name="categories" multiple required defaultValue={["other"]}>
                    {Object.entries(groups).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                </fieldset>
                <button className={button} disabled={busy} type="submit">Save employer</button>
              </form>
            </details>
          </details>

          <details>
            <summary className="font-medium">GitHub internship repositories</summary>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <a className="underline" target="_blank" rel="noreferrer" href="https://github.com/vanshb03/Summer2027-Internships">Vansh’s internship list</a>
              <button className={button} disabled={busy || sources.some((source) => source.provider === "github" && source.board.toLowerCase() === "vanshb03/summer2027-internships/dev")}
                onClick={() => prepareSource({ provider: "github", board: "vanshb03/Summer2027-Internships/dev", region: "global" }, "Vansh’s internship list")} type="button">Set up GitHub refresh</button>
              <a className="underline" target="_blank" rel="noreferrer" href="https://github.com/SimplifyJobs/Summer2027-Internships">SimplifyJobs internship list</a>
            </div>
            <p className="supporting-text mt-2">Review SimplifyJobs in your browser. Configure automated reads only if you have explicit permission for that repository.</p>
          </details>

          <details id="add-job-source">
            <summary className="font-medium">Add a job source</summary>
            <form key={sourceDraft ? JSON.stringify(sourceDraft) : "new"} className="mt-3 space-y-3" onSubmit={addSource}>
              <fieldset className="space-y-3" disabled={busy}>
                <legend className="sr-only">Public board settings</legend>
                <div className="grid gap-3 md:grid-cols-2">
                  <label>Provider<select className={input} value={provider} onChange={(event) => setProvider(event.target.value as keyof typeof providers)}>
                    {Object.entries(providers).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                  <label>{provider === "github" ? "Owner/repository/ref" : "Board identifier"}<input className={input} name="board" defaultValue={sourceDraft?.board} required maxLength={provider === "github" ? 242 : 80} /></label>
                  <label>{provider === "github" ? "Source name" : "Company"}<input className={input} name="company" defaultValue={sourceDraft?.company} required maxLength={240} /></label>
                  <label>Employer group<select className={input} name="employer_group" defaultValue={sourceDraft?.group ?? "other"}>
                    {Object.entries(groups).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                  {provider === "lever" && <label>Lever region<select className={input} name="region" defaultValue={sourceDraft?.region ?? "global"}><option value="global">Global</option><option value="eu">EU</option></select></label>}
                </div>
                <label className="profile-check"><input className="profile-checkbox" name="permission" type="checkbox" required />I’ve confirmed this source permits automated reads for my use.</label>
                <button className={button} type="submit">Add source</button>
              </fieldset>
            </form>
          </details>

          <div className="space-y-2">
            <h3 className="font-medium">Sources</h3>
            <div className="grid gap-3 md:grid-cols-3">
              <label>Search sources<input className={input} value={sourceQuery} onChange={(event) => setSourceQuery(event.target.value)} /></label>
              <label>Provider<select className={input} value={sourceProvider} onChange={(event) => setSourceProvider(event.target.value)}>
                <option value="">All providers</option>
                {Object.entries(providers).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
              </select></label>
              <label>Source status<select className={input} value={sourceState} onChange={(event) => setSourceState(event.target.value)}>
                <option value="">Any status</option><option value="enabled">Enabled</option><option value="disabled">Disabled</option>
                {Object.entries(statuses).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
              </select></label>
            </div>
            {visibleSources?.length === 0 && <p className="supporting-text">{sources.length ? "No sources match your filters." : "Add a permitted public source to discover jobs."}</p>}
            {visibleSources?.map((source) => {
              const employerDisabled = employers.some((employer) => !employer.enabled && (
                employer.name.trim().toLowerCase() === source.company.trim().toLowerCase()
                || employer.boards.some((board) => sameBoard(source, board))));
              return (
              <article className="space-y-2 rounded-lg border p-3" key={source.id}>
                <p className="font-medium">{source.company} · {providers[source.provider]} · {source.board}{source.region === "eu" && " · EU"}</p>
                <p className="supporting-text">{groups[source.employer_group]} · {source.enabled ? statuses[source.status] : "Disabled"} · Last checked {displayDate(source.last_checked)}</p>
                <p className="supporting-text">Last successful refresh {source.last_complete ? displayDate(source.last_complete) : "Never"}</p>
                {employerDisabled && <p className="supporting-text">Enable the employer in the directory to refresh this source.</p>}
                {source.message && <p className="supporting-text">{source.message}</p>}
                {source.next_allowed && new Date(source.next_allowed).getTime() > Date.now() && <p className="supporting-text">Next refresh after {displayDate(source.next_allowed)}</p>}
                <div className="flex flex-wrap gap-2">
                  <button className={button} disabled={busy || !source.enabled || employerDisabled} onClick={() => void run(async () => {
                    const result = await request<Refresh>(`/sources/${source.id}/refresh`, "POST");
                    setSources((current) => current?.map((item) => item.id === source.id ? result.source : item) ?? []);
                    await browse(filter, 0);
                    setMessage(`${statuses[result.source.status]} · Added ${result.added}, updated ${result.updated}, removed from source ${result.closed}, unreadable ${result.skipped}.`);
                  })} type="button">Refresh source</button>
                  <button className={button} disabled={busy} onClick={() => void run(async () => {
                    const updated = await request<Source>(`/sources/${source.id}`, "PATCH", { enabled: !source.enabled });
                    setSources((current) => current?.map((item) => item.id === source.id ? updated : item) ?? []);
                  })} type="button">{source.enabled ? "Disable source" : "Enable source"}</button>
                </div>
              </article>
              );
            })}
          </div>

          <details className="border-t pt-4">
            <summary className="font-medium">Find or import a listing manually</summary>
            <form className="mt-3 space-y-3" onSubmit={importJob}>
              <fieldset className="space-y-3" disabled={busy}>
                <legend className="sr-only">Manual listing details</legend>
                <p className="supporting-text">Search in your browser and sign in there if needed. Paste a job link or details you are permitted to save. FRIDAY stores them locally.</p>
                <div className="flex flex-wrap gap-3">
                  {Object.entries(platforms).map(([key, [label, url]]) => <a className="underline" key={key}
                    onClick={() => setManualPlatform(key)} href={url} target="_blank" rel="noreferrer">{label}</a>)}
                </div>
                <div className="grid gap-3 md:grid-cols-2">
                  <label>Origin<select className={input} name="platform" value={manualPlatform} onChange={(event) => setManualPlatform(event.target.value)}>
                    <option value="">Unspecified</option>
                    {Object.entries(manualLabels).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
                  </select></label>
                  <label>Job link<input className={input} name="posting_url" type="url" maxLength={2048} /></label>
                  <label>Title<input className={input} name="title" maxLength={240} /></label>
                  <label>Company<input className={input} name="company" maxLength={240} /></label>
                  <label>Application deadline<input className={input} name="deadline" type="date" /></label>
                </div>
                <label className="block">Description<textarea className={input} name="description" maxLength={24000} rows={4} /></label>
                <details>
                  <summary>Record explicit eligibility details</summary>
                  <div className="mt-2 grid gap-3 md:grid-cols-2">
                    <label>Employment type<input className={input} name="employment_type" maxLength={240} /></label>
                    <label>Locations (separate with semicolons)<input className={input} name="locations" /></label>
                    <label>Required skills (comma separated)<input className={input} name="requirement_required_skills" /></label>
                    <label>Hiring countries (comma separated)<input className={input} name="requirement_countries" /></label>
                    <label>Minimum experience years<input className={input} name="requirement_minimum_years" type="number" min={0} max={80} step="any" /></label>
                    <label>Experience field or skill<input className={input} name="requirement_experience_field" maxLength={240} /></label>
                    <label>Earliest graduation year<input className={input} name="requirement_graduation_from" type="number" min={1900} max={2200} /></label>
                    <label>Latest graduation year<input className={input} name="requirement_graduation_through" type="number" min={1900} max={2200} /></label>
                    <label>Student enrollment required<select className={input} name="requirement_student_required"><option value="">Unspecified</option><option value="yes">Yes</option><option value="no">No</option></select></label>
                    <label>Work authorization required<select className={input} name="requirement_authorization_required"><option value="">Unspecified</option><option value="yes">Yes</option><option value="no">No</option></select></label>
                    <label>Visa sponsorship<select className={input} name="sponsorship"><option value="">Unspecified</option><option value="offered">Offered</option><option value="not_offered">Unavailable</option></select></label>
                  </div>
                </details>
                <button className={button} type="submit">Save listing</button>
              </fieldset>
            </form>
          </details>

          <JobMatchingPanel request={request} startReview={startReview} openListing={(id) => void run(async () => {
            setSelected(await request<Posting>(`/${id}`));
            requestAnimationFrame(() => document.getElementById("listing-details")?.scrollIntoView({ block: "nearest" }));
          })} />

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
            {selected && <div id="listing-details"><Listing job={selected} /></div>}
            <button className={button} disabled={busy} type="button" onClick={() => {
              setToken(""); setSources(null); setEmployers([]); setSourceDraft(null); setManualPlatform("");
              setListings([]); setSelected(null); setMessage(""); setFilter(""); setOffset(0);
            }}>Lock job discovery</button>
          </div>
        </div>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
