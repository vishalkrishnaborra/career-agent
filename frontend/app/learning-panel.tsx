"use client";

import { apiFetch } from "./session";

import { useState } from "react";

const keys = {
  work_mode: { name: "Job work mode", task: "ranking", options: ["remote", "hybrid", "on_site"] },
  resume_summary: { name: "Resume summary", task: "resume_tailoring", options: ["omit", "keep"] },
  answer_review: { name: "Application review order", task: "application", options: ["screening_first", "standard_first"] },
  message_style: { name: "Outreach message style", task: "communication", options: ["concise", "balanced"] },
  workflow_pause: { name: "Specialist review pause", task: "specialist_review", options: ["pause", "continue"] },
  discovery_strategy: { name: "Discovery source priority", task: "discovery", options: ["balanced", "outcome_assisted"] },
  preparation_strategy: { name: "Shortlist preparation order", task: "preparation", options: ["fit_first", "deadline_first"] },
};
type Key = keyof typeof keys;
type State = { settings: { revision: number; enabled: boolean }; careers: { id: string; name: string }[] };
type Choice = { token: string; value: string; confidence: string; support: number; opposition: number; reviewable: boolean };
type Review = { version: number; needs_tailoring_policy: boolean; choices: Choice[];
  evidence: { id: string; updated: string; source: string; value: string; positive: boolean }[];
  history: { version: number; created: string; value: string | null; rollback: boolean;
    evidence: { id: string; updated: string; source: string; value: string; positive: boolean }[] }[] };
const button = "retry-button rounded-lg border px-3 py-2";
const input = "profile-input block rounded-lg border p-2";
const label = (value: string) => value.replaceAll("_", " ");

export default function LearningPanel() {
  const [state, setState] = useState<State | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [key, setKey] = useState<Key>("work_mode");
  const [career, setCareer] = useState("");
  const [task, setTask] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [conflict, setConflict] = useState(false);
  const scope = { setting: key, career_id: career || null, task: task ? keys[key].task : null };

  async function request<T>(path = "", method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api/learning" + path, { method, cache: "no-store",
      headers: { ...(body && { "Content-Type": "application/json" }) },
      body: body && JSON.stringify(body) });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Learning request failed.");
    return data;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setNotice("");
    try { await action(); }
    catch (error) { setNotice(error instanceof Error ? error.message : "Learning request failed."); }
    finally { setBusy(false); }
  }

  function clearReview() { setReview(null); setConfirm(false); setConflict(false); }

  return <section id="adaptive-learning" aria-label="Adaptive learning" className="space-y-3 rounded-lg border p-4">
    <h3 className="font-medium">Adaptive learning</h3>
    <button className={button} type="button" disabled={busy} onClick={() => void act(async () => setState(await request<State>()))}>
      {state ? "Refresh learning settings" : "Open learning"}
    </button>
    {notice && <p role="status">{notice}</p>}
    {state && <>
      <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
        const settings = await request<State["settings"]>("/settings", "PUT", { revision: state.settings.revision, enabled: !state.settings.enabled });
        setState({ ...state, settings }); clearReview();
      })}>{state.settings.enabled ? "Pause learning" : "Enable learning"}</button>
      <p className="text-sm">Approved changes stay in effect until rolled back.</p>
      <p className="text-sm"><a className="underline" href="#analytics">Review application outcome evidence</a> before recording a preference from past results.</p>
      {key === "discovery_strategy" && <p className="text-sm">Outcome assisted uses comparable recorded interviews to break ties between due sources.</p>}
      {key === "preparation_strategy" && <p className="text-sm">Deadline first prioritizes eligible shortlisted drafts with deadlines in the next three days.</p>}
      <label>Preference<select className={input} value={key} onChange={(e) => { setKey(e.target.value as Key); clearReview(); }}>
        {Object.entries(keys).map(([id, item]) => <option value={id} key={id}>{item.name}</option>)}
      </select></label>
      <label>Career profile<select className={input} value={career} onChange={(e) => { setCareer(e.target.value); clearReview(); }}>
        <option value="">Global</option>{state.careers.map((row) => <option value={row.id} key={row.id}>{row.name}</option>)}
      </select></label>
      <label className="block"><input type="checkbox" checked={task} onChange={(e) => { setTask(e.target.checked); clearReview(); }} />
        {" "}Scope to {label(keys[key].task)}</label>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
          clearReview(); setReview(await request<Review>("/preview", "POST", scope));
        })}>Review evidence and recommendations</button>
        {key === "work_mode" && <a className="underline" href="#job-discovery" onClick={() => {
          sessionStorage.setItem("friday:ranking-career", career);
          window.dispatchEvent(new CustomEvent("friday:ranking-career", { detail: career }));
        }}>Use this career for job ranking and feedback</a>}
      </div>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => {
        e.preventDefault();
        const value = new FormData(e.currentTarget).get("value");
        void act(async () => { clearReview(); setReview(await request<Review>("/feedback", "POST", { ...scope, value })); });
      }}>
        <label>Explicit feedback<select name="value" className={input} key={key}>
          {keys[key].options.map((option) => <option key={option} value={option}>{label(option)}</option>)}
        </select></label>
        <button type="submit" className={button} disabled={busy || !state.settings.enabled}>Record feedback</button>
      </form>
      {review && <>
        {review.needs_tailoring_policy && <p>Set an initial <a className="underline" href="#resume-tailoring">tailoring policy</a> before applying.</p>}
        {!review.choices.length && <p>No supported recommendations in this scope.</p>}
        {(review.choices.length > 0 || review.version > 0) && <label className="block">
          <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} /> Confirm the change I select</label>}
        {review.choices.some((choice) => choice.opposition > 0) && <label className="block">
          <input type="checkbox" checked={conflict} onChange={(e) => setConflict(e.target.checked)} /> Acknowledge conflicting evidence</label>}
        {review.choices.map((choice) => <article key={choice.value} className="space-y-1 rounded border p-2">
          <p>{label(choice.value)} · {choice.confidence} · {choice.support} supporting · {choice.opposition} opposing</p>
          <button className={button} type="button" disabled={busy || !confirm || !state.settings.enabled || !choice.reviewable ||
            review.needs_tailoring_policy || (choice.opposition > 0 && !conflict)}
            onClick={() => void act(async () => {
              setReview(await request<Review>("/approve", "POST", { ...scope, value: choice.value, token: choice.token,
                confirmed: true, acknowledge_conflict: conflict })); setConfirm(false);
            })}>Apply approved preference</button>
        </article>)}
        <details><summary>Supporting feedback</summary>
          {review.evidence.map((item) => <p key={item.id}>{label(item.source)} · {item.positive ? "Supports" : "Opposes"} {label(item.value)} · {new Date(item.updated).toLocaleString()}</p>)}
        </details>
        <details><summary>Version history</summary>
          {review.history.map((row) => <details key={row.version}>
            <summary>Revision {row.version} · {row.value ? label(row.value) : "Default"} · {new Date(row.created).toLocaleString()}{row.rollback && " · Rollback"}</summary>
            {row.evidence.map((item) => <p key={item.id}>{label(item.source)} · {item.positive ? "Supports" : "Opposes"} {label(item.value)}</p>)}
          </details>)}
          {review.version > 0 && <button type="button" className={button} disabled={busy || !confirm} onClick={() => void act(async () => {
            setReview(await request<Review>("/rollback", "POST", { ...scope, expected_version: review.version, confirmed: true }));
            setConfirm(false);
          })}>Restore previous preference</button>}
        </details>
      </>}
    </>}
  </section>;
}
