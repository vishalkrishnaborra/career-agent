"use client";

import { apiFetch } from "./session";

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

type Issue = { kind: string; line: number; message: string };
type Section = { key: string; title: string };
type Inspection = {
  status: "ready" | "draft" | "blocked"; issues: Issue[]; slots: string[]; sections: Section[];
  suggestions: { key: string; start: number; end: number }[]; content_suggestions: number; can_group_headings: boolean;
};
type Snapshot = {
  name: string; description: string; page_limit: number; source: string; values: Record<string, string>;
  allow_reorder: boolean; optional_sections: string[]; section_order: string[] | null; included_sections: string[] | null;
  master?: { id: string; version: number } | null;
};
type MasterSummary = { id: string; version: number; name: string };
type Master = MasterSummary & { source: string; history: { version: number; created: string }[] };
type Summary = {
  id: string; name: string; description: string; page_limit: number; version: number; locked: boolean;
  is_default: boolean; status: "draft" | "ready"; updated_at: string;
};
type Details = Summary & {
  snapshot: Snapshot; inspection: Inspection; history: { version: number; created_at: string; status: Summary["status"] }[];
};
type Conversion = { source: string; values: Record<string, string>; inspection: Inspection };
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const sourceInput = input + " font-mono text-sm";
const sizeLimit = 256 * 1024;
const title = { ready: "Validated source", draft: "Conversion needed", blocked: "Blocked source" };
const dateLabel = (value: string) => new Date(value).toLocaleString();

function sourceOffset(source: string, selectionOffset: number) {
  let browserOffset = 0;
  let sourceOffset = 0;
  for (const [character] of source.matchAll(/\r\n|[\s\S]/gu)) {
    if (browserOffset >= selectionOffset) break;
    browserOffset += character === "\r\n" ? 1 : character.length;
    sourceOffset += character === "\r\n" ? 2 : 1;
  }
  return sourceOffset;
}

function Diagnostics({ issues }: { issues: Issue[] }) {
  return issues.length > 0 ? <ul className="list-disc space-y-1 pl-5">
    {issues.map((issue, index) => <li key={index}>Line {issue.line} · {issue.message}</li>)}
  </ul> : null;
}

export default function ResumeTemplateSection() {
  const [templates, setTemplates] = useState<Summary[] | null>(null);
  const [masters, setMasters] = useState<MasterSummary[]>([]);
  const [masterId, setMasterId] = useState("");
  const [masterView, setMasterView] = useState<Master | null>(null);
  const [selected, setSelected] = useState<Details | null>(null);
  const [requestedTemplate, setRequestedTemplate] = useState("");
  const [draft, setDraft] = useState<Snapshot | null>(null);
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [previewSource, setPreviewSource] = useState<string | null>(null);
  const [previewPdf, setPreviewPdf] = useState<string | null>(null);
  const [historyView, setHistoryView] = useState<Details | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [importName, setImportName] = useState("");
  const [copyName, setCopyName] = useState("");
  const [slotName, setSlotName] = useState("");
  const [autoItems, setAutoItems] = useState(false);
  const [groupHeadings, setGroupHeadings] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [issues, setIssues] = useState<Issue[]>([]);
  const sourceEditor = useRef<HTMLTextAreaElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const dirty = draft && selected && !selected.locked && JSON.stringify(draft) !== JSON.stringify(selected.snapshot);

  useEffect(() => () => { if (previewPdf) URL.revokeObjectURL(previewPdf); }, [previewPdf]);
  useEffect(() => {
    function select(event: Event) {
      const id = (event as CustomEvent<string>).detail;
      if (typeof id === "string" && /^[\da-f-]{36}$/i.test(id)) setRequestedTemplate(id);
    }
    window.addEventListener("friday:open-template", select);
    return () => window.removeEventListener("friday:open-template", select);
  }, []);
  useEffect(() => {
    if (!requestedTemplate || busy || dirty) return;
    setRequestedTemplate("");
    void run(async () => {
      await change("/" + requestedTemplate, "GET");
      setMasters(await request<MasterSummary[]>("/masters"));
    });
  }, [requestedTemplate, busy, dirty]);

  async function responseFor(path = "", method = "GET", payload?: object) {
    const response = await apiFetch("/api/templates" + path, {
      method, cache: "no-store",
      headers: { ...(payload ? { "Content-Type": "application/json" } : {}) },
      body: payload ? JSON.stringify(payload) : undefined,
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      if (Array.isArray(body.issues)) setIssues(body.issues);
      throw new Error(typeof body.detail === "string" ? body.detail : "The template request failed.");
    }
    return response;
  }

  async function request<T>(path = "", method = "GET", payload?: object): Promise<T> {
    return (await responseFor(path, method, payload)).json();
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    setIssues([]);
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "The template request failed."); }
    finally { setBusy(false); }
  }

  function show(details: Details) {
    setSelected(details);
    setDraft(details.snapshot);
    setInspection(details.inspection);
    setPreviewSource(null);
    setPreviewPdf(null);
    setHistoryView(null);
    setCopyName(details.name.slice(0, 95) + " copy");
    setSlotName("");
    setAutoItems(false);
    setGroupHeadings(false);
  }

  async function open() {
    const [items, masterList] = await Promise.all([request<Summary[]>(), request<MasterSummary[]>("/masters")]);
    const first = items.find((item) => item.is_default) ?? items.find((item) => item.status === "ready") ?? items[0];
    if (first) show(await request<Details>("/" + first.id));
    setTemplates(items);
    setMasters(masterList);
  }

  async function change(path: string, method: string, payload?: object) {
    show(await request<Details>(path, method, payload));
    setTemplates(await request<Summary[]>());
  }

  function changeDraft(properties: Partial<Snapshot>) {
    setDraft((current) => current && { ...current, ...properties });
    setPreviewSource(null);
    setPreviewPdf(null);
  }

  function importFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      if (!file || !/\.tex$/i.test(file.name) || !file.size || file.size > sizeLimit) {
        throw new Error("Choose a nonempty .tex file up to 256 KiB.");
      }
      let source: string;
      try { source = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await file.arrayBuffer()); }
      catch { throw new Error("Save the LaTeX source as UTF-8 and import it again."); }
      const submitter = (event.nativeEvent as SubmitEvent).submitter;
      if (submitter?.getAttribute("value") === "template") {
        await change("", "POST", { name: importName, source });
        setFile(null); setImportName("");
        if (fileInput.current) fileInput.current.value = "";
        setMessage("Working template imported. Review its syntax and editable slots.");
        return;
      }
      const replacement = masters.find((item) => item.id === masterId);
      const saved = await request<Master>("/masters" + (replacement ? "/" + replacement.id : ""),
        replacement ? "PUT" : "POST", { name: importName, source, ...(replacement ? { expected_version: replacement.version } : {}) });
      setMasters(await request<MasterSummary[]>("/masters"));
      setMasterId(saved.id);
      setMasterView(saved);
      setFile(null);
      setImportName("");
      if (fileInput.current) fileInput.current.value = "";
      setMessage("Master saved privately. Build or replace its working template when ready.");
    });
  }

  function inspect() {
    if (!draft) return;
    void run(async () => {
      const report = await request<Inspection>("/inspect", "POST", { source: draft.source });
      setInspection(report);
      const sections = new Set(report.sections.map((section) => section.key));
      const optional = draft.optional_sections.filter((key) => sections.has(key));
      changeDraft({
        values: Object.fromEntries(report.slots.map((key) => [key, draft.values[key] ?? ""])),
        optional_sections: optional,
        ...(sections.size === 0 ? { allow_reorder: false } : {}),
        section_order: draft.section_order?.length === sections.size && draft.section_order.every((key) => sections.has(key)) ? draft.section_order : null,
        included_sections: draft.included_sections && [...sections].filter((key) =>
          !optional.includes(key) || draft.included_sections?.includes(key)),
      });
    });
  }

  function convert(selectionOnly: boolean) {
    if (!draft || !sourceEditor.current) return;
    const editor = sourceEditor.current;
    const range = {
      key: slotName.trim(), start: sourceOffset(draft.source, editor.selectionStart),
      end: sourceOffset(draft.source, editor.selectionEnd),
    };
    void run(async () => {
      if (selectionOnly && (!/^[a-z][a-z0-9_-]{0,39}$/.test(range.key) || range.start === range.end)) {
        throw new Error("Select literal text in the source and enter a unique lowercase slot name.");
      }
      const result = await request<Conversion>("/convert", "POST", {
        source: draft.source, values: draft.values, selections: selectionOnly ? [range] : [],
        auto_content: !selectionOnly && autoItems && !!inspection?.content_suggestions,
        auto_items: !selectionOnly && autoItems && !inspection?.content_suggestions,
        group_headings: !selectionOnly && groupHeadings,
      });
      changeDraft({ source: result.source, values: result.values });
      setInspection(result.inspection);
      setAutoItems(false);
      setGroupHeadings(false);
      setSlotName("");
      setMessage("Review the converted source and content slots before saving.");
    });
  }

  const sections = inspection?.sections ?? [];
  const order = draft?.section_order ?? sections.map((section) => section.key);
  const included = draft?.included_sections ?? order;
  const layoutChanged = !!(draft && selected && (
    draft.source !== selected.snapshot.source || draft.allow_reorder !== selected.snapshot.allow_reorder ||
    JSON.stringify(draft.optional_sections) !== JSON.stringify(selected.snapshot.optional_sections)
  ));
  const unavailable = busy || !selected || !draft;

  return <section id="resume-templates" aria-labelledby="resume-template-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
    <h2 id="resume-template-title" className="text-2xl font-medium">Resume templates</h2>
    {templates === null ? <form className="mt-3 space-y-2" onSubmit={(event) => { event.preventDefault(); void run(open); }}>
      <button className={button} disabled={busy} type="submit">Open resume templates</button>
    </form> : <div className="mt-4 space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <label className="min-w-56 flex-1">Template
          <select className={input} value={selected?.id ?? ""} disabled={busy || !!dirty || templates.length === 0}
            onChange={(event) => {
              const id = event.target.value;
              void run(async () => show(await request<Details>("/" + id)));
            }}>
            <option value="" disabled>Choose a template</option>
            {templates.map((item) => <option key={item.id} value={item.id}>
              {item.name}{item.is_default ? " · Default" : ""}{item.locked ? " · Locked" : ""}{item.status === "draft" ? " · Draft" : ""}
            </option>)}
          </select>
        </label>
        <button className={button} type="button" disabled={busy || !!dirty} onClick={() => {
          setTemplates(null); setSelected(null); setDraft(null); setInspection(null);
          setPreviewSource(null); setPreviewPdf(null); setHistoryView(null); setFile(null); setImportName(""); setCopyName("");
          setSlotName(""); setMessage(""); setIssues([]);
          setMasters([]); setMasterId(""); setMasterView(null);
        }}>Close template workspace</button>
      </div>
      {dirty && <p className="supporting-text">Unsaved edits <button className="underline" type="button" disabled={busy}
        onClick={() => { if (selected) show(selected); }}>Discard edits</button></p>}
      <details className="space-y-3">
        <summary className="font-medium">Master resumes and LaTeX import</summary>
        <div className="flex flex-wrap items-end gap-2">
          <label>Saved master<select className={input} value={masterId} disabled={busy || !!dirty} onChange={(event) => {
            setMasterId(event.target.value); setMasterView(null);
          }}>
            <option value="">New master resume</option>
            {masters.map((item) => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}
          </select></label>
          <button className={button} type="button" disabled={busy || !masterId || !!dirty}
            onClick={() => void run(async () => setMasterView(await request<Master>("/masters/" + masterId)))}>Load saved master</button>
        </div>
        <form className="grid items-end gap-2 md:grid-cols-3" onSubmit={importFile}>
          <label>LaTeX source file<input ref={fileInput} className={input} type="file" accept=".tex" required disabled={busy || !!dirty}
            onChange={(event) => {
              const chosen = event.target.files?.[0] ?? null;
              setFile(chosen);
              if (chosen) setImportName(chosen.name.replace(/\.tex$/i, "").slice(0, 100));
            }} /></label>
          <label>Master name<input className={input} required maxLength={100} disabled={busy || !!dirty}
            value={importName} onChange={(event) => setImportName(event.target.value)} /></label>
          <button className={button} type="submit" disabled={busy || !!dirty}>{masterId ? "Replace master with .tex file" : "Import master .tex file"}</button>
          <button className={button} type="submit" value="template" disabled={busy || !!dirty}>Import a working template</button>
        </form>
        {masterView && <div className="space-y-2">
          <p>{masterView.name} · Master revision {masterView.version}</p>
          <button className={button} type="button" disabled={busy || !!dirty}
            onClick={() => void run(async () => {
              await change("/masters/" + masterView.id + "/working-template", "POST", { expected_version: masterView.version });
              setMessage("Working template saved. Review the content slots and PDF before locking it.");
            })}>Open or convert working template</button>
          {selected && !selected.locked && <button className={button} type="button" disabled={busy || !!dirty}
            onClick={() => void run(async () => {
              const result = await request<Conversion>("/convert", "POST", { source: masterView.source, auto_content: true });
              changeDraft({ source: result.source, master: { id: masterView.id, version: masterView.version }, values: result.values,
                page_limit: 1, section_order: null, included_sections: null, optional_sections: [], allow_reorder: false });
              setInspection(result.inspection);
              setMessage("Master converted in the working copy. Review and save it as a new template revision.");
            })}>Load master into selected template</button>}
          <details><summary>Master source and revision history</summary>
            <label>Master revision<select className={input} value={masterView.version} onChange={(event) => {
              const version = event.target.value;
              void run(async () => setMasterView(await request<Master>("/masters/" + masterView.id + "?version=" + version)));
            }}>{masterView.history.map((row) => <option value={row.version} key={row.version}>Version {row.version} · {dateLabel(row.created)}</option>)}</select></label>
            <textarea aria-label="Original master LaTeX" className={sourceInput} readOnly rows={8} value={masterView.source} />
          </details>
        </div>}
        <button className={button} type="button" disabled={busy || !!dirty} onClick={() => void run(async () => {
          await change("/example", "POST");
          setMessage("Synthetic template added.");
        })}>Add synthetic example</button>
      </details>
      {selected && draft && <div className="space-y-4 border-t pt-4">
        <div className="space-y-2">
          <h3 className="font-medium">{selected.name} · Version {selected.version}</h3>
          {draft.master && <p className="supporting-text">Linked master revision {draft.master.version}</p>}
          <p className="supporting-text">{title[selected.status]} · {selected.locked ? "Locked" : "Editable"}{selected.is_default ? " · Default" : ""}</p>
          <div className="flex flex-wrap gap-2">
            <button className={button} type="button" disabled={unavailable || !!dirty || selected.status === "draft"} onClick={() => void run(async () => {
              await change("/" + selected.id + "/lock", "PUT", { locked: !selected.locked, expected_version: selected.version });
            })}>{selected.locked ? "Unlock template" : "Lock template"}</button>
            <button className={button} type="button" disabled={unavailable || !!dirty || selected.status === "draft"} onClick={() => void run(async () => {
              await request("/default", "PUT", { template_id: selected.is_default ? null : selected.id, expected_version: selected.version });
              setTemplates(await request<Summary[]>());
              show(await request<Details>("/" + selected.id));
            })}>{selected.is_default ? "Clear default" : "Make default"}</button>
            {previewPdf && !selected.locked && !selected.is_default && !templates.some((item) => item.is_default) &&
              <button className={button} type="button" disabled={busy || !!dirty} onClick={() => void run(async () => {
                const locked = await request<Details>("/" + selected.id + "/lock", "PUT", {
                  locked: true, expected_version: selected.version,
                });
                show(locked);
                await request("/default", "PUT", { template_id: locked.id, expected_version: locked.version, only_if_unset: true });
                await open();
                setMessage("The reviewed layout is locked and is now the default.");
              })}>Lock the previewed template and make it default</button>}
          </div>
        </div>
        <fieldset className="grid gap-3 md:grid-cols-3" disabled={busy || selected.locked}>
          <legend className="font-medium">Template properties</legend>
          <label>Name<input className={input} maxLength={100} value={draft.name} onChange={(event) => changeDraft({ name: event.target.value })} /></label>
          <label>Description<input className={input} maxLength={1200} value={draft.description} onChange={(event) => changeDraft({ description: event.target.value })} /></label>
          <label>Page limit<input className={input} type="number" min={1} max={10} value={draft.page_limit}
            onChange={(event) => changeDraft({ page_limit: Number(event.target.value) })} /></label>
        </fieldset>
        <details className="space-y-3">
          <summary className="font-medium">LaTeX source and conversion</summary>
          <label className="block">Layout source<textarea ref={sourceEditor} className={sourceInput} rows={16}
            spellCheck={false} readOnly={selected.locked} disabled={busy} value={draft.source} onChange={(event) => {
              changeDraft({ source: event.target.value });
              setInspection(null);
            }} /></label>
          <button className={button} type="button" disabled={busy || selected.locked} onClick={inspect}>Inspect source</button>
          {inspection && <>
            <p>{title[inspection.status]}</p>
            {inspection.status === "draft" && inspection.issues.length === 0 && <p className="supporting-text">Add at least one content slot to complete conversion.</p>}
            <Diagnostics issues={inspection.issues} />
          </>}
          {!selected.locked && <fieldset className="space-y-3" disabled={busy}>
            <legend className="font-medium">Guided conversion</legend>
            <p className="supporting-text">Highlight literal text in the source above to turn it into a slot. Keep the braces and formatting commands around the text.</p>
            <div className="flex flex-wrap items-end gap-2">
              <label>New slot name<input className={input} maxLength={40} placeholder="candidate-name"
                value={slotName} onChange={(event) => setSlotName(event.target.value)} /></label>
              <button className={button} type="button" onClick={() => convert(true)}>Map selected text</button>
            </div>
            {inspection && <div className="space-y-2">
              <label className="profile-check"><input type="checkbox" checked={autoItems}
                disabled={!(inspection.content_suggestions || inspection.suggestions.length)}
                onChange={(event) => setAutoItems(event.target.checked)} />Map {inspection.content_suggestions || inspection.suggestions.length} suggested content slots</label>
              <label className="profile-check"><input type="checkbox" checked={groupHeadings} disabled={!inspection.can_group_headings}
                onChange={(event) => setGroupHeadings(event.target.checked)} />Group standalone section headings</label>
              <button className={button} type="button" disabled={!autoItems && !groupHeadings} onClick={() => convert(false)}>Apply suggested mappings</button>
            </div>}
            <p className="supporting-text">Complex layouts may need manual edits. See the documented slot and section markers when automatic mapping is unavailable.</p>
          </fieldset>}
        </details>
        {inspection && inspection.slots.length > 0 && <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
          <legend className="font-medium">{selected.locked ? "Preview content" : "Content slots"}</legend>
          {inspection.slots.map((key) => <label key={key} className="block">{key}<input className={input} maxLength={4000}
            value={draft.values[key] ?? ""} onChange={(event) => changeDraft({ values: { ...draft.values, [key]: event.target.value } })} /></label>)}
        </fieldset>}
        {sections.length > 0 && <fieldset className="space-y-2" disabled={busy}>
          <legend className="font-medium">{selected.locked ? "Preview sections" : "Section settings"}</legend>
          {!selected.locked && <label className="profile-check"><input type="checkbox" checked={draft.allow_reorder} onChange={(event) => {
            changeDraft({ allow_reorder: event.target.checked, ...(event.target.checked ? {} : { section_order: null }) });
          }} />Allow reordering this section group</label>}
          <ol className="space-y-2">
            {order.map((key, index) => {
              const section = sections.find((item) => item.key === key);
              if (!section) return null;
              const optional = draft.optional_sections.includes(key);
              return <li key={key} className="flex flex-wrap items-center gap-3 rounded-lg border p-2">
                <strong>{section.title}</strong>
                {!selected.locked && <label className="profile-check"><input type="checkbox" checked={optional}
                  onChange={(event) => changeDraft({
                    optional_sections: event.target.checked ? [...draft.optional_sections, key] : draft.optional_sections.filter((item) => item !== key),
                    included_sections: event.target.checked || included.includes(key) ? draft.included_sections : [...included, key],
                  })} />Optional · {key}</label>}
                <label className="profile-check"><input type="checkbox" checked={included.includes(key)} disabled={!optional}
                  onChange={(event) => changeDraft({ included_sections: event.target.checked ? [...included, key] : included.filter((item) => item !== key) })} />Include</label>
                {draft.allow_reorder && ([-1, 1] as const).map((direction) => <button key={direction} className={button} type="button"
                  aria-label={`Move ${section.title} ${direction < 0 ? "up" : "down"}`}
                  disabled={index + direction < 0 || index + direction >= order.length} onClick={() => {
                    const moved = [...order];
                    [moved[index], moved[index + direction]] = [moved[index + direction], moved[index]];
                    changeDraft({ section_order: moved });
                  }}>{direction < 0 ? "Up" : "Down"}</button>)}
              </li>;
            })}
          </ol>
        </fieldset>}
        <div className="flex flex-wrap gap-2">
          <button className={button} type="button" disabled={busy || selected.locked || !dirty || !inspection || inspection.status === "blocked"} onClick={() => void run(async () => {
            await change("/" + selected.id, "PUT", { ...draft, expected_version: selected.version });
            setMessage("New template version saved.");
          })}>Save version</button>
          <button className={button} type="button" disabled={busy || selected.status !== "ready" || layoutChanged} onClick={() => void run(async () => {
            const result = await request<{ source: string }>("/" + selected.id + "/preview?version=" + selected.version, "POST", {
              values: draft.values, section_order: draft.section_order, included_sections: draft.included_sections,
            });
            setPreviewSource(result.source);
          })}>Preview composed LaTeX</button>
          <button className={button} type="button" disabled={busy || selected.status !== "ready" || !!dirty} onClick={() => void run(async () => {
            const response = await responseFor("/" + selected.id + "/preview-pdf?version=" + selected.version);
            setPreviewPdf(URL.createObjectURL(await response.blob()));
          })}>Preview saved PDF</button>
        </div>
        {previewPdf && <div className="space-y-2">
          <a className="underline text-sm" href={previewPdf} target="_blank" rel="noreferrer">Open template PDF separately</a>
          <iframe title="Saved template PDF" src={previewPdf} className="pdf-frame rounded border" />
          <button className={button} type="button" onClick={() => setPreviewPdf(null)}>Close PDF preview</button>
        </div>}
        {previewSource !== null && <div className="space-y-2">
          <label className="block">Composed source<textarea className={sourceInput} readOnly rows={10} value={previewSource} /></label>
          <button className={button} type="button" onClick={() => setPreviewSource(null)}>Close source preview</button>
        </div>}
        <details className="space-y-3">
          <summary className="font-medium">Duplicate and version history</summary>
          <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
            event.preventDefault();
            void run(() => change("/" + selected.id + "/duplicate", "POST", { name: copyName, expected_version: selected.version }));
          }}>
            <label>Duplicate name<input className={input} maxLength={100} value={copyName} required
              onChange={(event) => setCopyName(event.target.value)} /></label>
            <button className={button} type="submit" disabled={busy || !!dirty}>Duplicate saved version</button>
          </form>
          <ul className="space-y-2">
            {selected.history.map((item) => <li key={item.version} className="flex flex-wrap items-center gap-2">
              <span>Version {item.version} · {dateLabel(item.created_at)} · {title[item.status]}</span>
              {item.version < selected.version && <button className={button} type="button" disabled={busy}
                onClick={() => void run(async () => setHistoryView(await request<Details>("/" + selected.id + "/versions/" + item.version)))}>
                View version {item.version}</button>}
            </li>)}
          </ul>
          {historyView && <div className="space-y-2">
            <p>Version {historyView.version} · {historyView.name} · Page limit {historyView.page_limit}</p>
            <label className="block">Historical layout source<textarea className={sourceInput} readOnly rows={8} value={historyView.snapshot.source} /></label>
            <button className={button} type="button" onClick={() => setHistoryView(null)}>Close historical version</button>
            <button className={button} type="button" disabled={busy || selected.locked || !!dirty} onClick={() => void run(async () => {
              await change("/" + selected.id + "/versions/" + historyView.version + "/restore", "POST", { expected_version: selected.version });
              setMessage("Historical snapshot restored as a new version.");
            })}>Restore as new version</button>
          </div>}
        </details>
      </div>}
    </div>}
    <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    <Diagnostics issues={issues} />
  </section>;
}
