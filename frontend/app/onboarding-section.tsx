"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { uploadEvidence } from "./document-upload";
import { apiFetch } from "./session";

type Mode = "remote" | "hybrid" | "on_site";
type Decision = "approve" | "reject";
type Fields = { full_name: string; name_from_resume: boolean; emails: string[]; country: string;
  roles: string[]; employment: string[]; work_modes: Mode[] };
type Editor = {
  fields: Fields;
  candidates: { candidate_id: string; field: string; value: unknown }[];
  evidence: { entry_id: string; category: string; data: Record<string, unknown> }[];
  has_confirmed_evidence: boolean;
  complete: boolean;
};
type Master = { id: string; version: number; name: string };

const categories = [["resume", "Resume"], ["certificate", "Certificate"], ["transcript", "Transcript"],
  ["project_report", "Project report"], ["experience_letter", "Experience letter"], ["other", "Other"]];
const modes: [Mode, string][] = [["remote", "Remote"], ["hybrid", "Hybrid"], ["on_site", "On site"]];
const input = "mt-1 block w-full rounded-lg border p-2";
const button = "retry-button rounded-lg border px-3 py-2";
const primary = "profile-save rounded-lg border px-4 py-2";
const skill = (item: Editor["candidates"][number]) => item.field === "professional.skills" && typeof item.value === "string";
const text = (value: unknown) => typeof value === "string" ? value : JSON.stringify(value, null, 2);
const split = (value: string) => value.split(/[,\n]/).map((item) => item.trim()).filter(Boolean);
const label = (value: string) => value.replaceAll("_", " ").replace(/^./, (char) => char.toUpperCase());

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await apiFetch(path, {
    method: body === undefined ? "GET" : "POST",
    ...(body !== undefined && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    cache: "no-store",
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check the information and try again.");
  return result;
}

export default function OnboardingSection() {
  const [editor, setEditor] = useState<Editor | null>(null);
  const [decisions, setDecisions] = useState<Record<string, Decision | undefined>>({});
  const [names, setNames] = useState<Record<string, string>>({});
  const [changes, setChanges] = useState<Record<string, Record<string, unknown>>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [masters, setMasters] = useState<Master[]>([]);
  const [loadCount, setLoadCount] = useState(0);

  async function load() {
    const result = await request<Editor>("/api/onboarding/editor");
    setEditor(result);
    setDecisions({});
    setNames({});
    setChanges({});
    setLoadCount((count) => count + 1);
  }

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await work(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Onboarding could not be updated."); }
    finally { setBusy(false); }
  }

  const skills = editor?.candidates.filter(skill) ?? [];
  const other = editor?.candidates.filter((item) => !skill(item) && item.field !== "personal.email_addresses") ?? [];
  const pendingIds = [...[...skills, ...other].map((item) => item.candidate_id),
    ...(editor?.evidence.map((item) => item.entry_id) ?? [])];
  const undecided = pendingIds.filter((id) => !decisions[id]).length;

  function bulk(decision?: Decision, onlyUndecided = false) {
    setDecisions((previous) => ({
      ...previous,
      ...Object.fromEntries(skills.filter((item) => !onlyUndecided || !previous[item.candidate_id])
        .map((item) => [item.candidate_id, decision])),
    }));
  }

  function decisionControls(id: string) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <label className="inline-flex min-h-9 items-center gap-2">
          <input type="checkbox" checked={decisions[id] === "approve"}
            onChange={(event) => setDecisions({ ...decisions, [id]: event.target.checked ? "approve" : undefined })} />
          Confirm
        </label>
        <button type="button" className={button} aria-pressed={decisions[id] === "reject"}
          onClick={() => setDecisions({ ...decisions, [id]: decisions[id] === "reject" ? undefined : "reject" })}>
          {decisions[id] === "reject" ? "Undo removal" : "Remove"}
        </button>
      </div>
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editor) return;
    if (undecided) {
      setMessage("Confirm or remove every item before saving.");
      return;
    }
    const form = new FormData(event.currentTarget);
    if (!form.getAll("work_modes").length) {
      setMessage("Choose at least one work mode.");
      return;
    }
    const emails = split(String(form.get("emails")));
    await run(async () => {
      await request("/api/onboarding/editor", {
        confirmed: true, full_name: form.get("full_name"), emails,
        country: form.get("country"), roles: split(String(form.get("roles"))),
        employment: split(String(form.get("employment"))), work_modes: form.getAll("work_modes"),
        additional_skill: form.get("additional_skill"),
        candidates: editor.candidates.map(({ candidate_id, field, value }) => ({
          candidate_id, decision: field === "personal.email_addresses" ?
            (emails.some((email) => email.toLowerCase() === String(value).toLowerCase()) ? "approve" : "reject") :
            decisions[candidate_id],
          ...(decisions[candidate_id] === "approve" && names[candidate_id] !== undefined && { skill_name: names[candidate_id].trim() }),
        })),
        evidence: editor.evidence.map(({ entry_id, data }) => ({
          entry_id, decision: decisions[entry_id],
          ...(decisions[entry_id] === "approve" && changes[entry_id] && {
            data: Object.fromEntries(Object.entries(changes[entry_id]).map(([key, value]) => [
              key, typeof value === "string" && data[key] !== null && typeof data[key] === "object"
                ? JSON.parse(value) : value,
            ])),
          }),
        })),
      });
      setEditor(null);
      setDecisions({});
      setNames({});
      setChanges({});
      setMessage("Onboarding confirmed.");
      window.dispatchEvent(new Event("friday-onboarding-confirmed"));
    });
  }

  function editEvidence(entry: Editor["evidence"][number], key: string, value: unknown) {
    setChanges((previous) => ({
      ...previous, [entry.entry_id]: { ...(previous[entry.entry_id] ?? entry.data), [key]: value },
    }));
  }

  return (
    <section id="onboarding" aria-labelledby="onboarding-title" className="info-panel mt-5 min-w-0 rounded-2xl border p-4 md:p-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="onboarding-title" className="text-2xl font-medium">Guided onboarding</h2>
        {editor && <button className={button} disabled={busy} type="button" onClick={() => {
          setEditor(null);
          setDecisions({});
          setNames({});
          setChanges({});
          setMessage("");
        }}>Close review</button>}
      </div>
      {!editor && <button type="button" className={primary + " mt-4"} disabled={busy}
        onClick={() => void run(load)}>{busy ? "Opening…" : "Open onboarding"}</button>}
      {editor?.complete && (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <p>Onboarding is complete.</p>
          <button type="button" className={button} onClick={() => setEditor({ ...editor, complete: false })}>Review details</button>
        </div>
      )}
      {editor && !editor.complete && <>
        <p className="supporting-text mt-2">Fill in what’s missing, then confirm the skills and evidence you want to keep.</p>
        <form className="mt-5 space-y-7" key={loadCount} onSubmit={(event) => void submit(event)}>
          <fieldset disabled={busy} className="space-y-6">
            <fieldset>
              <legend className="font-medium">Required information</legend>
              <div className="mt-2 grid gap-3 sm:grid-cols-2">
                <label>Full name<input className={input} name="full_name" autoComplete="name" required defaultValue={editor.fields.full_name} /></label>
                <label>Email addresses<input className={input} name="emails" type="email" multiple required defaultValue={editor.fields.emails.join(", ")} /></label>
                <label>Country of residence<input className={input} name="country" autoComplete="country-name" required defaultValue={editor.fields.country} /></label>
                <label>Target roles <span className="supporting-text">(comma separated)</span><input className={input} name="roles" required defaultValue={editor.fields.roles.join(", ")} /></label>
                <label>Employment types <span className="supporting-text">(comma separated)</span><input className={input} name="employment" required defaultValue={editor.fields.employment.join(", ")} /></label>
              </div>
              {editor.fields.name_from_resume && <p className="supporting-text mt-2">Check the name prefilled from your resume.</p>}
              {editor.candidates.some((item) => item.field === "personal.email_addresses") &&
                <p className="supporting-text mt-2">Check the email field against your resume. Keep only the addresses you want to use.</p>}
              <fieldset className="mt-3">
                <legend>Work modes</legend>
                <div className="flex flex-wrap gap-4">
                  {modes.map(([value, title]) => <label key={value} className="inline-flex min-h-9 items-center gap-2">
                    <input type="checkbox" name="work_modes" value={value} defaultChecked={editor.fields.work_modes.includes(value)} />{title}
                  </label>)}
                </div>
              </fieldset>
            </fieldset>

            {skills.length > 0 && <fieldset>
              <legend className="font-medium">Extracted skills</legend>
              <p className="supporting-text mt-1">Selected skills will be confirmed together when you save.</p>
              <div className="my-2 flex flex-wrap gap-2">
                <button type="button" className={button} onClick={() => bulk("approve")}>Select all</button>
                <button type="button" className={button} onClick={() => bulk()}>Deselect all</button>
                <button type="button" className={button} onClick={() => bulk("reject", true)}>Remove unselected skills</button>
              </div>
              <ul className="grid gap-x-4 sm:grid-cols-2 lg:grid-cols-3">
                {skills.map((item) => {
                  const id = item.candidate_id;
                  return <li key={id} className="flex min-w-0 items-center gap-2">
                    <label className="flex min-h-10 items-center">
                      <input type="checkbox" aria-label={"Confirm " + text(item.value)} checked={decisions[id] === "approve"}
                        onChange={(event) => setDecisions({ ...decisions, [id]: event.target.checked ? "approve" : undefined })} />
                    </label>
                    <input aria-label={"Edit " + text(item.value)} className="min-w-0 flex-1 rounded border px-2 py-1"
                      value={names[id] ?? text(item.value)} required={decisions[id] === "approve"} disabled={decisions[id] === "reject"}
                      onChange={(event) => setNames({ ...names, [id]: event.target.value })} />
                    <button type="button" className="min-h-10 px-1 underline"
                      aria-label={(decisions[id] === "reject" ? "Undo removal of " : "Remove ") + text(item.value)}
                      onClick={() => setDecisions({ ...decisions, [id]: decisions[id] === "reject" ? undefined : "reject" })}>
                      {decisions[id] === "reject" ? "Undo" : "Remove"}
                    </button>
                  </li>;
                })}
              </ul>
            </fieldset>}

            {other.length > 0 && <fieldset className="space-y-3">
              <legend className="font-medium">Other extracted details</legend>
              {other.map((item) => <div key={item.candidate_id} className="border-t pt-2">
                <p className="supporting-text">{label(item.field.split(".").at(-1) ?? item.field)}</p>
                <p className="whitespace-pre-wrap break-words">{text(item.value)}</p>
                {decisionControls(item.candidate_id)}
              </div>)}
            </fieldset>}

            {editor.evidence.length > 0 && <fieldset className="space-y-3">
              <legend className="font-medium">Professional evidence ({editor.evidence.length})</legend>
              {editor.evidence.map((entry) => <fieldset key={entry.entry_id} className="min-w-0 space-y-2 border-t pt-2">
                <legend className="font-medium">{label(entry.category)}</legend>
                <div className="grid gap-2 sm:grid-cols-2">
                  {Object.entries(entry.data).filter(([, value]) => value !== null && value !== "" &&
                    (!Array.isArray(value) || value.length > 0)).map(([key, value]) => {
                    const edited = changes[entry.entry_id]?.[key] ?? value;
                    return <label className="min-w-0" key={key}>{label(key)}
                      {Array.isArray(value) && value.every((item) => typeof item === "string") ?
                        <textarea className={input} rows={Math.min(5, value.length + 1)} defaultValue={value.join("\n")}
                          onChange={(event) => editEvidence(entry, key, event.target.value.split("\n").map((line) => line.trim()).filter(Boolean))} /> :
                        typeof value === "object" ?
                          <textarea className={input} rows={4} defaultValue={text(value)}
                            onChange={(event) => editEvidence(entry, key, event.target.value)} /> :
                          <textarea className={input} rows={String(value).length > 70 ? 3 : 1} value={String(edited)}
                            onChange={(event) => editEvidence(entry, key, event.target.value)} />}
                    </label>;
                  })}
                </div>
                {decisionControls(entry.entry_id)}
              </fieldset>)}
            </fieldset>}
            {!editor.has_confirmed_evidence && <label>Add a skill you can confirm <span className="supporting-text">(if needed)</span>
              <input name="additional_skill" className={input} maxLength={180} />
            </label>}
            <div className="flex flex-wrap items-center gap-3">
              <button className={primary} type="submit">{busy ? "Saving…" : "Review and confirm"}</button>
              {undecided > 0 && <p className="supporting-text">{undecided} items still need a decision.</p>}
            </div>
          </fieldset>
        </form>
        <details className="mt-5 border-t pt-4" onToggle={(event) => {
          if (event.currentTarget.open && !masters.length) void request<Master[]>("/api/templates/masters").then(setMasters).catch(() => {});
        }}>
          <summary className="cursor-pointer">Add supporting evidence or map a resume template</summary>
          <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={(event) => {
            event.preventDefault();
            const data = new FormData(event.currentTarget);
            const file = data.get("document");
            if (file instanceof File && file.size) void run(async () => {
              await uploadEvidence(file, String(data.get("category")));
              await load();
              setMessage("Document processed. Review the extracted details above.");
            });
          }}>
            <label>Evidence document<input className={input} type="file" name="document" required /></label>
            <label>Document type<select className={input} name="category">{categories.map(([key, title]) =>
              <option key={key} value={key}>{title}</option>)}</select></label>
            <button type="submit" className={button} disabled={busy}>Extract evidence</button>
          </form>
          {masters.length > 0 && <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={(event) => {
            event.preventDefault();
            const id = new FormData(event.currentTarget).get("master");
            const master = masters.find((item) => item.id === id);
            if (master) void run(async () => {
              const result = await request<{ status: string }>("/api/templates/masters/" + master.id + "/working-template",
                { expected_version: master.version });
              setMessage(result.status === "ready" ? "Template mapped. Review the exact PDF in Resume Studio before locking it."
                : "The working template needs a mapping review in Resume Studio.");
            });
          }}>
            <label>Master resume<select className={input} name="master">{masters.map((item) =>
              <option value={item.id} key={item.id}>{item.name}</option>)}</select></label>
            <button type="submit" className={button} disabled={busy}>Map resume template</button>
          </form>}
        </details>
      </>}
      <p className="supporting-text mt-3" role="status">{message}</p>
    </section>
  );
}
