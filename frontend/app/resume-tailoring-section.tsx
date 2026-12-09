"use client";

import { apiFetch } from "./session";

import { useEffect, useRef, useState } from "react";
import TailoringPolicyEditor from "./tailoring-policy-editor";
import type { FormEvent } from "react";

type Career = {
  id: string; version: number; name: string; template_id: string | null;
  preferences: Record<string, unknown>; slots: Record<string, string>;
};
type Entry = {
  id: string; job_id: string; career_id: string; version: number; job_title: string; company: string | null;
  career_name: string; status: "pending" | "preliminary_approved" | "rejected";
  template_version: number;
};
type Change = {
  slot: string; before: string; after: string; explanation: string; unsupported: boolean;
  kind: "added" | "removed" | "modified" | "unchanged";
  evidence: { entry_id: string; category: string; field: string; quote: string; sources: string[] }[];
};
type Detail = Entry & {
  current_version: number; changes: Change[]; options: Record<string, string[]>;
  history: { version: number; created: string }[]; keywords: string[]; missing: string[]; concerns: string[];
  fit_before: number; fit_after: number;
  policy: { scope: string; version: number } | null;
  policy_issues: string[]; stale_reasons: string[];
  metric_questions: { entry_id: string; quote: string; questions: string[] }[];
  against: number | null; comparison: Change[];
  scores: { before: number; after: number } | null;
  unsupported_slots: string[]; stale_evidence_slots: string[];
  layout: { before: string[]; after: string[]; order: string[]; allow_reorder: boolean; optional: string[] };
  render: { id: string; pages: number; page_limit: number; approved: boolean; current: boolean;
    checks: { text_extractable: boolean; missing_text_slots: string[]; page_limit_met: boolean; keywords_found: string[] } } | null;
};
type Space = {
  careers: Career[]; drafts: Entry[];
  more_drafts: boolean;
  templates: { id: string; name: string; version: number; is_default: boolean }[];
  shortlisted: { id: string; title: string | null; company: string | null }[];
};
type Rewrite = { slots: string[]; wording: string[][]; keywords: string[] };
type RenderSelection = { draft_id: string; version: number; render_id: string };
type Letter = {
  draft_id: string; version: number; text: string; status: string; render_id: string | null;
  issues: string[]; unsupported_paragraphs: number[]; evidence: Record<string, Change["evidence"]>;
};
const letterIssues: Record<string, string> = {
  target_information: "Keep the job-specific opening with the title and company.",
  confirmed_evidence: "Include at least one confirmed statement.",
  unsupported_wording: "Use the confirmed wording below for factual statements.",
  listing_changed: "The listing changed. Prepare documents for the updated job.",
  stale_evidence: "Confirmed evidence changed. Review the evidence and regenerate the draft.",
};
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

export default function ResumeTailoringSection() {
  const [space, setSpace] = useState<Space | null>(null);
  const [draftOffset, setDraftOffset] = useState(0);
  const [careerEdit, setCareerEdit] = useState("");
  const [careerPick, setCareerPick] = useState("");
  const [job, setJob] = useState("");
  const [detail, setDetail] = useState<Detail | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [batch, setBatch] = useState<Record<string, number>>({});
  const [renderBatch, setRenderBatch] = useState<RenderSelection[]>([]);
  const [letterBatch, setLetterBatch] = useState<RenderSelection[]>([]);
  const [requestedDraft, setRequestedDraft] = useState("");
  const [letter, setLetter] = useState<Letter | null>(null);
  const [letterText, setLetterText] = useState("");
  const [letterPdf, setLetterPdf] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [pdfPreview, setPdfPreview] = useState<string | null>(null);
  const [priorPdf, setPriorPdf] = useState<string | null>(null);
  const [confirmDeletion, setConfirmDeletion] = useState(false);
  const [rewrite, setRewrite] = useState<Rewrite | null>(null);
  const [workflowId, setWorkflowId] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const rewriteKey = useRef<string | null>(null);
  const career = space?.careers.find((item) => item.id === careerEdit);
  const historical = detail && detail.version !== detail.current_version;
  const dirty = detail?.changes.some((item) => item.after !== values[item.slot]) ?? false;
  const letterDirty = !!letter && letter.text !== letterText;
  const draftPath = detail ? "/drafts/" + detail.id : "";
  const rendered = detail?.render;
  const draftGroups = new Map<string, Entry[]>();
  for (const item of space?.drafts ?? []) {
    const careerName = space?.careers.find((profile) => profile.id === item.career_id)?.name ?? item.career_name;
    const group = careerName + " · " + (item.company ?? "Unknown employer");
    draftGroups.set(group, [...(draftGroups.get(group) ?? []), item]);
  }

  useEffect(() => () => {
    if (pdfPreview) URL.revokeObjectURL(pdfPreview);
  }, [pdfPreview]);
  useEffect(() => () => {
    if (priorPdf) URL.revokeObjectURL(priorPdf);
  }, [priorPdf]);
  useEffect(() => () => {
    if (letterPdf) URL.revokeObjectURL(letterPdf);
  }, [letterPdf]);

  useEffect(() => {
    function prepared(event: Event) {
      const key = (event as CustomEvent<string>).detail;
      if (/^[\da-f-]{36}$/i.test(key)) setRequestedDraft(key);
    }
    window.addEventListener("friday:open-prepared-draft", prepared);
    return () => window.removeEventListener("friday:open-prepared-draft", prepared);
  }, []);

  useEffect(() => {
    if (!space || !requestedDraft || busy || dirty || letterDirty) return;
    setRequestedDraft("");
    void act(() => change("/drafts/" + requestedDraft));
  }, [space, requestedDraft, busy, dirty, letterDirty]);

  async function request<T>(path = "", method = "GET", body?: object, service = "tailoring"): Promise<T> {
    const response = await apiFetch("/api/" + service + path, {
      method, cache: "no-store",
      headers: { ...(body ? { "Content-Type": "application/json" } : {}) },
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

  async function refresh(offset = draftOffset) {
    const data = await request<Space>(offset ? "?draft_offset=" + offset : "");
    setSpace(data);
    setDraftOffset(offset);
    setCareerPick((current) => current || data.careers[0]?.id || "");
  }

  function show(item: Detail | null) {
    setDetail(item);
    setValues(Object.fromEntries(item?.changes.map((row) => [row.slot, row.after]) ?? []));
    setPreview(null); setRewrite(null); setWorkflowId(""); rewriteKey.current = null;
    setPdfPreview(null); setPriorPdf(null); setConfirmDeletion(false);
    if (item?.id !== detail?.id || item?.version !== item?.current_version) showLetter(null);
  }

  function showLetter(item: Letter | null) {
    setLetter(item);
    setLetterText(item?.text ?? "");
    setLetterPdf(null);
  }

  async function change(path: string, method = "GET", payload?: object) {
    show(await request<Detail>(path, method, payload));
    if (method !== "GET") await refresh(method === "POST" && (path === "/drafts" || path.endsWith("/duplicate")) ? 0 : draftOffset);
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
  const stale = !!detail?.stale_reasons?.length;
  const blocked = !!detail?.changes.some((item) => item.unsupported) || !!detail?.policy_issues?.length || stale;
  const overflow = !!rendered && rendered.pages > rendered.page_limit;
  const textFailed = !!rendered && (!rendered.checks.text_extractable || !!rendered.checks.missing_text_slots.length);
  const canApproveRender = !!detail && !!rendered?.current && !overflow && !textFailed && !blocked
    && !detail.stale_evidence_slots.length && !!pdfPreview && detail.status === "preliminary_approved";

  async function file(path: string) {
    const response = await apiFetch("/api/tailoring" + path, {
      cache: "no-store",
    });
    if (!response.ok) {
      const result = await response.json().catch(() => ({}));
      throw new Error(result.detail || "The generated file could not be loaded.");
    }
    return response.blob();
  }

  async function comparePdfs() {
    if (!detail) return;
    const baseline = await file(draftPath + "/comparison-pdf?version="
      + (detail.against ?? detail.version) + (detail.against === null ? "&original=true" : ""));
    const tailored = await file(rendered
      ? draftPath + "/renders/" + rendered.id + "/pdf" + versionQuery
      : draftPath + "/comparison-pdf" + versionQuery);
    setPriorPdf(URL.createObjectURL(baseline));
    setPdfPreview(URL.createObjectURL(tailored));
  }

  async function renderFile(kind: "pdf" | "tex", download = false) {
    if (!rendered || !detail) return;
    const blob = await file(draftPath + "/renders/" + rendered.id + "/" + kind + versionQuery);
    const url = URL.createObjectURL(blob);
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

  async function reviewRendered(decision: "approve" | "reject", drafts: RenderSelection[]) {
    await request("/render-review", "POST", { decision, drafts });
    setRenderBatch((current) => current.filter((item) => !drafts.some((scope) => scope.draft_id === item.draft_id)));
    if (detail && drafts.some((item) => item.draft_id === detail.id)) await change(draftPath);
    setMessage(decision === "approve" ? "Approved the selected PDFs." : "Rejected the selected PDFs.");
  }

  async function changeLetter(path = "", method = "GET", payload?: object) {
    showLetter(await request<Letter>(draftPath + "/letter" + path, method, payload));
  }

  async function reviewLetters(decision: "approve" | "reject", drafts: RenderSelection[]) {
    await request("/letter-review", "POST", { decision, drafts });
    setLetterBatch((current) => current.filter((item) => !drafts.some((scope) => scope.draft_id === item.draft_id)));
    if (detail && drafts.some((scope) => scope.draft_id === detail.id)) await changeLetter();
    setMessage(decision === "approve" ? "Approved the selected cover letters." : "Rejected the selected cover letters.");
  }

  const letterSelection = letter?.render_id
    ? { draft_id: letter.draft_id, version: letter.version, render_id: letter.render_id } : null;

  function moveSection(index: number, offset: number) {
    if (!detail) return;
    const order = [...detail.layout.order];
    [order[index], order[index + offset]] = [order[index + offset], order[index]];
    void act(() => change(draftPath, "PUT", { expected_version: detail.version, values: {}, section_order: order }));
  }

  return <section id="resume-tailoring" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
    <h2 className="text-2xl font-medium">Resume preparation</h2>
    {space === null ? <form className="mt-3 space-y-2" onSubmit={(event) => { event.preventDefault(); void act(refresh); }}>
      <button data-open-workspace className={button} type="submit" disabled={busy}>Open resume preparation</button>
    </form> : <div id="resume-drafts" className="mt-4 space-y-5">
      <TailoringPolicyEditor careers={space.careers} request={request} busy={busy || dirty || letterDirty}
        act={act} changed={async () => { if (detail) await change(draftPath); }} />
      {requestedDraft && (dirty || letterDirty) && <p role="status">Save or discard your edits to open the requested draft.</p>}
      <details id="career-profile-settings" className="space-y-3">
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
      {(draftOffset > 0 || space.more_drafts) && <div className="flex gap-2">
        <button className={button} type="button" disabled={busy || dirty || letterDirty || draftOffset === 0}
          onClick={() => void act(async () => { await refresh(draftOffset - 100); show(null); })}>Newer drafts</button>
        <button className={button} type="button" disabled={busy || dirty || letterDirty || !space.more_drafts}
          onClick={() => void act(async () => { await refresh(draftOffset + 100); show(null); })}>Older drafts</button>
      </div>}
      <label className="block max-w-xl">Resume draft<select className={input} disabled={busy || dirty || letterDirty} value={detail?.id ?? ""} onChange={(event) => {
        const id = event.target.value;
        if (id) void act(() => change("/drafts/" + id));
        else show(null);
      }}>
        <option value="">Choose a draft</option>{Array.from(draftGroups, ([label, drafts]) => <optgroup key={label} label={label}>
          {drafts.map((item) => <option value={item.id} key={item.id}>
            {item.job_title} · v{item.version} · {statusLabel[item.status]} · Draft {item.id.slice(0, 8)}
          </option>)}
        </optgroup>)}
      </select></label>
      {detail && <article className="resume-comparison space-y-4 rounded-lg border p-4">
        <div>
          <h3 className="font-medium">{detail.job_title} · {detail.company || "Unknown employer"}</h3>
          <p>{detail.career_name} · Resume version {detail.version} · Pinned template version {detail.template_version}</p>
          <p className="supporting-text">{statusLabel[detail.status]} · Content review is preliminary until rendered validation.</p>
        </div>
        <label>Version history<select className={input} disabled={busy || dirty || letterDirty} value={detail.version} onChange={(event) => {
          const version = event.target.value;
          void act(() => change(draftPath + "?version=" + version));
        }}>
          {detail.history.map((item) => <option key={item.version} value={item.version}>Version {item.version} · {new Date(item.created).toLocaleString()}</option>)}
        </select></label>
        <label>Compare against<select className={input} disabled={busy || dirty || letterDirty} value={detail.against ?? ""} onChange={(event) => {
          const against = event.target.value;
          void act(() => change(draftPath + versionQuery + (against ? "&against=" + against : "")));
        }}>
          <option value="">Original template content</option>
          {detail.history.filter((item) => item.version !== detail.version).map((item) =>
            <option key={item.version} value={item.version}>Version {item.version}</option>)}
        </select></label>
        <div className="flex flex-wrap gap-2">
          <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() =>
            change(draftPath + "/duplicate", "POST", { expected_version: detail.current_version, version: detail.version })
          )}>Duplicate this version as a new draft</button>
          {historical && <>
            <button className={button} type="button" disabled={busy} onClick={() => void act(() =>
              change(draftPath + "/restore", "POST", { expected_version: detail.current_version, version: detail.version })
            )}>Restore as a new version</button>
            <label className="profile-check"><input type="checkbox" checked={confirmDeletion} disabled={busy}
              onChange={(event) => setConfirmDeletion(event.target.checked)} />Confirm deletion of version {detail.version} and its render</label>
            <button className={button} type="button" disabled={busy || !confirmDeletion} onClick={() => void act(() =>
              change(draftPath + "/delete-version", "POST", { expected_version: detail.current_version, version: detail.version, confirm: true })
            )}>Delete historical version</button>
          </>}
        </div>
        {detail.scores && <p>FRIDAY estimated job fit · {detail.scores.before} to {detail.scores.after} out of 100.
          The estimate uses visible confirmed skills and FRIDAY&apos;s matching rules. Employer ATS scores are unavailable.</p>}
        <a className="underline" href="#resume-pdf-review">Jump to PDF comparison and exact approval</a>
        <p>Estimated keyword coverage moved from {detail.fit_before} to {detail.fit_after} of {detail.keywords.length} identified terms.</p>
        {detail.keywords.length > 0 && <p className="supporting-text">Job terms · {detail.keywords.join(", ")}</p>}
        {detail.missing.length > 0 && <p>Missing or unconfirmed qualifications · {detail.missing.join(", ")}</p>}
        {detail.concerns.length > 0 && <ul className="list-disc pl-5">{detail.concerns.map((item) => <li key={item}>{item}</li>)}</ul>}
        {detail.policy && <p>Tailoring policy revision {detail.policy.version} · {detail.policy.scope === "global" ? "Global" : "Career profile"}</p>}
        {[...(detail.stale_reasons ?? []), ...(detail.policy_issues ?? [])].map((issue) => <p role="alert" key={issue}>{issue}</p>)}
        {!!detail.metric_questions?.length && <details>
          <summary>Questions about missing metrics</summary>
          {detail.metric_questions.map((entry) => <div key={entry.entry_id} className="mt-2 space-y-2">
            <p>{entry.quote}</p>
            <ul className="list-disc pl-5">{entry.questions.map((question) => <li key={question}>{question}</li>)}</ul>
            <p className="supporting-text">Confirm measurements in the knowledge base for entry {entry.entry_id}.</p>
          </div>)}
        </details>}
        <p>Factual review · {detail.unsupported_slots.length || detail.stale_evidence_slots.length
          ? "Resolve unsupported wording or changed evidence before approval."
          : "Changed claims use confirmed evidence. Review retained original claims separately."}</p>
        {detail.stale_evidence_slots.length > 0 && <p role="alert">Evidence changed for {detail.stale_evidence_slots.join(", ")}.</p>}
        {detail.layout.before.join(",") !== detail.layout.after.join(",") &&
          <div className="rounded-lg border p-3">
            <p>Section layout changed within the template’s allowed settings.</p>
            <p>Before · {detail.layout.before.join(" → ") || "No visible sections"}</p>
            <p>After · {detail.layout.after.join(" → ") || "No visible sections"}</p>
          </div>}
        {!historical && detail.layout.allow_reorder && <details><summary>Reorder permitted sections</summary>
          <ol className="list-decimal pl-5">{detail.layout.order.map((name, index) => <li key={name}>
            {name}{" "}
            <button className="underline" type="button" disabled={busy || dirty || index === 0}
              onClick={() => moveSection(index, -1)} aria-label={`Move ${name} up`}>Move up</button>{" "}
            <button className="underline" type="button" disabled={busy || dirty || index === detail.layout.order.length - 1}
              onClick={() => moveSection(index, 1)} aria-label={`Move ${name} down`}>Move down</button>
          </li>)}</ol>
        </details>}
        {detail.against !== null && <details open>
          <summary>Changes since version {detail.against}</summary>
          {detail.comparison.filter((item) => item.kind !== "unchanged").map((item) => <div className="border-t py-2" key={item.slot}>
            <p><strong>{item.kind} · {item.slot}</strong> · {item.explanation}</p>
            {item.before && <p><del>{item.before}</del></p>}{item.after && <p><ins>{item.after}</ins></p>}
            {item.evidence.map((entry, index) => <p key={index}>{entry.quote} · Knowledge entry {entry.entry_id}
              {entry.sources.length > 0 && " · " + entry.sources.join(", ")}</p>)}
          </div>)}
          {detail.comparison.every((item) => item.kind === "unchanged") && <p>No visible wording changes.</p>}
        </details>}
        {detail.changes.map((item) => <div className="space-y-2 border-t pt-3" key={item.slot}>
          <h4 className="font-medium">{item.slot}{item.kind !== "unchanged" && " · " + item.kind}</h4>
          <div className="grid gap-3 md:grid-cols-2">
            <p className="supporting-text">Before<br />{(item.kind === "removed" || item.kind === "modified")
              ? <del>{item.before}</del> : item.before || "Empty"}</p>
            <label>After<input className={input} maxLength={4000} disabled={busy || !!historical} value={values[item.slot] ?? ""}
              onChange={(event) => { setValues({ ...values, [item.slot]: event.target.value }); setPreview(null); setPdfPreview(null); }} /></label>
          </div>
          {(item.kind === "modified" || item.kind === "added") && <p>Saved wording · <ins>{item.after}</ins></p>}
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
        <div id="resume-pdf-review" className="space-y-2 border-t pt-3">
          <h4 className="font-medium">Rendered resume</h4>
          {rendered && <p>{rendered.pages} {rendered.pages === 1 ? "page" : "pages"} · Limit {rendered.page_limit} · {
            rendered.approved ? "Rendered PDF approved" : !rendered.current ? "Earlier draft or template" : "PDF approval pending"
          }</p>}
          {overflow && <p role="alert">This PDF exceeds the page limit. Shorten or omit confirmed content, save a new version, and render it again.</p>}
          {rendered && <p>Formatting uses the pinned template. PDF text {textFailed ? "needs review" : "is extractable"}.
            Keywords in PDF · {rendered.checks.keywords_found.join(", ") || "None found"}.</p>}
          {rendered && detail.keywords.some((term) => !rendered.checks.keywords_found.includes(term)) &&
            <p>Job terms absent from PDF text · {detail.keywords.filter((term) => !rendered.checks.keywords_found.includes(term)).join(", ")}.</p>}
          {textFailed && <p role="alert">Review PDF text extraction{rendered?.checks.missing_text_slots.length
            ? " for " + rendered.checks.missing_text_slots.join(", ") : ""} before approval.</p>}
          <div className="flex flex-wrap gap-2">
            <button className={button} type="button" disabled={busy || dirty}
              onClick={() => void act(comparePdfs)}>Compare PDFs side by side</button>
            {!historical && <button className={button} type="button" disabled={busy || dirty || stale}
              onClick={() => void act(() => change(draftPath + "/render", "POST", { expected_version: detail.version }))}>Compile PDF</button>}
            {rendered && <>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("pdf"))}>Preview PDF</button>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("pdf", true))}>Download PDF</button>
              <button className={button} type="button" disabled={busy || dirty} onClick={() => void act(() => renderFile("tex", true))}>Download LaTeX</button>
              <button className={button} type="button" disabled={busy || dirty || !canApproveRender || rendered.approved}
                onClick={() => void act(() => change(draftPath + "/render/approve", "POST",
                  { expected_version: detail.version, render_id: rendered.id }))}>Approve this rendered PDF</button>
              <button className={button} type="button" disabled={busy || dirty || !canApproveRender || renderBatch.length >= 20}
                onClick={() => {
                  setRenderBatch([...renderBatch.filter((item) => item.draft_id !== detail.id),
                    { draft_id: detail.id, version: detail.version, render_id: rendered.id }]);
                  setMessage("The previewed PDF was added to the review batch.");
                }}>Mark PDF for batch review</button>
              {rendered.approved && <button className={button} type="button" disabled={busy || dirty}
                onClick={() => void act(() => reviewRendered("reject", [
                  { draft_id: detail.id, version: detail.version, render_id: rendered.id },
                ]))}>Revoke PDF approval</button>}
              {rendered.current && rendered.approved && !dirty && <a className="underline" href="#application-preparation"
                onClick={() => window.dispatchEvent(new CustomEvent("friday:prepare-application", {
                  detail: { id: detail.job_id, title: detail.job_title, company: detail.company },
                }))}>Open application for this job</a>}
            </>}
          </div>
          {pdfPreview && <div className="pdf-pair">
            {priorPdf && <div className="space-y-2"><h5>{detail.against === null ? "Original template" : "Version " + detail.against}</h5>
              <a className="underline text-sm" href={priorPdf} target="_blank" rel="noreferrer">Open baseline PDF separately</a>
              <iframe title="Baseline resume PDF" src={priorPdf} className="pdf-frame rounded-lg border" /></div>}
            <div className="space-y-2">{priorPdf && <h5>Tailored version {detail.version}</h5>}
              <a className="underline text-sm" href={pdfPreview} target="_blank" rel="noreferrer">Open tailored PDF separately</a>
              <iframe title="Rendered resume PDF" src={pdfPreview} className="pdf-frame rounded-lg border" /></div>
          </div>}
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
        {!historical && <section className="space-y-3 border-t pt-3" aria-label="Cover letter">
          <h4 className="font-medium">Cover letter</h4>
          {!letter ? <button className={button} type="button" disabled={busy || dirty}
            onClick={() => void act(() => changeLetter())}>Open cover letter</button> : <>
            <p>Cover letter version {letter.version} · {letter.status}{letter.render_id ? " · PDF ready" : " · PDF pending"}</p>
            {letter.issues.map((issue) => <p key={issue} role="alert">{letterIssues[issue] ?? issue}</p>)}
            {letter.unsupported_paragraphs.length > 0 && <p>Review paragraphs {letter.unsupported_paragraphs.join(", ")}.</p>}
            <label className="block">Cover letter draft
              <textarea className={input} value={letterText} rows={10} maxLength={6000} disabled={busy}
                onChange={(event) => { setLetterText(event.target.value); setLetterPdf(null); }} />
            </label>
            <details><summary>Confirmed statements and evidence</summary>
              <ul className="list-disc pl-5">{Object.entries(letter.evidence).map(([statement, evidence]) => <li key={statement}>
                <p>{statement}</p>
                <ul>{evidence.map((ref) => <li className="supporting-text" key={ref.entry_id + ref.field}>
                  {ref.quote} · Knowledge entry {ref.entry_id}
                  {ref.sources.length > 0 && " · " + ref.sources.join(", ")}
                </li>)}</ul>
              </li>)}</ul>
            </details>
            <div className="flex flex-wrap gap-2">
              <button className={button} type="button" disabled={busy || !letterDirty || !letterText.trim()} onClick={() =>
                void act(() => changeLetter("", "PUT", { expected_version: letter.version, text: letterText }))}>Save cover letter version</button>
              {letterDirty && <button className={button} type="button" disabled={busy} onClick={() => showLetter(letter)}>Discard cover letter edits</button>}
              <button className={button} type="button" disabled={busy || letterDirty} onClick={() =>
                void act(() => changeLetter("/regenerate", "POST", { expected_version: letter.version }))}>Regenerate cover letter</button>
              <button className={button} type="button" disabled={busy || letterDirty} onClick={() =>
                void act(() => changeLetter("/render", "POST", { expected_version: letter.version }))}>Compile cover letter PDF</button>
              {letterSelection && <>
                <button className={button} type="button" disabled={busy || letterDirty} onClick={() => void act(async () => {
                  const data = await file(draftPath + "/letter/" + letterSelection.render_id + "?version=" + letter.version);
                  setLetterPdf(URL.createObjectURL(data));
                })}>Preview cover letter PDF</button>
                <button className={button} type="button" disabled={busy || letterDirty || !letterPdf || !!letter.issues.length || letter.status === "approved"}
                  onClick={() => void act(() => reviewLetters("approve", [letterSelection]))}>Approve cover letter PDF</button>
                <button className={button} type="button" disabled={busy || letterDirty}
                  onClick={() => void act(() => reviewLetters("reject", [letterSelection]))}>Reject cover letter PDF</button>
                <button className={button} type="button" disabled={busy || letterDirty || !letterPdf || !!letter.issues.length || letterBatch.length >= 20}
                  onClick={() => setLetterBatch([...letterBatch.filter((item) => item.draft_id !== letter.draft_id), letterSelection])}>
                  Mark cover letter for batch review
                </button>
              </>}
            </div>
            {letterPdf && <div className="space-y-2">
              <a className="underline text-sm" href={letterPdf} target="_blank" rel="noreferrer">Open cover letter PDF separately</a>
              <iframe title="Cover letter PDF" src={letterPdf} className="pdf-frame rounded-lg border" />
            </div>}
          </>}
        </section>}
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
      {renderBatch.length > 0 && <div className="space-y-2">
        <h3 className="font-medium">Batch PDF review</h3>
        <ul className="list-disc pl-5">{renderBatch.map((scope) => <li key={scope.draft_id}>
          {space.drafts.find((item) => item.id === scope.draft_id)?.job_title ?? "Resume"} · v{scope.version}
          {" · Draft " + scope.draft_id.slice(0, 8) + " · PDF " + scope.render_id.slice(0, 8)}
          <button type="button" className="ml-2 underline" onClick={() =>
            setRenderBatch(renderBatch.filter((item) => item.draft_id !== scope.draft_id))}>Remove PDF from batch</button>
        </li>)}</ul>
        <button className={button} disabled={busy || dirty} type="button"
          onClick={() => void act(() => reviewRendered("approve", renderBatch))}>Approve selected PDFs</button>
        <button className={button} disabled={busy || dirty} type="button"
          onClick={() => void act(() => reviewRendered("reject", renderBatch))}>Reject selected PDFs</button>
      </div>}
      {letterBatch.length > 0 && <div className="space-y-2">
        <h3 className="font-medium">Batch cover letter review</h3>
        <ul className="list-disc pl-5">{letterBatch.map((scope) => <li key={scope.draft_id}>
          {space.drafts.find((item) => item.id === scope.draft_id)?.job_title ?? "Cover letter"} · v{scope.version}
          {" · Draft " + scope.draft_id.slice(0, 8) + " · PDF " + scope.render_id.slice(0, 8)}
          <button type="button" className="ml-2 underline" onClick={() =>
            setLetterBatch(letterBatch.filter((item) => item.draft_id !== scope.draft_id))}>Remove cover letter from batch</button>
        </li>)}</ul>
        <button className={button} disabled={busy || letterDirty} type="button"
          onClick={() => void act(() => reviewLetters("approve", letterBatch))}>Approve selected cover letters</button>
        <button className={button} disabled={busy || letterDirty} type="button"
          onClick={() => void act(() => reviewLetters("reject", letterBatch))}>Reject selected cover letters</button>
      </div>}
      <button className={button} disabled={busy || dirty || letterDirty} type="button" onClick={() => {
        setSpace(null); setDraftOffset(0); show(null); setBatch({}); setRenderBatch([]); setLetterBatch([]);
        setRequestedDraft(""); setCareerEdit(""); setCareerPick(""); setJob("");
        setMessage("");
      }}>Close resume preparation</button>
    </div>}
    <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
  </section>;
}
