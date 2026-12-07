"use client";

import { useRef, useState } from "react";
import type { FormEvent } from "react";

type Eligibility = "eligible" | "ineligible" | "uncertain";
type Check = { criterion: string; outcome: "met" | "unmet" | "unknown"; explanation: string };
export type Match = {
  job_id: string; title: string | null; company: string | null; locations: string[];
  eligibility: Eligibility; score: number;
  breakdown: { factor: keyof typeof weightLabels; points: number; available: number; reason: string }[];
  checks: Check[]; filters: Check[];
  matched_qualifications: string[]; missing_requirements: string[]; skill_gaps: string[];
};
type Settings = {
  weights: Record<keyof typeof weightLabels, number>;
  country_weights: Record<string, number>; preferred_roles: string[]; excluded_companies: string[];
  allowed_countries: string[]; allowed_locations: string[]; allowed_employment_types: string[]; allowed_work_modes: string[];
  minimum_compensation: { amount: number; currency: string; interval: string } | null;
  minimum_score: number; eligible_only: boolean;
};
type SemanticInput = { requirements: string[]; confirmed_skills: string[] };
export type Request = <T>(path: string, method?: string, body?: object) => Promise<T>;
const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const weightLabels = { qualifications: "Qualifications", role: "Role", geography: "Geography", preferences: "Work preferences" };
const labels = { met: "Supported", unmet: "Does not meet", unknown: "Needs review" };
const lines = (value: FormDataEntryValue | null) => String(value ?? "").split(/[,;\n]+/).map((item) => item.trim()).filter(Boolean);

function Checks({ items }: { items: Check[] }) {
  return <ul className="space-y-1">
    {items.map((item, index) => <li key={index}><strong>{item.criterion}</strong> · {labels[item.outcome]}<br />
      <span className="supporting-text">{item.explanation}</span></li>)}
  </ul>;
}

function SemanticReview({ jobId, request, startReview }: {
  jobId: string; request: Request; startReview: (jobId: string, requestId: string) => Promise<string>;
}) {
  const [inputs, setInputs] = useState<SemanticInput | null>(null);
  const [pairs, setPairs] = useState<[string, string][] | null>(null);
  const [workflowId, setWorkflowId] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const requestId = useRef<string | null>(null);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Semantic review is unavailable."); }
    finally { setBusy(false); }
  }

  return <details className="space-y-2 border-t pt-2">
    <summary>Optional skill review with local Ollama</summary>
    <p className="supporting-text">Review possible skill equivalents. Suggestions require human verification and have no effect on local fit scores or eligibility.</p>
    {inputs === null ? <button className={button} disabled={busy} type="button" onClick={() => void run(async () => {
      setInputs(await request<SemanticInput>(`/matching/${jobId}/semantic-input`));
    })}>Preview skill labels</button> : <>
      <p>Listing requirements · {inputs.requirements.join(", ")}</p>
      <p>Confirmed skill labels · {inputs.confirmed_skills.join(", ")}</p>
      <button className={button} disabled={busy} type="button" onClick={() => void run(async () => {
        requestId.current ??= crypto.randomUUID();
        setWorkflowId(await startReview(jobId, requestId.current));
        requestId.current = null;
        setPairs(null);
        setMessage("Review requested. Approve its preview and resume it in Workflows.");
      })}>Request Ollama review</button>
    </>}
    <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
      event.preventDefault();
      void run(async () => {
        setPairs(null);
        setPairs(await request<[string, string][]>(`/matching/${jobId}/semantic-review/${encodeURIComponent(workflowId.trim())}`));
      });
    }}>
      <label>Review workflow ID<input className={input} value={workflowId} onChange={(event) => { setWorkflowId(event.target.value); setPairs(null); }} /></label>
      <button className={button} disabled={busy || !workflowId.trim()} type="submit">Load suggestions</button>
      <a className="underline" href="#workflows">Open Workflows</a>
    </form>
    {pairs && (pairs.length ? <ul className="list-disc pl-5">{pairs.map(([requirement, skill]) =>
      <li key={`${requirement}:${skill}`}>{requirement} may relate to {skill}</li>)}</ul> : <p>No possible equivalents were returned.</p>)}
    <p role="status">{message}</p>
  </details>;
}

export default function JobMatchingPanel({ request, updated }: { request: Request; updated: () => Promise<void> }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Job matching is unavailable."); }
    finally { setBusy(false); }
  }

  function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void run(async () => {
      const weights = Object.fromEntries(Object.keys(weightLabels).map((factor) => [factor, Number(fields.get(factor))]));
      if (!Object.values(weights).some((weight) => weight > 0)) throw new Error("Give at least one scoring factor a positive weight.");
      const countries = lines(fields.get("country_weights")).map((item) => {
        const [country, value, extra] = item.split("=").map((entry) => entry.trim());
        const amount = Number(value);
        if (!country || !value || extra !== undefined || !Number.isFinite(amount) || amount < 0 || amount > 100) {
          throw new Error("Enter geographic weights as country=weight on separate lines. Use weights from 0 to 100.");
        }
        return [country, amount / 100] as const;
      });
      if (new Set(countries.map(([country]) => country.toLowerCase())).size !== countries.length) {
        throw new Error("Enter one geographic weight per country.");
      }
      const amount = String(fields.get("minimum_pay") ?? "").trim();
      const pay = amount ? { amount: Number(amount), currency: String(fields.get("currency")).trim().toUpperCase(), interval: fields.get("interval") } : null;
      if (pay && !/^[A-Z]{3}$/.test(pay.currency)) throw new Error("Enter a three-letter currency code for the minimum pay.");
      const saved = await request<Settings>("/matching/settings", "PUT", {
        weights, country_weights: Object.fromEntries(countries), preferred_roles: lines(fields.get("preferred_roles")),
        excluded_companies: lines(fields.get("excluded_companies")), allowed_countries: lines(fields.get("allowed_countries")),
        allowed_locations: lines(fields.get("allowed_locations")),
        allowed_employment_types: lines(fields.get("allowed_employment_types")), allowed_work_modes: fields.getAll("work_modes"),
        minimum_compensation: pay, minimum_score: Number(fields.get("minimum_score")), eligible_only: fields.has("eligible_only"),
      });
      setSettings(saved);
      await updated();
      setMessage("Matching settings saved.");
    });
  }

  function saveAuthorization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const flag = (name: string) => fields.get(name) ? fields.get(name) === "yes" : null;
    void run(async () => {
      if (flag("authorized") === null && flag("sponsorship_required") === null) {
        throw new Error("Enter at least one known status for this country.");
      }
      await request("/matching/authorization", "POST", {
        country: fields.get("country"), authorized: flag("authorized"),
        sponsorship_required: flag("sponsorship_required"), expires_on: fields.get("expires_on") || null,
      });
      form.reset();
      await updated();
      setMessage("Confirmed work authorization saved to the private vault.");
    });
  }

  return <div className="space-y-3">
    {settings === null ? <button className={button} type="button" disabled={busy} onClick={() => void run(async () => {
      setSettings(await request<Settings>("/matching/settings"));
    })}>Open matching preferences</button> : <>
      <details>
        <summary>Matching settings</summary>
        <form className="mt-3 space-y-3" onSubmit={saveSettings} key={JSON.stringify(settings)}>
          <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
            <legend className="font-medium">Hard filters</legend>
            <label>Excluded companies<input className={input} name="excluded_companies" defaultValue={settings.excluded_companies.join(", ")} /></label>
            <label>Allowed countries<input className={input} name="allowed_countries" defaultValue={settings.allowed_countries.join(", ")} /></label>
            <label>Allowed cities<input className={input} name="allowed_locations" defaultValue={settings.allowed_locations.join(", ")} /></label>
            <label>Allowed employment types<input className={input} name="allowed_employment_types" defaultValue={settings.allowed_employment_types.join(", ")} placeholder="Internship, Full-time" /></label>
            <label>Minimum fit points<input className={input} name="minimum_score" type="number" min={0} max={100} step="0.01" defaultValue={settings.minimum_score} /></label>
            <div className="space-y-2">
              <p>Allowed work modes</p>
              {Object.entries({ remote: "Remote", hybrid: "Hybrid", on_site: "On site" }).map(([key, label]) =>
                <label key={key} className="profile-check"><input type="checkbox" name="work_modes" value={key} defaultChecked={settings.allowed_work_modes.includes(key)} />{label}</label>)}
            </div>
            <div className="grid grid-cols-3 gap-2">
              <label>Minimum pay<input className={input} name="minimum_pay" type="number" min={0} step="any" defaultValue={settings.minimum_compensation?.amount} /></label>
              <label>Currency<input className={input} name="currency" maxLength={3} placeholder="USD" defaultValue={settings.minimum_compensation?.currency} /></label>
              <label>Period<select className={input} name="interval" defaultValue={settings.minimum_compensation?.interval ?? "year"}>
                <option value="hour">Hourly</option><option value="month">Monthly</option><option value="year">Yearly</option>
              </select></label>
            </div>
            <label className="profile-check"><input name="eligible_only" type="checkbox" defaultChecked={settings.eligible_only} />Show only eligible jobs by default</label>
          </fieldset>
          <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
            <legend className="font-medium">Ranking preferences</legend>
            <label>Preferred roles<input className={input} name="preferred_roles" defaultValue={settings.preferred_roles.join(", ")} placeholder="Use career profile roles" /></label>
            <label>Geographic weights<textarea className={input} name="country_weights" rows={3}
              placeholder="Country=weight" defaultValue={Object.entries(settings.country_weights).map(([key, value]) => `${key}=${Number((value * 100).toFixed(4))}`).join("\n")} /></label>
            <p className="supporting-text md:col-span-2">Leave geographic weights blank to use your career profile or the built-in weights.</p>
            {Object.entries(weightLabels).map(([key, label]) => <label key={key}>{label} weight
              <input className={input} name={key} type="number" min={0} max={100} step="any" required defaultValue={settings.weights[key as keyof typeof weightLabels]} />
            </label>)}
          </fieldset>
          <button className={button} type="submit" disabled={busy}>Save matching settings</button>
        </form>
      </details>
      <details>
        <summary>Confirm country-specific work authorization</summary>
        <form className="mt-3 space-y-2" onSubmit={saveAuthorization}>
          <fieldset className="grid gap-3 md:grid-cols-2" disabled={busy}>
            <legend className="sr-only">Private country-specific authorization</legend>
            <label>Country<input className={input} name="country" required maxLength={240} /></label>
            <label>Authorization expiry<input className={input} name="expires_on" type="date" /></label>
            {Object.entries({ authorized: "Currently authorized to work", sponsorship_required: "Requires sponsorship" }).map(([key, label]) =>
              <label key={key}>{label}<select className={input} name={key}><option value="">Unknown</option><option value="yes">Yes</option><option value="no">No</option></select></label>)}
          </fieldset>
          <p className="supporting-text">Saving confirms these answers and replaces the matching authorization details for this country.</p>
          <button className={button} type="submit" disabled={busy}>Confirm and save</button>
        </form>
      </details>
    </>}
    <p className="profile-message" role="status">{busy ? "Evaluating…" : message}</p>
  </div>;
}

export function MatchDetails({ job, request, startReview }: {
  job: Match; request: Request; startReview: (jobId: string, requestId: string) => Promise<string>;
}) {
  return <div className="space-y-3">
    <h4 className="font-medium capitalize">{job.eligibility} ? Local fit {job.score}/100</h4>
    <ul className="list-disc pl-5">
      {job.breakdown.map((part) => <li key={part.factor}>{weightLabels[part.factor]} ? {part.points}/{part.available} points ? {part.reason}</li>)}
    </ul>
    <p>Matched qualifications ? {job.matched_qualifications.join(", ") || "None confirmed"}</p>
    <p>Missing or unconfirmed requirements ? {job.missing_requirements.join(", ") || "None identified"}</p>
    <p>Skill gaps to review ? {job.skill_gaps.join(", ") || "None identified"}</p>
    <Checks items={job.checks} />
    {job.filters.length > 0 && <><h4 className="font-medium">Your hard filters</h4><Checks items={job.filters} /></>}
    <SemanticReview key={job.job_id} jobId={job.job_id} request={request} startReview={startReview} />
  </div>;
}
