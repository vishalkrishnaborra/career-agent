"use client";

import { apiFetch, useHostedWorkspace } from "./session";

import { useState } from "react";
import type { FormEvent } from "react";

const tasks = ["planning", "extraction", "evaluation"] as const;
const limits = [
  ["daily_requests", "Daily requests", 0, 1000],
  ["daily_per_provider", "Daily requests per provider", 0, 1000],
  ["retries", "Extra retry rounds", 0, 2],
  ["context_bytes", "Context bytes", 1024, 64000],
  ["cache_seconds", "Public response cache seconds", 0, 300],
] as const;

type Preferences = Record<(typeof tasks)[number], string[]> & Record<(typeof limits)[number][0], number> & { adaptive: boolean };
type Provider = {
  provider: string;
  label: string;
  model: string;
  timeout_seconds: number;
  has_api_key: boolean;
  requires_key: boolean;
  connection: "not_configured" | "untested" | "connected" | "failed" | "stale";
  zero_cost_verified: boolean;
  free_tier_confirmed: boolean;
  structured: boolean;
  quota: { remaining_requests: number | null; remaining_tokens: number | null; retry_after_seconds: number | null } | null;
  blocked_until: number | null;
  cost_alert: boolean;
};
type Usage = {
  provider: string;
  checks: number;
  requests: number;
  responses: number;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
  reported_cost_usd: number | null;
  average_latency_ms: number | null;
};
type Decision = { task: string; privacy: string; provider: string | null; outcome: string;
  latency_ms: number; context_bytes: number; pinned: boolean; strategy: string };

const connectionLabels = {
  not_configured: "Setup required",
  untested: "Awaiting connection test",
  connected: "Connection verified",
  failed: "Connection failed",
  stale: "Connection check expired",
};
const actionClass = "retry-button rounded-lg border px-4 py-2";
const inputClass = "profile-input mt-2 w-full rounded-lg border p-3";
const primary = "profile-save rounded-lg border px-4 py-2";

export default function AISettingsSection() {
  const hosted = useHostedWorkspace();
  const [providers, setProviders] = useState<Provider[]>([]);
  const [selected, setSelected] = useState("gemini");
  const [usage, setUsage] = useState<Usage[]>([]);
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [preferences, setPreferences] = useState<Preferences | null>(null);
  const [orders, setOrders] = useState<Record<(typeof tasks)[number], string>>({ planning: "", extraction: "", evaluation: "" });
  const [model, setModel] = useState("");
  const [timeout, setTimeoutSeconds] = useState("10");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function request(path: string, method = "GET", body?: object) {
    const response = await apiFetch(`/api/ai/${path}`, {
      method,
      headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      cache: "no-store",
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(typeof error.detail === "string" ? error.detail : "Check the AI settings values and try again.");
    }
    return response;
  }

  function select(entries: Provider[], id: string) {
    const provider = entries.find((item) => item.provider === id);
    setSelected(id);
    setModel(provider?.model ?? "");
    setTimeoutSeconds(String(provider?.timeout_seconds ?? 10));
    setKey("");
  }

  async function refreshProviders() {
    const [providerResponse, usageResponse, decisionResponse] = await Promise.all([
      request("providers"), request("usage"), request("routing/decisions"),
    ]);
    const entries: Provider[] = await providerResponse.json();
    setProviders(entries);
    setUsage(await usageResponse.json());
    setDecisions(await decisionResponse.json());
    return entries;
  }

  async function load() {
    const [entries, response] = await Promise.all([refreshProviders(), request("routing")]);
    const policy: Preferences = await response.json();
    setOrders({ planning: policy.planning.join(", "), extraction: policy.extraction.join(", "), evaluation: policy.evaluation.join(", ") });
    setPreferences(policy);
    select(entries, selected);
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try {
      await action();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "The AI settings request failed.");
    } finally {
      setKey("");
      setBusy(false);
    }
  }

  const provider = providers.find((item) => item.provider === selected);
  const providerQuery = `?provider=${encodeURIComponent(selected)}`;
  const unsaved = provider && (
    provider.model !== model.trim() || String(provider.timeout_seconds) !== timeout || Boolean(key)
  );

  function saveProvider(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      await request(`settings${providerQuery}`, "PUT", {
        model: model.trim(), timeout_seconds: Number(timeout),
        ...(!hosted && key.trim() ? { api_key: key.trim() } : {}),
      });
      select(await refreshProviders(), selected);
      setMessage("Provider settings saved.");
    });
  }

  function saveRouting(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!preferences) return;
    void run(async () => {
      const parse = (name: keyof typeof orders) => orders[name].split(",").map((item) => item.trim()).filter(Boolean);
      await request("routing", "PUT", {
        ...preferences, planning: parse("planning"), extraction: parse("extraction"), evaluation: parse("evaluation"),
      });
      setMessage("Routing preferences saved.");
    });
  }

  function lock() {
    setProviders([]);
    setUsage([]);
    setDecisions([]);
    setPreferences(null);
    setKey("");
    setModel("");
    setMessage("");
  }

  return (
    <section id="ai-settings" aria-labelledby="ai-settings-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      <h2 id="ai-settings-title" className="text-2xl font-medium">AI provider settings</h2>
      <p className="supporting-text mt-2">Cloud routing requires zero-cost eligibility. Confirm your Gemini project's free tier once, then review model samples in Workflows.</p>
      {preferences && provider ? (
        <div className="mt-4 space-y-6">
          <form className="space-y-3" onSubmit={saveProvider}>
            <fieldset className="space-y-3" disabled={busy}>
              <legend className="font-medium">Provider and model</legend>
              <div className="grid gap-4 md:grid-cols-3">
                <label className="profile-field">
                  Provider
                  <select className={inputClass} value={selected} onChange={(event) => { select(providers, event.target.value); setMessage(""); }}>
                    {providers.map((item) => <option key={item.provider} value={item.provider}>{item.label}</option>)}
                  </select>
                </label>
                <label className="profile-field">Model ID<input autoComplete="off" className={inputClass} maxLength={160} onChange={(event) => setModel(event.target.value)} required value={model} /></label>
                <label className="profile-field">Timeout in seconds<input className={inputClass} max={30} min={1} onChange={(event) => setTimeoutSeconds(event.target.value)} required type="number" value={timeout} /></label>
              </div>
              {provider.requires_key && !hosted && (
                <label className="profile-field block max-w-lg">
                  {provider.has_api_key ? "Replace API key" : "API key"}
                  <input autoComplete="off" className={inputClass} maxLength={512} onChange={(event) => setKey(event.target.value)} spellCheck={false} type="password" value={key} />
                </label>
              )}
              <p className="supporting-text">
                {provider.requires_key ? (hosted ? "Manage API keys in local FRIDAY." :
                  provider.has_api_key ? "A key is saved. Leave the field blank to keep it." : "No API key is saved.") : "Ollama uses the local service at 127.0.0.1:11434."}
              </p>
              <p className="supporting-text">{connectionLabels[provider.connection]} · {provider.provider === "gemini"
                ? provider.free_tier_confirmed ? "Free tier confirmed by you" : "Free-tier confirmation required"
                : provider.zero_cost_verified ? "Zero-cost eligibility verified" : "Zero-cost eligibility unverified"}{provider.structured ? " · Structured output" : ""}</p>
              {provider.provider === "gemini" && <div className="space-y-1">
                <p className="supporting-text">Confirm only after checking the saved key’s project in Google AI Studio. Changing the saved configuration requires a new confirmation.</p>
                <button type="button" className={actionClass} disabled={!provider.has_api_key || !!unsaved}
                  onClick={() => void run(async () => {
                    await request("gemini-free-tier", "PUT", { confirmed: !provider.free_tier_confirmed });
                    await refreshProviders();
                    setMessage(provider.free_tier_confirmed ? "Gemini free-tier confirmation removed." : "Gemini free-tier confirmation saved.");
                  })}>{provider.free_tier_confirmed ? "Remove free-tier confirmation" : "Confirm Gemini free-tier project"}</button>
              </div>}
              {provider.quota && <p className="supporting-text">Reported requests remaining {provider.quota.remaining_requests ?? "Unavailable"} · Reported tokens remaining {provider.quota.remaining_tokens ?? "Unavailable"}</p>}
              {provider.blocked_until && <p className="supporting-text">Cooldown until {new Date(provider.blocked_until * 1000).toLocaleString()}</p>}
              {provider.cost_alert && <p className="supporting-text">Routing paused after an unexpected provider charge report.</p>}
              <p className="supporting-text">A connection test checks metadata without generating a response.</p>
              <div className="flex flex-wrap gap-2">
                <button className={primary} type="submit">Save settings</button>
                <button className={actionClass} disabled={!provider.model || (provider.requires_key && !provider.has_api_key) || Boolean(unsaved)} onClick={() => void run(async () => {
                  let failure: unknown;
                  try {
                    await request(`test${providerQuery}`, "POST", { confirmed: true });
                  } catch (error) {
                    failure = error;
                  }
                  await refreshProviders();
                  if (failure) throw failure;
                  setMessage("Connection verified.");
                })} type="button">Test connection</button>
                {provider.has_api_key && !hosted && <button className={actionClass} onClick={() => {
                  if (!window.confirm(`Remove the saved ${provider.label} key from FRIDAY?`)) return;
                  void run(async () => {
                    await request(`key${providerQuery}`, "DELETE");
                    select(await refreshProviders(), selected);
                    setMessage("Saved key removed.");
                  });
                }} type="button">Remove saved key</button>}
              </div>
            </fieldset>
          </form>
          <form className="space-y-3 border-t pt-4" onSubmit={saveRouting}>
            <fieldset className="space-y-3" disabled={busy}>
              <legend className="font-medium">Routing preferences</legend>
              <p className="supporting-text">Enter provider IDs in priority order, separated by commas. Use ollama, openrouter, gemini, or groq. A blank list pauses that task type.</p>
              <label><input type="checkbox" checked={preferences.adaptive}
                onChange={(event) => setPreferences({ ...preferences, adaptive: event.target.checked })} />{" "}
                Adapt unpinned routing using observed latency and context capacity
              </label>
              <div className="grid gap-4 md:grid-cols-3">
                {tasks.map((task) => <label className="profile-field capitalize" key={task}>{task}<input className={inputClass} value={orders[task]} onChange={(event) => setOrders({ ...orders, [task]: event.target.value })} /></label>)}
              </div>
              <div className="grid gap-4 md:grid-cols-3">
                {limits.map(([field, label, min, max]) => <label className="profile-field" key={field}>{label}<input className={inputClass} required type="number" min={min} max={max} value={Number.isNaN(preferences[field]) ? "" : preferences[field]} onChange={(event) => setPreferences({ ...preferences, [field]: event.target.valueAsNumber })} /></label>)}
              </div>
              <button className={primary} type="submit">Save routing preferences</button>
            </fieldset>
          </form>
          <div className="space-y-2 border-t pt-4">
            <h3 className="font-medium">Usage today (UTC)</h3>
            <div className="overflow-x-auto">
              <table className="supporting-text min-w-full text-left">
                <thead><tr>{["Provider", "Checks", "Requests", "Responses", "Input tokens", "Output tokens", "Average latency (ms)", "Estimated USD", "Reported USD"].map((label) => <th className="pr-3" key={label} scope="col">{label}</th>)}</tr></thead>
                <tbody>
                  {usage.map((item) => <tr key={item.provider}><th className="pr-3" scope="row">{providers.find((entry) => entry.provider === item.provider)?.label}</th>
                    {[item.checks, item.requests, item.responses, item.input_tokens, item.output_tokens, item.average_latency_ms, item.estimated_cost_usd, item.reported_cost_usd].map((value, index) => <td className="pr-3" key={index}>{value ?? "—"}</td>)}
                  </tr>)}
                </tbody>
              </table>
            </div>
            {!!decisions.length && <details><summary>Recent routing decisions</summary>
              <ul>{decisions.slice(0, 10).map((decision, index) => <li key={index}>
                {decision.task} · {decision.privacy} · {decision.provider ?? "No response provider"} · {decision.outcome.replaceAll("_", " ")}
                {" · "}{decision.pinned ? "approved route" : decision.strategy} · {decision.latency_ms} ms · {decision.context_bytes} context bytes
              </li>)}</ul>
            </details>}
            <button className={actionClass} disabled={busy} onClick={() => void run(async () => { await refreshProviders(); })} type="button">Refresh status and usage</button>{" "}
            <button className={actionClass} disabled={busy} onClick={lock} type="button">Close settings</button>
          </div>
        </div>
      ) : (
        <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); void run(load); }}>
          <button className={actionClass} disabled={busy} type="submit">Open AI settings</button>
        </form>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
