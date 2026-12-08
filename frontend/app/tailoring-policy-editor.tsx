"use client";
import { useState } from "react";

type Config = {
  max_pages: number; text_only: boolean; writing_style: "concise" | "balanced";
  summary: "omit" | "relevant" | "keep"; allow_section_reorder: boolean;
  section_priority: string[]; prefer_xyz: boolean; metric_dimensions: string[];
  max_skills: number; entry_words: number; instructions: string;
};
type View = {
  version: number; config: Config | null; effective: Config | null; starter: Config;
  history: { version: number; created: string; config: Config | null }[];
};
const dimensions = ["time", "speed", "scale", "volume", "accuracy", "efficiency", "reliability"];
const button = "retry-button rounded-lg border px-4 py-2";
const field = "profile-input mt-1 w-full rounded-lg border p-2";

export default function TailoringPolicyEditor({ careers, request, busy, act, changed }: {
  careers: { id: string; name: string }[];
  request: <T>(path: string, method?: string, body?: object) => Promise<T>;
  busy: boolean; act: (action: () => Promise<void>) => Promise<void>; changed: () => Promise<void>;
}) {
  const [scope, setScope] = useState("global");
  const [view, setView] = useState<View | null>(null);
  const [draft, setDraft] = useState<Config | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [history, setHistory] = useState("");
  const [proposal, setProposal] = useState(false);
  const [priority, setPriority] = useState("");
  const path = "/policies/" + scope;

  function show(item: View) {
    setView(item); edit(item.config); setConfirmed(false); setHistory(""); setProposal(false);
  }

  function edit(config: Config | null) {
    setDraft(config); setPriority(config?.section_priority.join(", ") ?? ""); setConfirmed(false);
  }

  function update(values: Partial<Config>) {
    setDraft((item) => item && { ...item, ...values }); setConfirmed(false);
  }

  return <details className="space-y-3 border-b pb-4">
    <summary>Tailoring policies</summary>
    <div className="flex flex-wrap items-end gap-2">
      <label>Policy scope<select className={field} value={scope} disabled={busy} onChange={(event) => {
        setScope(event.target.value); setView(null); setConfirmed(false); setProposal(false);
      }}>
        <option value="global">Global</option>
        {careers.map((career) => <option key={career.id} value={career.id}>{career.name}</option>)}
      </select></label>
      <button type="button" className={button} disabled={busy}
        onClick={() => void act(async () => show(await request<View>(path)))}>Load tailoring policy</button>
    </div>
    {view && <>
      <p>Revision {view.version || "not saved"} · {view.config ? "Custom policy" : view.effective ? "Inherited global policy" : "Standard tailoring"}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={busy}
          onClick={() => { edit(view.starter); setProposal(false); }}>Use one-page starter settings</button>
        {!draft && view.effective && <button type="button" className={button} disabled={busy}
          onClick={() => edit(view.effective)}>Customize inherited settings</button>}
        {draft && <button type="button" className={button} disabled={busy} onClick={() => edit(null)}>
          {scope === "global" ? "Use standard tailoring" : "Inherit global policy"}
        </button>}
      </div>
      {draft && <fieldset className="grid gap-2 sm:grid-cols-2" disabled={busy}>
        <legend className="font-medium">Policy settings</legend>
        <label>Maximum pages<input className={field} type="number" min={1} max={10} value={draft.max_pages}
          onChange={(event) => update({ max_pages: Number(event.target.value) })} /></label>
        <label>Maximum skills per slot<input className={field} type="number" min={1} max={20} value={draft.max_skills}
          onChange={(event) => update({ max_skills: Number(event.target.value) })} /></label>
        <label>Target words per entry<input className={field} type="number" min={5} max={100} value={draft.entry_words}
          onChange={(event) => update({ entry_words: Number(event.target.value) })} /></label>
        <label>Writing style<select className={field} value={draft.writing_style}
          onChange={(event) => update({ writing_style: event.target.value as Config["writing_style"] })}>
          <option value="concise">Concise</option><option value="balanced">Balanced</option>
        </select></label>
        <label>Summary<select className={field} value={draft.summary}
          onChange={(event) => update({ summary: event.target.value as Config["summary"] })}>
          <option value="omit">Omit</option><option value="relevant">Use when relevant</option><option value="keep">Keep existing</option>
        </select></label>
        <label>Section priority<input className={field} value={priority} onChange={(event) => {
          setPriority(event.target.value); setConfirmed(false);
        }} /></label>
        <label className="profile-check"><input type="checkbox" checked={draft.text_only}
          onChange={(event) => update({ text_only: event.target.checked })} />Text only</label>
        <label className="profile-check"><input type="checkbox" checked={draft.allow_section_reorder}
          onChange={(event) => update({ allow_section_reorder: event.target.checked })} />Reorder sections allowed by the template</label>
        <label className="profile-check"><input type="checkbox" checked={draft.prefer_xyz}
          onChange={(event) => update({ prefer_xyz: event.target.checked })} />Prefer XYZ wording for confirmed metrics</label>
        <fieldset className="sm:col-span-2">
          <legend>Ask about missing metrics</legend>
          <div className="flex flex-wrap gap-3">{dimensions.map((dimension) => <label className="profile-check capitalize" key={dimension}>
            <input type="checkbox" checked={draft.metric_dimensions.includes(dimension)} onChange={(event) => update({
              metric_dimensions: event.target.checked ? [...draft.metric_dimensions, dimension] : draft.metric_dimensions.filter((item) => item !== dimension),
            })} />{dimension}
          </label>)}</div>
        </fieldset>
        <label className="sm:col-span-2">Custom instructions<textarea className={field} rows={3} value={draft.instructions}
          onChange={(event) => update({ instructions: event.target.value })} />
          <span className="supporting-text">Use one prefer:, avoid:, or note: instruction per line.</span>
        </label>
      </fieldset>}
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        void act(async () => {
          const result = await request<{ config: Config; version: number }>(path + "/feedback", "POST",
            { action: form.get("feedback"), term: form.get("term") });
          if (result.version !== view.version) throw new Error("Reload the policy before reviewing feedback.");
          edit(result.config); setProposal(true);
        });
      }}>
        <label>Preference feedback<select className={field} name="feedback">
          <option value="omit_summary">Omit the summary</option><option value="keep_summary">Keep the summary</option>
          <option value="prefer_term">Prefer a term</option><option value="avoid_term">Avoid a term</option>
          <option value="ask_metrics">Ask about missing metrics</option><option value="skip_metrics">Skip metric questions</option>
        </select></label>
        <label>Term for prefer or avoid<input className={field} name="term" maxLength={100} /></label>
        <button className={button} type="submit" disabled={busy}>Propose policy change</button>
      </form>
      {proposal && <p>Review the proposed settings before saving.</p>}
      <label className="profile-check"><input type="checkbox" checked={confirmed}
        onChange={(event) => setConfirmed(event.target.checked)} />Confirm the policy change</label>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={button} disabled={busy || !confirmed} onClick={() => void act(async () => {
          const config = draft && { ...draft, section_priority: priority.split(",").map((item) => item.trim()).filter(Boolean) };
          show(await request<View>(path, "PUT", { config, expected_version: view.version, confirm: true }));
          await changed();
        })}>Save tailoring policy</button>
        {view.history.length > 0 && <>
          <label>Policy history<select className={field} value={history} onChange={(event) => {
            const revision = event.target.value;
            setHistory(revision); setConfirmed(false);
            if (revision) edit(view.history.find((item) => String(item.version) === revision)?.config ?? null);
          }}>
            <option value="">Choose a revision</option>
            {view.history.map((item) => <option value={item.version} key={item.version}>
              Revision {item.version} · {new Date(item.created).toLocaleString()}
            </option>)}
          </select></label>
          <button type="button" className={button} disabled={!history || busy || !confirmed} onClick={() => void act(async () => {
            show(await request<View>(path + "/restore", "POST", { version: Number(history), expected_version: view.version, confirm: true }));
            await changed();
          })}>Restore policy revision</button>
        </>}
      </div>
    </>}
  </details>;
}
