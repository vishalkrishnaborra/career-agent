"use client";

import { useState } from "react";

const kinds = {
  conversation: "Conversation note", decision: "Decision", correction: "Correction",
  work_mode: "Work mode preference", response_style: "Response style preference",
  procedure: "Review procedure", claim: "Confirmed knowledge reference", answer: "Approved answer reference",
};
type Kind = keyof typeof kinds;
const choicesByKind: Partial<Record<Kind, string[]>> = {
  work_mode: ["remote", "hybrid", "on_site"], response_style: ["brief", "detailed"],
  procedure: ["review_first", "collect_evidence"],
};
const agents = ["job_discovery", "job_evaluation", "resume_tailoring", "application", "communication", "career_intelligence"];
type Context = { career_id: string | null; thread_id: string | null };
type Settings = { revision: number; enabled: boolean; capture: boolean; temporary_days: number; persistent_days: number };
type Entry = Context & { id: string; revision: number; kind: Kind | "workflow"; category: string; status: string; text: string | null;
  option: string | null; reference: string | null; agent: string | null; task: string | null; provenance: string; confidence: string;
  lifetime: string; created: string; updated: string; expires: string };
type Catalog = { careers: Choice[]; claims: Choice[]; answers: (Choice & { career_id: string | null })[] };
type Choice = { id: string; label: string };
type Memory = { settings: Settings; entries: Entry[] };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
const caption = (value: string) => value.replaceAll("_", " ");

export default function MemoryPanel({ backendUrl, token, context, onScope }: {
  backendUrl: string; token: string; context: Context; onScope: (scope: Context) => void;
}) {
  const [view, setView] = useState<Memory | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [selected, setSelected] = useState<Entry | null>(null);
  const [kind, setKind] = useState<Kind>("conversation");
  const [career, setCareer] = useState("");
  const [thread, setThread] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const [recall, setRecall] = useState<{ id: string; category: string; kind: string; option: string | null }[] | null>(null);

  async function request(path = "", method = "GET", body?: object) {
    const response = await fetch(backendUrl + "/api/memory" + path, {
      method, cache: "no-store", headers: { Authorization: "Bearer " + token.trim(), ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body),
    });
    if (response.status === 204) return null;
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Memory request failed.");
    return result;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Memory request failed."); }
    finally { setBusy(false); }
  }

  async function load() {
    const [data, options] = await Promise.all([request(), request("/choices")]);
    setView(data); setCatalog(options);
  }

  function edit(entry: Entry | null) {
    setSelected(entry);
    if (entry && entry.kind !== "workflow") {
      setKind(entry.kind);
      setCareer(entry.career_id ?? "");
      if (entry.thread_id) setThread(entry.thread_id);
    }
  }

  const settings = view?.settings;
  const referenceList = kind === "claim" ? catalog?.claims : kind === "answer" ?
    catalog?.answers.filter((answer) => (answer.career_id ?? "") === career) : null;
  return <section className="space-y-3 rounded-lg border p-4" id="agent-memory" aria-label="Agent memory">
    <h3 className="font-medium">Agent memory</h3>
    <button className={button} type="button" disabled={busy} onClick={() => void act(load)}>{view ? "Refresh memory" : "Open memory"}</button>
    {message && <p role="status">{message}</p>}
    {view && settings && <>
      <details>
        <summary>Memory settings</summary>
        <form key={settings.revision} className="space-y-2" onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          void act(async () => {
            await request("/settings", "PUT", {
              revision: settings.revision, enabled: fields.has("enabled"), capture: fields.has("capture"),
              temporary_days: Number(fields.get("temporary")), persistent_days: Number(fields.get("persistent")),
            });
            await load();
          });
        }}>
          <label className="block"><input type="checkbox" name="enabled" defaultChecked={settings.enabled} /> Enable memory</label>
          <label className="block"><input type="checkbox" name="capture" defaultChecked={settings.capture} /> Capture completed local workflow summaries</label>
          <label>Temporary retention in days<input className={input} name="temporary" type="number" required min={1} max={30} defaultValue={settings.temporary_days} /></label>
          <label>Persistent retention in days<input className={input} name="persistent" type="number" required min={1} max={3650} defaultValue={settings.persistent_days} /></label>
          <button className={button} type="submit" disabled={busy}>Save memory settings</button>
        </form>
      </details>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          const data = await request("/export");
          const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
          const link = document.createElement("a"); link.href = url; link.download = "friday-memory.json"; link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        })}>Export memory JSON</button>
      </div>
      <details>
        <summary>Reset memory</summary>
        <form className="space-y-2" onSubmit={(event) => {
          event.preventDefault();
          const confirm = new FormData(event.currentTarget).get("confirm");
          void act(async () => { await request("/reset", "POST", { confirm }); edit(null); await load(); });
        }}>
          <label>Type RESET to delete all saved memory entries<input className={input} name="confirm" required pattern="RESET" /></label>
          <button className={button} type="submit" disabled={busy}>Delete all memory entries</button>
        </form>
      </details>
      <p className="text-sm">Conversation, decisions, and corrections are private notes. Agent recall uses structured choices and reference status.</p>
      <form key={selected?.id ?? "new"} className="space-y-2" onSubmit={(event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        const payload = { kind, lifetime: kind === "conversation" ? "temporary" : fields.get("lifetime"),
          career_id: career || null, thread_id: kind === "conversation" ? thread || null : null,
          task: fields.get("task") || null, agent: fields.get("agent") || null, confirmed: fields.has("confirmed"),
          option: fields.get("option") || null, reference: fields.get("reference") || null, text: fields.get("text") || null,
          ...(selected && { expected_version: selected.revision }),
        };
        void act(async () => {
          await request(selected ? "/" + selected.id : "", selected ? "PUT" : "POST", payload);
          edit(null); await load();
        });
      }}>
        <label>Memory type<select className={input} value={kind} onChange={(event) => setKind(event.target.value as Kind)}>
          {Object.entries(kinds).map(([value, title]) => <option value={value} key={value}>{title}</option>)}
        </select></label>
        <label>Career scope<select className={input} value={career} onChange={(event) => setCareer(event.target.value)}>
          <option value="">Global</option>{catalog?.careers.map((row) => <option value={row.id} key={row.id}>{row.label}</option>)}
        </select></label>
        <label>Agent<select className={input} name="agent" defaultValue={selected?.agent ?? ""}>
          <option value="">Any applicable agent</option>{agents.map((agent) => <option key={agent} value={agent}>{caption(agent)}</option>)}
        </select></label>
        <label>Task<select className={input} name="task" defaultValue={selected?.task ?? ""}>
          <option value="">Any local task</option>{[...agents, "career_review", "discover_opportunities", "prepare_documents", "prepare_application"].map((task) =>
            <option key={task} value={task}>{caption(task)}</option>)}
        </select></label>
        {kind === "conversation" ? <div>
          <label>Conversation ID<input className={input} value={thread} required onChange={(event) => setThread(event.target.value)} /></label>
          <button className={button} type="button" onClick={() => setThread(crypto.randomUUID())}>New conversation ID</button>
        </div> : <label>Retention<select className={input} name="lifetime" defaultValue={selected?.lifetime ?? "persistent"}>
          <option value="persistent">Persistent</option><option value="temporary">Temporary</option>
        </select></label>}
        {choicesByKind[kind] && <label>Choice<select key={kind} className={input} name="option" required defaultValue={selected?.option ?? ""}>
          <option value="">Select a choice</option>{choicesByKind[kind]?.map((option) => <option key={option} value={option}>{caption(option)}</option>)}
        </select></label>}
        {referenceList && <label>Source reference<select key={kind + career} className={input} name="reference" required defaultValue={selected?.reference ?? ""}>
          <option value="">Select a confirmed source</option>{referenceList.map((row) => <option key={row.id} value={row.id}>{row.label}</option>)}
        </select></label>}
        {["conversation", "decision", "correction"].includes(kind) && <label>Local note<textarea className={input} name="text" maxLength={2000}
          required defaultValue={selected?.text ?? ""} /></label>}
        <label className="block"><input type="checkbox" name="confirmed" required={!!choicesByKind[kind] || kind === "claim" || kind === "answer"} />
          {" "}I confirm this memory entry</label>
        <button className={button} type="submit" disabled={busy || !settings.enabled}>{selected ? "Save memory revision" : "Add memory entry"}</button>
        {selected && <button className={button} type="button" onClick={() => edit(null)}>Cancel edit</button>}
      </form>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          onScope({ career_id: career || null, thread_id: thread || null });
          setRecall(await request("/retrieve", "POST", { career_id: career || null, thread_id: thread || null }));
        })}>Use this scope for local reviews</button>
        <button className={button} type="button" onClick={() => { onScope({ career_id: null, thread_id: null }); setRecall(null); }}>Clear review scope</button>
      </div>
      {(context.career_id || context.thread_id) && <p>A memory scope is selected for local specialist reviews.</p>}
      {recall && <p>{recall.length} items available at this scope before applying agent and task filters.</p>}
      <label>Inspect one conversation<input className={input} value={filter} onChange={(event) => setFilter(event.target.value)} /></label>
      {view.entries.filter((entry) => !filter || entry.thread_id === filter.trim()).map((entry) => <article key={entry.id} className="space-y-1 rounded border p-2">
        <p>{entry.category} · {entry.kind === "workflow" ? "Workflow" : kinds[entry.kind]} · {entry.status}</p>
        <p className="text-sm">{caption(entry.provenance)} · {entry.confidence} · {new Date(entry.updated).toLocaleString()} · Expires {new Date(entry.expires).toLocaleDateString()}</p>
        <p className="text-sm">{[entry.task && caption(entry.task), entry.option && caption(entry.option), entry.thread_id].filter(Boolean).join(" · ")}</p>
        {entry.text && <p className="whitespace-pre-wrap break-words">{entry.text}</p>}
        {entry.reference && <p>Source record · {entry.reference}</p>}
        {entry.kind !== "workflow" && settings.enabled && <button className={button} type="button" disabled={busy} onClick={() => edit(entry)}>Edit</button>}
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          await request(`/${entry.id}?expected_version=${entry.revision}`, "DELETE");
          if (selected?.id === entry.id) edit(null);
          await load();
        })}>Delete entry</button>
      </article>)}
    </>}
  </section>;
}
