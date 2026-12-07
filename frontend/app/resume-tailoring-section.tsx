"use client";

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

type Career = {
  id: string; version: number; name: string; template_id: string | null;
  preferences: Record<string, unknown>; slots: Record<string, string>;
};
type Entry = {
  id: string; job_id: string; version: number; job_title: string; company: string | null;
  career_name: string; status: "pending" | "preliminary_approved" | "rejected";
  template_version: number;
};
type Change = {
  slot: string; before: string; after: string; explanation: string; unsupported: boolean;
  evidence: { entry_id: string; category: string; field: string; quote: string; sources: string[] }[];
};
type Detail = Entry & {
  current_version: number; changes: Change[]; options: Record<string, string[]>;
  history: { version: number; created: string }[]; keywords: string[]; missing: string[]; concerns: string[];
  fit_before: number; fit_after: number;
  render: { id: string; pages: number; page_limit: number; approved: boolean; current: boolean } | null;
};
type Space = {
  careers: Career[]; drafts: Entry[];
  templates: { id: string; name: string; version: number; is_default: boolean }[];
  shortlisted: { id: string; title: string | null; company: string | null }[];
};
type Rewrite = { slots: string[]; wording: string[][]; keywords: string[] };
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const statusLabel = { pending: "Awaiting content review", preliminary_approved: "Preliminary content approval", rejected: "Rejected" };
const preferenceFields = {
  target_roles: "Target roles", industries: "Industries", preferred_locations: "Preferred locations",
  employment_types: "Employment types", seniority_preferences: "Seniority preferences",
  preferred_companies: "Preferred companies", excluded_companies: "Excluded companies",
};
const words = (value: FormDataEntryValue | null) => String(value ?? "").split(",").map((item) => item.trim()).filter(Boolean);
const sections = new Set(["summary", "skill", "experience", "project", "education", "coursework", "certification", "achievement", "keep"]);

function assignments(value: FormDataEntryValue | null) {
  const pairs = String(value ?? "").split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const [slot, section, extra] = line.split("=").map((item) => item.trim());
    if (!/^[a-z][a-z0-9_-]{0,39}$/.test(slot) || !sections.has(section) || extra !== undefined) {
      throw new Error("Map slots as slot-name=section, one assignment per line.");
    }
    return [slot, section] as const;
  });
  if (new Set(pairs.map(([slot]) => slot)).size !== pairs.length) throw new Error("Map each slot once.");
  return Object.fromEntries(pairs);
}

function countryWeights(value: FormDataEntryValue | null) {
  return Object.fromEntries(String(value ?? "").split("\n").filter((line) => line.trim()).map((line) => {
    const [country, raw, extra] = line.split("=").map((part) => part.trim());
    const weight = Number(raw);
    if (!country || !raw || extra !== undefined || !Number.isFinite(weight) || weight < 0 || weight > 1) {
      throw new Error("Enter country preferences as country=weight, with a weight from 0 to 1.");
    }
    return [country, weight];
  }));
}

export default function ResumeTailoringSection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [space, setSpace] = useState<Space | null>(null);
  const [careerEdit, setCareerEdit] = useState("");
  const [careerPick, setCareerPick] = useState("");
  const [job, setJob] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [batch, setBatch] = useState<Record<string, number>>({});
  const [preview, setPreview] = useState<string | null>(null);
  const [pdfPreview, setPdfPreview] = useState<string | null>(null);
  const [rewrite, setRewrite] = useState<Rewrite | null>(null);
  const [workflowId, setWorkflowId] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const rewriteKey = useRef<string | null>(null);
  const career = space?.careers.find((item) => item.id === careerEdit);
  const historical = detail && detail.version !== detail.current_version;
  const dirty = detail?.changes.some((item) => item.after !== values[item.slot]) ?? false;
  const draftPath = detail ? "/drafts/" + detail.id : "";
  const rendered = detail?.render;

  useEffect(() => () => {
    if (pdfPreview) URL.revokeObjectURL(pdfPreview);
  }, [pdfPreview]);

  useEffect(() => {
    function picked(event: Event) {
      const key = (event as CustomEvent<string>).detail;
      if (/^[\da-f-]{36}$/i.test(key)) setJob(key);
    }
    window.addEventListener("friday:prepare-resume", picked);
    return () => window.removeEventListener("friday:prepare-resume", picked);
  }, []);

  async function request<T>(path = "", method = "GET", body?: object, service = "tailoring"): Promise<T> {
    const response = await fetch(backendUrl + "/api/" + service + path, {
      method, cache: "no-store",
      headers: { Authorization: "Bearer " + token.trim(), ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "The resume request failed.");
    return result;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Resume preparation is unavailable."); }
    finally { setBusy(false); }
  }

  async function refresh() {
    const data = await request<Space>();
    setSpace(data);
    setCareerPick((current) => current || data.careers[0]?.id || "");
  }

  function show(item: Detail | null) {
    setDetail(item);
    setValues(Object.fromEntries(item?.changes.map((row) => [row.slot, row.after]) ?? []));
    setPreview(null); setRewrite(null); setWorkflowId(""); rewriteKey.current = null;
    setPdfPreview(null);
  }

  async function change(path: string, method = "GET", payload?: object) {
    show(await request<Detail>(path, method, payload));
    if (method !== "GET") await refresh();
  }

  function saveCareer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void act(async () => {
      const preferences = {
        ...career?.preferences,
        ...Object.fromEntries(Object.keys(preferenceFields).map((key) => [key, words(fields.get(key))])),
        work_modes: fields.getAll("work_modes"),
        preferred_country_weights: countryWeights(fields.get("country_weights")),
      };
      const payload = { name: fields.get("name"), template_id: fields.get("template_id") || null,
        slots: assignments(fields.get("slots")), preferences, ...(career ? { expected_version: career.version } : {}) };
      const saved = await request<Career>("/careers" + (career ? "/" + career.id : ""), career ? "PUT" : "POST", payload);
      setCareerEdit(saved.id);
      setCareerPick(saved.id);
      await refresh();
      setMessage("Career profile saved.");
    });
  }

  async function review(decision: "approve" | "reject", selection: Record<string, number>) {
    await request("/review", "POST", { decision, drafts: Object.entries(selection).map(([draft_id, version]) => ({ draft_id, version })) });
    setBatch((current) => Object.fromEntries(Object.entries(current).filter(([key]) => !(key in selection))));
    if (detail && detail.id in selection) await change("/drafts/" + detail.id);
    await refresh();
    setMessage(decision === "approve" ? "Preliminary content review recorded for the selected versions." : "Selected versions rejected.");
  }

  const versionQuery = detail ? "?version=" + detail.version : "";
  const blocked = !!detail?.changes.some((item) => item.unsupported);
  const overflow = !!rendered && rendered.pages > rendered.page_limit;

  async function renderFile(kind: "pdf" | "tex", download = false) {
    if (!rendered || !detail) return;
    const response = await fetch(backendUrl + "/api/tailoring" + draftPath + "/renders/" + rendered.id + "/" + kind + versionQuery, {
      cache: "no-store", headers: { Authorization: "Bearer " + token.trim() },
    });
    if (!response.ok) {
      const result = await response.json().catch(() => ({}));
      throw new Error(result.detail || "The generated file could not be loaded.");
    }
    const url = URL.createObjectURL(await response.blob());
    if (download) {
      const link = document.createElement("a");
      link.href = url;
      link.download = "resume-v" + detail.version + "." + kind;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } else {
      setPdfPreview(url);
    }
  }

  return <section id="resume-tailoring" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
    <h2 className="text-2xl font-medium">Resume preparation</h2>
    {space === null ? <form className="mt-3 space-y-2" onSubmit={(event) => { event.preventDefault(); void act(refresh); }}>
      <label className="block max-w-lg">Local authorization token<input className={input} type="password" autoComplete="off" value={token}
        onChange={(event) => setToken(event.target.value)} required disabled={busy} /></label>
      <button className={button} type="submit" disabled={busy}>Open resume preparation</button>
    </form> : <div className="mt-4 space-y-5">
      <details className="space-y-3">
        <summary className="font-medium">Career profiles</summary>
        <label className="block max-w-md">Profile to edit<select className={input} value={careerEdit}
          onChange={(event) => setCareerEdit(event.target.value)} disabled={busy}>
          <option value="">New career profile</option>{space.careers.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>
        <form className="space-y-3" key={career ? career.id + career.version : "new"} onSubmit={saveCareer}>
          <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
            <legend className="sr-only">Career profile properties</legend>
            <label>Name<input className={input} maxLength={100} required name="name" defaultValue={career?.name} /></label>
            <label>Locked template<select className={input} name="template_id" defaultValue={career?.template_id ?? ""}>
              <option value="">Use the locked default template</option>
              {space.templates.map((item) => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}
            </select></label>
            {Object.entries(preferenceFields).map(([key, label]) => <label key={key}>{label}
              <input className={input} name={key} defaultValue={(career?.preferences[key] as string[] | undefined)?.join(", ")} />
            </label>)}
            <div className="space-y-2"><p>Preferred work modes</p>
              {Object.entries({ remote: "Remote", hybrid: "Hybrid", on_site: "On site" }).map(([key, label]) =>
                <label key={key} className="profile-check"><input type="checkbox" name="work_modes" value={key}
                  defaultChecked={(career?.preferences.work_modes as string[] | undefined)?.includes(key)} />{label}</label>)}
            </div>
            <label>Template slot mapping<textarea className={input} name="slots" rows={3} placeholder="project-1=project"
              defaultValue={Object.entries(career?.slots ?? {}).map(([slot, kind]) => slot + "=" + kind).join("\n")} /></label>
            <label>Country preferences<textarea name="country_weights" className={input} rows={3} placeholder="Country=0.5"
              defaultValue={Object.entries(career?.preferences.preferred_country_weights ?? {})
                .map(([country, weight]) => country + "=" + weight).join("\n")} /></label>
            <p className="supporting-text md:col-span-2">Standard slot names are mapped automatically. Use slot-name=section for custom names. Sections include summary, skill, experience, project, education, coursework, certification, achievement, and keep.</p>
          </fieldset>
          <button className={button} disabled={busy} type="submit">Save career profile</button>
        </form>
      </details>
      <form className="flex flex-wrap items-end gap-3 border-t pt-3" onSubmit={(event) => {
        event.preventDefault();
        void act(() => change("/drafts", "POST", { job_id: job, career_id: careerPick }));
      }}>
        <label className="min-w-52 flex-1">Shortlisted job<select className={input} value={job} onChange={(event) => setJob(event.target.value)} required>
          <option value="">Choose a shortlisted job</option>
          {job && !space.shortlisted.some((item) => item.id === job) && <option value={job}>Job selected from the preparation queue</option>}
          {space.shortlisted.map((item) => <option key={item.id} value={item.id}>{item.title ?? "Untitled listing"} · {item.company ?? "Unknown employer"}</option>)}
        </select></label>
        <label className="min-w-52 flex-1">Career profile<select className={input} value={careerPick} onChange={(event) => setCareerPick(event.target.value)} required>
          <option value="">Choose a career profile</option>{space.careers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <button className={button} type="submit" disabled={busy || dirty || !job || !careerPick}>Generate resume draft</button>
        <button className={button} type="button" disabled={busy} onClick={() => void act(refresh)}>Refresh preparation queue</button>
      </form>
      <label className="block max-w-xl">Resume draft<select className={input} disabled={busy || dirty} value={detail?.id ?? ""} onChange={(event) => {
        const id = event.target.value;
        if (id) void act(() => change("/drafts/" + id));
        else show(null);
      }}>
        <option value="">Choose a draft</option>{space.drafts.map((item) => <option value={item.id} key={item.id}>
          {item.job_title} · {item.career_name} · v{item.version} · {statusLabel[item.status]}
        </option>)}
      </select></label>
      {detail && <article className="space-y-4 rounded-lg border p-4">
        <div>
          <h3 className="font-medium">{detail.job_title} · {detail.company || "Unknown employer"}</h3>
          <p>{detail.career_name} · Resume version {detail.version} · Pinned template version {detail.template_version}</p>
          <p className="supporting-text">{statusLabel[detail.status]} · Content review is preliminary until rendered validation.</p>
        </div>
        <label>Version history<select className={input} disabled={busy || dirty} value={detail.version} onChange={(event) => {
          const version = event.target.value;
          void act(() => change(draftPath + "?version=" + version));
        }}>
          {detail.history.map((item) => <option key={item.version} value={item.version}>Version {item.version} · {new Date(item.created).toLocaleString()}</option>)}
        </select></label>
        <p>Estimated keyword coverage moved from {detail.fit_before} to {detail.fit_after} of {detail.keywords.length} identified terms.</p>
        {detail.keywords.length > 0 && <p className="supporting-text">Job terms · {detail.keywords.join(", ")}</p>}
        {detail.missing.length > 0 && <p>Missing or unconfirmed qualifications · {detail.missing.join(", ")}</p>}
        {detail.concerns.length > 0 && <ul className="list-disc pl-5">{detail.concerns.map((item) => <li key={item}>{item}</li>)}</ul>}
        {detail.changes.map((item) => <div className="space-y-2 border-t pt-3" key={item.slot}>
          <h4 className="font-medium">{item.slot}</h4>
          <div className="grid gap-3 md:grid-cols-2">
            <p className="supporting-text">Before<br />{item.before || "Empty"}</p>
            <label>After<input className={input} maxLength={4000} disabled={busy || !!historical} value={values[item.slot] ?? ""}
              onChange={(event) => { setValues({ ...values, [item.slot]: event.target.value }); setPreview(null); setPdfPreview(null); }} /></label>
          </div>
          <p>{item.explanation}</p>
          {item.unsupported && <p role="alert">Unsupported wording must be replaced before approval.</p>}
          {item.evidence.length > 0 && <ul className="list-disc pl-5">{item.evidence.map((entry, index) =>
            <li key={index}>{entry.category} · {entry.field} · {entry.quote} · Knowledge entry {entry.entry_id}
              {entry.sources.length > 0 && " · " + entry.sources.join(", ")}</li>)}</ul>}
          {!historical && detail.options[item.slot]?.length > 0 && <label className="block">Confirmed wording
            <select className={input} value="" onChange={(event) => {
              if (event.target.value) { setValues({ ...values, [item.slot]: event.target.value }); setPreview(null); setPdfPreview(null); }
            }} disabled={busy}>
              <option value="">Choose an option</option>{detail.options[item.slot].map((text) => <option value={text} key={text}>{text}</option>)}
            </select></label>}
          {!historical && item.evidence.length > 0 && values[item.slot] && <button className={button} type="button" disabled={busy}
            onClick={() => {
              const shorter = detail.options[item.slot]?.find((option) => option.length < values[item.slot].length);
              setValues({ ...values, [item.slot]: shorter ?? "" });
              setPreview(null);
              setPdfPreview(null);
            }}>{detail.options[item.slot]?.some((option) => option.length < values[item.slot].length) ? "Use shorter confirmed wording" : "Omit this content"}</button>}
        </div>)}
        <div className="flex flex-wrap gap-2">
          <button className={button} type="button" disabled={busy || !!historical || !dirty}
            onClick={() => void act(() => change(draftPath, "PUT", { expected_version: detail.version, values }))}>Save new resume version</button>
          <button className={button} type="button" disabled={busy || !!historical || dirty}
            onClick={() => void act(() => change(draftPath + "/regenerate", "POST", { expected_version: detail.version }))}>Regenerate draft</button>
          <button className={button} type="button" disabled={busy || dirty}
            onClick={() => void act(async () => setPreview((await request<{ source: string }>(draftPath + "/preview" + versionQuery)).source))}>Preview saved LaTeX</button>
          {dirty && <button className={button} type="button" disabled={busy} onClick={() => show(detail)}>Discard unsaved edits</button>}
        </div>
        {preview !== null && <label className="block">Composed LaTeX<textarea className={input + " font-mono"} readOnly rows={10} value={preview} /></label>}
        <div className="space-y-2 border-t pt-3">
          <h4 className="font-medium">Rendered resume</h4>
          {rendered && <p>{rendered.pages} {rendered.pages === 1 ? "page" : "pages"} · Limit {rendered.page_limit} · {
            rendered.approved ? "Rendered PDF approved" : !rendered.current ? "Earlier draft or template" : "PDF approval pending"
          }</p>}
          {overflow && <p role="alert">This PDF exceeds the page limit. Shorten or omit confirmed content, save a new version, and render it again.</p>}
          <div className="flex flex-wrap gap-2">
            {!historical && <button className={button} type="button" disabled={busy || dirty}
              onClick={() => void act(() => change(draftPath + "/render", "POST", { expected_version: detail.version }))}>Compile PDF</button>}
            {rendered && <>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("pdf"))}>Preview PDF</button>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("pdf", true))}>Download PDF</button>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("tex", true))}>Download LaTeX</button>
              <button className={button} type="button" disabled={busy || dirty || overflow || !rendered.current || rendered.approved || !pdfPreview || detail.status !== "preliminary_approved"}
                onClick={() => void act(() => change(draftPath + "/render/approve", "POST",
                  { expected_version: detail.version, render_id: rendered.id }))}>Approve this rendered PDF</button>
            </>}
          </div>
          {pdfPreview && <iframe title="Rendered resume PDF" src={pdfPreview} className="h-[38rem] w-full rounded-lg border" />}
        </div>
        {!historical && <div className="flex flex-wrap gap-2 border-t pt-3">
          <button className={button} type="button" disabled={busy || dirty || blocked}
            onClick={() => void act(() => review("approve", { [detail.id]: detail.version }))}>Approve this content version</button>
          <button className={button} type="button" disabled={busy || dirty}
            onClick={() => void act(() => review("reject", { [detail.id]: detail.version }))}>Reject this version</button>
          <button className={button} type="button" disabled={busy || dirty || Object.keys(batch).length >= 20}
            onClick={() => { setBatch({ ...batch, [detail.id]: detail.version }); setMessage("Version marked for batch review."); }}>Mark version for batch review</button>
        </div>}
        {!historical && <details className="space-y-2">
          <summary>Optional Ollama wording review</summary>
          <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(async () => {
            setRewrite(await request<Rewrite>(draftPath + "/rewrite-input" + versionQuery));
          })}>Preview local wording inputs</button>
          {rewrite && <>
            <ul className="list-disc pl-5">{rewrite.slots.map((slot, index) => <li key={slot}>{slot} · {rewrite.wording[index].join(" / ")}</li>)}</ul>
            <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(async () => {
              rewriteKey.current ??= crypto.randomUUID();
              const started = await request<{ id: string }>("", "POST", {
                objective: "resume_rewrite", model_provider: "ollama", request_id: rewriteKey.current,
                resume: { draft_id: detail.id, version: detail.version },
              }, "workflows");
              setWorkflowId(started.id); rewriteKey.current = null;
              setMessage("Review and approve the exact wording inputs in Workflows, then resume the run.");
            })}>Request local wording review</button>
          </>}
          <a href="#workflows" className="underline">Open Workflows</a>
          <label className="block max-w-xl">Rewrite workflow ID<input className={input} value={workflowId} onChange={(event) => setWorkflowId(event.target.value)} /></label>
          <button className={button} type="button" disabled={busy || dirty || !workflowId.trim()}
            onClick={() => void act(() => change(draftPath + "/rewrite/" + encodeURIComponent(workflowId.trim()), "POST"))}>Apply reviewed wording as new version</button>
        </details>}
      </article>}
      {Object.keys(batch).length > 0 && <div className="space-y-2">
        <h3 className="font-medium">Batch content review</h3>
        <ul className="list-disc pl-5">{Object.entries(batch).map(([id, version]) => <li key={id}>
          {space.drafts.find((item) => item.id === id)?.job_title ?? id} · v{version}
          <button className="ml-2 underline" type="button" onClick={() => setBatch((current) =>
            Object.fromEntries(Object.entries(current).filter(([key]) => key !== id)))}>Remove from batch</button>
        </li>)}</ul>
        <button className={button} disabled={busy || dirty} type="button" onClick={() => void act(() => review("approve", batch))}>Approve selected content versions</button>
        <button className={button} disabled={busy || dirty} type="button" onClick={() => void act(() => review("reject", batch))}>Reject selected versions</button>
      </div>}
      <button className={button} disabled={busy || dirty} type="button" onClick={() => {
        setSpace(null); setDetail(null); setToken(""); setBatch({}); setValues({}); setCareerEdit(""); setCareerPick(""); setJob("");
        setPreview(null); setPdfPreview(null); setRewrite(null); setWorkflowId(""); setMessage(""); rewriteKey.current = null;
      }}>Lock resume preparation</button>
    </div>}
    <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
  </section>;
}
