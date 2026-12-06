"use client";

import { useState } from "react";
import type { FormEvent } from "react";

type Settings = {
  label: string;
  model: string;
  timeout_seconds: number;
  has_api_key: boolean;
};

const actionClass = "retry-button rounded-lg border px-4 py-2";
const inputClass = "profile-input mt-2 w-full rounded-lg border p-3";

export default function AISettingsSection({ backendUrl }: { backendUrl: string }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [token, setToken] = useState("");
  const [model, setModel] = useState("");
  const [timeout, setTimeoutSeconds] = useState("10");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function request(path: string, method: string, body?: object) {
    const result = await fetch(`${backendUrl}/api/ai/${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${token.trim()}`,
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      cache: "no-store",
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!result.ok) {
      const error = await result.json().catch(() => ({}));
      throw new Error(typeof error.detail === "string" ? error.detail : "The AI settings request failed.");
    }
    return result;
  }

  async function load() {
    const response = await request("settings", "GET");
    const current: Settings = await response.json();
    setSettings(current);
    setModel(current.model);
    setTimeoutSeconds(String(current.timeout_seconds));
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

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void run(async () => {
      await request("settings", "PUT", {
        model: model.trim(),
        timeout_seconds: Number(timeout),
        ...(key.trim() ? { api_key: key.trim() } : {}),
      });
      await load();
      setMessage("AI settings saved.");
    });
  }

  function lock() {
    setSettings(null);
    setToken("");
    setKey("");
    setModel("");
    setTimeoutSeconds("10");
    setMessage("");
  }

  const unsaved = settings && (
    settings.model !== model.trim() || String(settings.timeout_seconds) !== timeout || Boolean(key)
  );

  return (
    <section id="ai-settings" aria-labelledby="ai-settings-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      <h2 id="ai-settings-title" className="text-2xl font-medium">AI provider settings</h2>
      <p className="supporting-text mt-2">Store your own Google Gemini key. Model generation is disabled.</p>
      {settings ? (
        <form className="mt-4 space-y-4" onSubmit={save}>
          <fieldset className="space-y-4" disabled={busy}>
            <legend className="sr-only">{settings.label} settings</legend>
            <div className="grid gap-4 md:grid-cols-2">
              <label className="profile-field">
                Model ID
                <input autoComplete="off" className={inputClass} maxLength={80} onChange={(event) => setModel(event.target.value)} required value={model} />
              </label>
              <label className="profile-field">
                Timeout in seconds
                <input className={inputClass} max={30} min={1} onChange={(event) => setTimeoutSeconds(event.target.value)} required type="number" value={timeout} />
              </label>
            </div>
            <label className="profile-field block max-w-lg">
              {settings.has_api_key ? "Replace API key" : "API key"}
              <input autoComplete="off" className={inputClass} maxLength={512} onChange={(event) => setKey(event.target.value)} spellCheck={false} type="password" value={key} />
            </label>
            <p className="supporting-text">
              {settings.has_api_key ? "A key is saved. Leave the field blank to keep it." : "No API key is saved."}
            </p>
            <button className="profile-save rounded-lg border px-4 py-2" type="submit">Save settings</button>
            <p className="supporting-text">Testing asks Google for the saved model’s metadata. Use a key from an eligible free-tier project to avoid charges.</p>
            <div className="flex flex-wrap gap-2">
              <button className={actionClass} disabled={!settings.has_api_key || Boolean(unsaved)} onClick={() => void run(async () => {
                await request("test", "POST", { confirmed: true });
                setMessage("Connection verified. Google returned the selected model’s metadata.");
              })} type="button">Test connection</button>
              {settings.has_api_key && (
                <button className={actionClass} onClick={() => {
                  if (!window.confirm("Remove the saved Google Gemini key from FRIDAY?")) return;
                  void run(async () => {
                    await request("key", "DELETE");
                    await load();
                    setMessage("Saved key removed.");
                  });
                }} type="button">Remove saved key</button>
              )}
              <button className={actionClass} onClick={lock} type="button">Lock settings</button>
            </div>
          </fieldset>
        </form>
      ) : (
        <form className="mt-4 space-y-3" onSubmit={(event) => {
          event.preventDefault();
          void run(load);
        }}>
          <label className="profile-field block max-w-lg">
            Local profile token
            <input autoComplete="off" className={inputClass} disabled={busy} onChange={(event) => setToken(event.target.value)} required type="password" value={token} />
          </label>
          <button className={actionClass} disabled={busy} type="submit">Open AI settings</button>
        </form>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
    </section>
  );
}
