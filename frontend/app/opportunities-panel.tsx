"use client";

import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import JobMatchingPanel, { MatchDetails } from "./job-matching-panel";
import type { Match, Request } from "./job-matching-panel";

type Search = {
  query: string; location: string; company: string; employment_type: string;
  workplace: string | null; status: string | null; eligibility: string | null; source_id: string | null;
  view: "active" | "shortlisted" | "dismissed" | "all"; sort: "fit" | "recent" | "title"; show_filtered: boolean;
};
type Source = { id: string; company: string; board: string; enabled: boolean; next_allowed: string | null };
type Row = {
  id: string; title: string | null; company: string | null; locations: string[];
  status: string; eligibility: string; score: number; disposition: string;
};
type Page = { items: Row[]; total: number };
type Detail<T> = { job: T; match: Match; sources: Record<string, string> };
type Saved = { id: string; name: string; search: Search };
type Scope = { search: Search; source_ids: string[]; career_id?: string };
type DiscoveryRun = {
  id: string; objective: string; stage: string; status: string; discovery?: Scope;
  active_source?: string; source_outcomes?: { source_id: string; status: string; message: string | null; added: number; updated: number }[];
  opportunities?: { total: number; job_ids: string[] }; errors: { code: string }[];
};
type Approval = { workflow_id: string; revision: number; status: string; preview: { discovery?: Scope } };
const PAGE = 20;
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const label = (value: string) => value.replaceAll("_", " ");
const workflowIssues: Record<string, string> = {
  deadline: "The run reached its time limit. Completed source results are still available.",
  permission_denied: "Execution policy, approval, or its tool limit prevented the run. Check Workflows.",
  emergency_stop: "The emergency stop paused the run. Completed source results are still available.",
  approval_expired: "The approval expired. Start a new discovery run to review the scope again.",
  execution_error: "The run could not finish. The catalogue retains previously saved listings.",
};

export default function OpportunitiesPanel<T>({
  view, request, workflow, startReview, sources, revision, imported, reloadSources, renderJob, selectedListing, loadCareers,
}: {
  view: string;
  request: Request; workflow: Request; startReview: (id: string, requestId: string) => Promise<string>;
  sources: Source[]; revision: number; imported: string | null; reloadSources: () => Promise<void>; selectedListing: string;
  loadCareers: () => Promise<{ id: string; name: string }[]>;
  renderJob: (job: T, sources: Record<string, string>) => ReactNode;
}) {
  const [draft, setDraft] = useState<Search | null>(null);
  const [search, setSearch] = useState<Search | null>(null);
  const [saved, setSaved] = useState<Saved[]>([]);
  const [savedName, setSavedName] = useState("");
  const [natural, setNatural] = useState("");
  const [page, setPage] = useState<Page>({ items: [], total: 0 });
  const [exploreOffset, setExploreOffset] = useState(0);
  const [savedOffset, setSavedOffset] = useState(0);
  const savedView = view === "saved-opportunities";
  const preferencesView = view === "search-preferences";
  const offset = savedView ? savedOffset : exploreOffset;
  const setOffset = savedView ? setSavedOffset : setExploreOffset;
  const [learningCareer, setLearningCareer] = useState("");
  const [careers, setCareers] = useState<{ id: string; name: string }[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [checked, setChecked] = useState<string[]>([]);
  const [detail, setDetail] = useState<Detail<T> | null>(null);
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [run, setRun] = useState<DiscoveryRun | null>(null);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState("");
  const startKey = useRef<{ scope: string; id: string } | null>(null);
  const status = run?.status;
  const runId = run?.id;

  useEffect(() => {
    const savedCareer = sessionStorage.getItem("friday:ranking-career");
    if (savedCareer) setLearningCareer(savedCareer);
    const choose = (event: Event) => {
      const career = (event as CustomEvent<string>).detail;
      if (typeof career === "string") { setLearningCareer(career); setExploreOffset(0); setSavedOffset(0); }
    };
    window.addEventListener("friday:ranking-career", choose);
    return () => window.removeEventListener("friday:ranking-career", choose);
  }, []);

  useEffect(() => {
    let current = true;
    loadCareers().then((items) => { if (current) setCareers(items); }).catch(() => {});
    return () => { current = false; };
  }, [loadCareers]);

  const profileQuery = learningCareer ? "?career_id=" + encodeURIComponent(learningCareer) : "";

  useEffect(() => {
    let current = true;
    Promise.all([
      request<Search>("/opportunities/preferences" + profileQuery), request<Saved[]>("/opportunities/saved"),
      workflow<DiscoveryRun[]>(""),
    ]).then(([preferences, searches, runs]) => {
      if (!current) return;
      setDraft(preferences); setSearch(preferences); setSaved(searches);
      setRun(runs.find((item) => item.objective === "discover_opportunities") ?? null);
    }).catch((error: Error) => { if (current) { setMessage(error.message); setLoading(false); } });
    return () => { current = false; };
  }, [request, workflow, profileQuery]);

  useEffect(() => {
    if (!search || preferencesView) return;
    let current = true;
    const criteria: Search = savedView ? {
      ...search, view: "shortlisted", query: "", company: "", location: "", employment_type: "",
      workplace: null, status: null, source_id: null, eligibility: null, show_filtered: true,
    } : search;
    setLoading(true);
    setChecked([]);
    request<Page>(`/opportunities/search?limit=${PAGE}&offset=${offset}${learningCareer ? "&career_id=" + encodeURIComponent(learningCareer) : ""}`, "POST", criteria)
      .then((result) => { if (current) setPage(result); })
      .catch((error: Error) => { if (current) setMessage(error.message); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [search, offset, refresh, revision, request, learningCareer, savedView, preferencesView]);

  useEffect(() => {
    if (!imported) return;
    let current = true;
    request<Detail<T>>(`/opportunities/${imported}`)
      .then((data) => { if (current) setDetail(data); })
      .catch((error: Error) => { if (current) setMessage(error.message); });
    return () => { current = false; };
  }, [imported, request]);

  useEffect(() => {
    if (!runId || status !== "awaiting_approval") return;
    let current = true;
    workflow<Approval[]>("/approvals").then((items) => {
      if (current) setApproval(items.find((item) => item.workflow_id === runId && item.status === "pending") ?? null);
    }).catch((error: Error) => { if (current) setMessage(error.message); });
    return () => { current = false; };
  }, [runId, status, workflow]);

  useEffect(() => {
    if (!runId || status !== "running") return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await workflow<DiscoveryRun>(`/${runId}`);
        if (!current) return;
        setRun(next);
        if (next.status === "running") timer = setTimeout(poll, 900);
        else {
          setRefresh((value) => value + 1);
          await reloadSources();
        }
      } catch (error) {
        if (current) {
          setMessage(error instanceof Error ? error.message : "Run status is unavailable.");
          timer = setTimeout(poll, 2500);
        }
      }
    }
    timer = setTimeout(poll, 500);
    return () => { current = false; clearTimeout(timer); };
  }, [runId, status, workflow, reloadSources]);

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "The discovery request failed."); }
    finally { setBusy(false); }
  }

  function apply(criteria: Search) {
    setDraft(criteria); setSearch({ ...criteria }); setOffset(0); setChecked([]); setDetail(null);
  }

  async function launch(criteria: Search) {
    const scope = { search: criteria, source_ids: sourceIds, ...(learningCareer ? { career_id: learningCareer } : {}) };
    const key = JSON.stringify(scope);
    if (startKey.current?.scope !== key) startKey.current = { scope: key, id: crypto.randomUUID() };
    setRun(await workflow<DiscoveryRun>("", "POST", {
      objective: "discover_opportunities", discovery: scope, request_id: startKey.current.id,
    }));
    startKey.current = null;
    if (JSON.stringify(criteria) !== JSON.stringify(search)) apply(criteria);
  }

  async function bulk(action: string, ids = checked) {
    const result = await request<{ processed: number }>("/opportunities/bulk", "POST", { ids, action, learning_career_id: learningCareer || null });
    setChecked([]); setOffset(0); setRefresh((value) => value + 1);
    if (action === "reevaluate" && detail && ids.includes(detail.match.job_id)) {
      setDetail(await request<Detail<T>>(`/opportunities/${detail.match.job_id}`));
    } else if (action !== "reevaluate") setDetail(null);
    setMessage(`${result.processed} ${result.processed === 1 ? "listing" : "listings"} ${action === "new" ? "restored" : action === "reevaluate" ? "reevaluated" : action}.`);
  }

  function show(id: string) {
    void act(async () => {
      setDetail(await request<Detail<T>>(`/opportunities/${id}`));
      requestAnimationFrame(() => document.getElementById("listing-details")?.scrollIntoView({ block: "nearest" }));
    });
  }

  useEffect(() => {
    if (selectedListing) show(selectedListing);
  }, [selectedListing]);

  const sourceName = (id: string) => {
    const source = sources.find((item) => item.id === id);
    return source ? `${source.company} · ${source.board}` : id;
  };
  const active = status === "running" || status === "awaiting_approval" || status === "interrupted";
  const partial = status === "completed" && run?.source_outcomes?.some((item) => !["complete", "unchanged"].includes(item.status));
  const allChecked = page.items.length > 0 && page.items.every((item) => checked.includes(item.id));

  if (!draft || !search) return <p role="status">{message || "Loading discovery preferences…"}</p>;

  return <div id="ranked-matches" className="space-y-4 border-t pt-4">
    <details hidden={savedView}>
      <summary>Search in your own words</summary>
    <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
      event.preventDefault();
      void act(async () => {
        const parsed = await request<Search>("/opportunities/interpret", "POST", { text: natural });
        apply({ ...parsed, sort: draft.sort, show_filtered: draft.show_filtered });
        setMessage("Request interpreted. Review the filters before running discovery.");
      });
    }}>
      <label className="min-w-64 flex-1">Describe what you’re looking for
        <input className={input} value={natural} maxLength={240} required placeholder="Find remote Python internships in India" onChange={(event) => setNatural(event.target.value)} />
      </label>
      <button className={button} disabled={busy} type="submit">Interpret request</button>
    </form>
    </details>
    <div hidden={savedView || preferencesView} className="flex flex-wrap gap-2" aria-label="Opportunity views">
      {Object.entries({ active: "Active listings", dismissed: "Dismissed", all: "All listings" }).map(([key, name]) =>
        <button className={button} disabled={busy} key={key} type="button" aria-pressed={search.view === key}
          onClick={() => apply({ ...search, view: key as Search["view"], ...(key === "shortlisted" || key === "dismissed" ? {
            query: "", company: "", location: "", employment_type: "", workplace: null, status: null,
            source_id: null, eligibility: null, show_filtered: true,
          } : {}) })}>{name}</button>)}
    </div>
    {savedView && <p className="supporting-text">Shortlisted listings are queued for preparation.</p>}
    <form hidden={savedView} className="space-y-2" onSubmit={(event) => {
      event.preventDefault(); apply(draft);
      if (preferencesView) window.location.hash = "explore";
    }}>
      <fieldset className="grid gap-2 grid-cols-[repeat(auto-fit,minmax(min(100%,10rem),1fr))]" disabled={busy}>
        <legend className="font-medium">Search and sort</legend>
        {careers.length > 0 && <label>Career profile<select className={input} value={learningCareer}
          onChange={(event) => {
            const selected = event.currentTarget.value;
            sessionStorage.setItem("friday:ranking-career", selected);
            setLearningCareer(selected);
            setOffset(0);
          }}>
          <option value="">Global preferences</option>
          {careers.map((career) => <option value={career.id} key={career.id}>{career.name}</option>)}
        </select></label>}
        {Object.entries({ query: "Keywords", location: "Location", company: "Company", employment_type: "Employment type" }).map(([key, name]) =>
          <label key={key}>{name}<input className={input} maxLength={key === "query" ? 240 : key === "employment_type" ? 80 : 120}
            value={draft[key as "query" | "location" | "company" | "employment_type"]}
            onChange={(event) => setDraft({ ...draft, [key]: event.target.value })} /></label>)}
        {Object.entries({
          workplace: { remote: "Remote", hybrid: "Hybrid", on_site: "On site" },
          eligibility: { eligible: "Eligible", uncertain: "Uncertain", ineligible: "Ineligible" },
          status: { open: "Open", unknown: "Unknown", expired: "Expired" },
        }).map(([key, values]) => <label key={key} className="capitalize">{key === "status" ? "Listing status" : key}
          <select className={input} value={draft[key as "workplace" | "eligibility" | "status"] ?? ""}
            onChange={(event) => setDraft({ ...draft, [key]: event.target.value || null })}>
            <option value="">Any</option>{Object.entries(values).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>)}
        <label>Listing source<select className={input} value={draft.source_id ?? ""} onChange={(event) => setDraft({ ...draft, source_id: event.target.value || null })}>
          <option value="">All sources</option>{sources.map((item) => <option key={item.id} value={item.id}>{sourceName(item.id)}</option>)}
        </select></label>
        <label>Sort by<select className={input} value={draft.sort} onChange={(event) => setDraft({ ...draft, sort: event.target.value as Search["sort"] })}>
          <option value="fit">Eligibility and fit</option><option value="recent">Recently seen</option><option value="title">Job title</option>
        </select></label>
        <label className="profile-check"><input type="checkbox" checked={draft.show_filtered}
          onChange={(event) => setDraft({ ...draft, show_filtered: event.target.checked })} />Include jobs outside matching preferences</label>
      </fieldset>
      <button className={button} type="submit" disabled={busy}>Search opportunities</button>
      <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
        apply(await request<Search>("/opportunities/preferences" + profileQuery, "PUT", draft));
        setMessage(learningCareer ? "Career search strategy saved." : "Default view saved.");
      })}>{learningCareer ? "Save career search strategy" : "Save as default view"}</button>
    </form>
    <details hidden={!savedView && !preferencesView} className="space-y-2">
      <summary>Saved searches and matching preferences</summary>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        void act(async () => {
          await request<Saved>("/opportunities/saved", "POST", { name: savedName, search: draft });
          setSaved(await request<Saved[]>("/opportunities/saved")); setSavedName(""); setMessage("Search saved.");
        });
      }}>
        <label>Search name<input className={input} required maxLength={240} value={savedName} onChange={(event) => setSavedName(event.target.value)} /></label>
        <button className={button} disabled={busy} type="submit">Save search</button>
      </form>
      <ul>{saved.map((item) => <li key={item.id} className="flex gap-2">
        <button className="underline" disabled={busy} type="button" onClick={() => {
          apply(item.search); window.location.hash = "explore";
        }}>{item.name}</button>
        <button className={button} disabled={busy} type="button" aria-label={`Remove saved search ${item.name}`} onClick={() => void act(async () => {
          await request(`/opportunities/saved/${item.id}`, "DELETE");
          setSaved((current) => current.filter((entry) => entry.id !== item.id));
        })}>Remove</button>
      </li>)}</ul>
      <JobMatchingPanel request={request} updated={async () => { setDetail(null); setRefresh((value) => value + 1); }} />
    </details>
    <details hidden={savedView || preferencesView} className="space-y-2" open={run ? true : undefined}>
      <summary>Discovery run{status && ` · ${partial ? "Completed with source issues" : label(status)}`}</summary>
      <p className="supporting-text">Choose up to four enabled sources to refresh. With no source selected, the agents rank the local catalogue.</p>
      <fieldset className="grid gap-2 md:grid-cols-2" disabled={busy || active}>
        <legend>Sources for this run</legend>
        {sources.filter((item) => item.enabled).map((item) => <label key={item.id} className="profile-check">
          <input type="checkbox" checked={sourceIds.includes(item.id)} disabled={sourceIds.length >= 4 && !sourceIds.includes(item.id)}
            onChange={(event) => setSourceIds((current) => event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id))} />
          {sourceName(item.id)}
        </label>)}
      </fieldset>
      <button className={button} disabled={busy || active} type="button" onClick={() => void act(() => launch(draft))}>Run discovery</button>
      {run && <div className="space-y-2">
        <p className="capitalize" role="status">{partial ? "Completed with source issues" : label(run.status)} · {run.active_source
          ? `Refreshing ${sourceName(run.active_source)}`
          : run.status === "running" && run.stage === "execution" && (run.source_outcomes?.length ?? 0) === run.discovery?.source_ids.length
            ? "Evaluating and ranking" : label(run.stage)}</p>
        {run.status === "awaiting_approval" && <p className="supporting-text">Review the filters and selected sources before approving this run.</p>}
        {run.discovery && <p className="supporting-text">
          {[run.discovery.search.query, run.discovery.search.location, run.discovery.search.company, run.discovery.search.employment_type,
            run.discovery.search.workplace, run.discovery.search.eligibility, run.discovery.search.status].filter(Boolean).join(" · ") || "All matching listings"}
          {run.discovery.source_ids.length ? ` · ${run.discovery.source_ids.map(sourceName).join(", ")}` : " · Local catalogue"}
          {` · ${label(run.discovery.search.view)} view · ${label(run.discovery.search.sort)} order`}
          {run.discovery.search.source_id && ` · Filtered to ${sourceName(run.discovery.search.source_id)}`}
          {run.discovery.search.show_filtered && " · Includes jobs outside matching preferences"}
          {run.discovery.career_id && ` · Career: ${careers.find((career) => career.id === run.discovery?.career_id)?.name ?? "Saved career profile"}`}
        </p>}
        {run.errors.map((error, index) => <p key={index}>{workflowIssues[error.code] ?? label(error.code)}</p>)}
        <ul>{run.source_outcomes?.map((item) => <li key={item.source_id}>
          {sourceName(item.source_id)} · {label(item.status)} · {item.added} added, {item.updated} updated{item.message ? ` · ${item.message}` : ""}
        </li>)}</ul>
        {run.opportunities && <p>{run.opportunities.total} opportunities found using professional evidence. The list below can also check private authorization.</p>}
        <div className="flex flex-wrap gap-2">
          <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
            setRun(await workflow<DiscoveryRun>(`/${run.id}`)); await reloadSources();
          })}>Check run status</button>
          {run.status === "awaiting_approval" && approval && <button className={button} disabled={busy} type="button" onClick={() => void act(async () => {
            await workflow(`/${run.id}/approval`, "POST", { revision: approval.revision, decision: "approve" });
            try { setRun(await workflow<DiscoveryRun>(`/${run.id}/resume`, "POST")); }
            catch (error) { setRun(await workflow<DiscoveryRun>(`/${run.id}`)); throw error; }
          })}>Approve and run</button>}
          {run.status === "interrupted" && <button className={button} disabled={busy} type="button" onClick={() => void act(async () => {
            setRun(await workflow<DiscoveryRun>(`/${run.id}/resume`, "POST"));
          })}>Resume discovery</button>}
          {active && <button className={button} disabled={busy} type="button" onClick={() => void act(async () => {
            setRun(await workflow<DiscoveryRun>(`/${run.id}/cancel`, "POST")); setRefresh((value) => value + 1); await reloadSources();
          })}>Cancel discovery</button>}
          {run.discovery && run.status !== "running" && <button className={button} disabled={busy} type="button"
            onClick={() => { if (run.discovery) apply(run.discovery.search); }}>View catalogue for this run</button>}
        </div>
      </div>}
    </details>
    <div hidden={preferencesView} className="space-y-4">
    <div className="flex flex-wrap gap-2">
      <label className="profile-check"><input type="checkbox" disabled={busy || loading || !page.items.length} checked={allChecked}
        onChange={(event) => setChecked(event.target.checked ? page.items.map((item) => item.id) : [])} />Select this page</label>
      {Object.entries({ shortlisted: "Shortlist", dismissed: "Dismiss", new: "Restore", reevaluate: "Reevaluate" }).map(([action, text]) =>
        <button className={button} disabled={busy || loading || !checked.length} key={action} type="button" onClick={() => void act(() => bulk(action))}>{text} selected</button>)}
      {checked.length > 0 && checked.length <= 6 && <a className="underline" href="#prepare-documents" onClick={() =>
        window.dispatchEvent(new CustomEvent("friday:queue-preparation", {
          detail: page.items.filter((item) => checked.includes(item.id)),
        }))}>Prepare selected jobs</a>}
      {checked.length > 0 && checked.length <= 6 && <a className="underline" href="#application-preparation" onClick={() =>
        window.dispatchEvent(new CustomEvent("friday:prepare-applications-batch", {
          detail: page.items.filter((item) => checked.includes(item.id)),
        }))}>Prepare selected applications</a>}
      {checked.length > 6 && <p className="supporting-text">Select up to six jobs to plan preparation.</p>}
    </div>
    {learningCareer && <p>Ranking and feedback use the selected career scope. <button type="button" className="underline"
      onClick={() => { sessionStorage.removeItem("friday:ranking-career"); setLearningCareer(""); setOffset(0); }}>Use global preferences</button></p>}
    <p role="status">{loading ? "Loading opportunities…" : `${page.total} ${page.total === 1 ? "opportunity" : "opportunities"}`}</p>
    {!loading && !page.items.length && <p className="supporting-text">No listings match this view. Try changing the filters or review all listings.</p>}
    <ul className="job-feed" aria-busy={loading}>
      {page.items.map((item) => <li key={item.id} className="flex items-start gap-3 py-2">
        <input type="checkbox" className="mt-1" disabled={busy || loading} aria-label={`Select ${item.title ?? "listing"} at ${item.company ?? "unknown company"}`}
          checked={checked.includes(item.id)} onChange={(event) => setChecked(event.target.checked ? [...checked, item.id] : checked.filter((id) => id !== item.id))} />
        <div>
          <button type="button" className="text-left font-medium underline" disabled={busy || loading} onClick={() => show(item.id)}>{item.title ?? "Untitled listing"} · {item.company ?? "Unknown company"}</button>
          <div className="job-meta supporting-text capitalize">
            <span className="fit-pill">Fit {item.score}/100</span>
            <span className="eligibility" data-eligibility={item.eligibility}>{item.eligibility}</span>
            <span>{item.status}{item.disposition !== "new" && ` · ${item.disposition}`}</span>
            {!!item.locations.length && <span>{item.locations.join(", ")}</span>}
          </div>
          <div className="job-actions">
          {item.disposition !== "shortlisted" && <button type="button" className="underline" disabled={busy || loading}
            aria-label={`Shortlist ${item.title ?? "listing"}`} onClick={() => void act(() => bulk("shortlisted", [item.id]))}>Shortlist</button>}
          <a className="underline" href="#prepare-documents"
            onClick={() => window.dispatchEvent(new CustomEvent("friday:queue-preparation", { detail: [item] }))}>Prepare documents</a>
          <a className="underline" href="#application-preparation"
            onClick={() => window.dispatchEvent(new CustomEvent("friday:prepare-application", { detail: item }))}>Prepare application</a>
          <a className="underline" href="#conversation"
            onClick={() => window.dispatchEvent(new CustomEvent("friday:discuss-job", { detail: item }))}>Discuss job</a>
          </div>
        </div>
      </li>)}
    </ul>
    <div className="flex gap-2">
      <button className={button} disabled={busy || loading || offset === 0} type="button" onClick={() => { setChecked([]); setOffset(offset - PAGE); }}>Previous page</button>
      <button className={button} disabled={busy || loading || offset + PAGE >= page.total || offset + PAGE > 20_000} type="button" onClick={() => { setChecked([]); setOffset(offset + PAGE); }}>Next page</button>
    </div>
    {detail && <article id="listing-details" className="space-y-4 rounded-lg border p-4">
      <button className={button} type="button" onClick={() => setDetail(null)}>Close listing</button>
      {renderJob(detail.job, detail.sources)}
      <MatchDetails job={detail.match} request={request} startReview={startReview} />
    </article>}
    </div>
    <p className="profile-message" role="status">{message}</p>
  </div>;
}
