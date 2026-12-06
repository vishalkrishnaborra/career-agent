"use client";

import { useState } from "react";
import type { FormEvent } from "react";

const steps = ["personal", "professional", "preferences", "documents", "review"] as const;
type Step = (typeof steps)[number];

const labels: Record<Step, string> = {
  personal: "Personal information",
  professional: "Professional background",
  preferences: "Career preferences",
  documents: "Documents",
  review: "Review and confirm",
};

const editors = {
  personal: { id: "profile-private", label: "Edit private details" },
  professional: { id: "knowledge", label: "Open Knowledge Base" },
  preferences: { id: "profile", label: "Edit career preferences" },
  documents: { id: "documents", label: "Open Documents" },
};

const fieldLabels: Record<string, string> = {
  professional: "At least one professional entry",
  "personal.email_addresses": "Email address",
  "personal.phone_numbers": "Phone number",
  "preferences.preferred_country_weights": "Country preferences",
};

function fieldLabel(path: string) {
  const name = path.split(".").at(-1)?.replaceAll("_", " ") ?? path;
  return fieldLabels[path] ?? name.charAt(0).toUpperCase() + name.slice(1);
}

type Progress = {
  current_step: Step;
  completed_steps: Step[];
  onboarding_complete: boolean;
};

type Review = {
  missing_required: string[];
  missing_optional: string[];
  pending_documents: {
    document_id: string;
    candidate_id: string;
    field: string;
    conflict: boolean;
  }[];
  unconfirmed: { entry_id: string; category: string; label: string }[];
  can_complete: boolean;
};

export default function OnboardingSection({ backendUrl }: { backendUrl: string }) {
  const [token, setToken] = useState("");
  const [progress, setProgress] = useState<Progress | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function request<T>(route: string, method = "GET", body?: unknown): Promise<T> {
    const response = await fetch(`${backendUrl}/api/onboarding/${route}`, {
      method,
      headers: {
        Authorization: `Bearer ${token.trim()}`,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(typeof error.detail === "string" ? error.detail : "Onboarding request failed.");
    }
    return response.json();
  }

  async function refresh(action?: string, body?: unknown) {
    setBusy(true);
    setMessage("");
    setConfirmed(false);
    try {
      const next = action
        ? await request<Progress>(action, "POST", body)
        : await request<Progress>("state");
      setProgress(next);
      setReview(await request<Review>("review"));
    } catch (error) {
      setReview(null);
      setMessage(error instanceof Error ? error.message : "Onboarding could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  function unlock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void refresh();
  }

  function lock() {
    setToken("");
    setProgress(null);
    setReview(null);
    setConfirmed(false);
    setMessage("");
  }

  const step = progress?.current_step ?? "personal";
  const complete = progress?.onboarding_complete && review?.can_complete;
  const editor = step === "review" ? null : editors[step];
  const missing = review?.missing_required.filter((field) =>
    step === "review" || field === step || field.startsWith(`${step}.`),
  ) ?? [];
  const optional = review?.missing_optional.filter((field) =>
    step === "review" || field.startsWith(`${step}.`),
  ) ?? [];
  const pending = step === "review" || step === "documents" ? review?.pending_documents ?? [] : [];
  const unconfirmed = step === "review" || step === "professional" ? review?.unconfirmed ?? [] : [];
  const button = "retry-button rounded-lg border px-4 py-2";
  const primary = "profile-save rounded-lg border px-4 py-2";

  return (
    <section id="onboarding" aria-labelledby="onboarding-title" className="info-panel mt-5 rounded-2xl border p-6 md:p-8">
      <h2 id="onboarding-title" className="text-2xl font-medium">Guided onboarding</h2>
      {!progress ? (
        <form className="mt-4 space-y-3" onSubmit={unlock}>
          <label className="profile-field block max-w-lg">
            Local profile token
            <input
              autoComplete="off"
              className="profile-input mt-2 w-full rounded-lg border p-3"
              disabled={busy}
              onChange={(event) => setToken(event.target.value)}
              required
              type="password"
              value={token}
            />
          </label>
          <button className={primary} disabled={busy} type="submit">Open onboarding</button>
        </form>
      ) : (
        <>
          <nav aria-label="Onboarding steps" className="mt-4 flex flex-wrap gap-2">
            {steps.map((item) => (
              <button
                aria-current={item === step ? "step" : undefined}
                className={item === step ? primary : button}
                disabled={busy}
                key={item}
                onClick={() => void refresh("step", item)}
                type="button"
              >
                {labels[item]}{(item === "review" ? complete : progress.completed_steps.includes(item)) ? " ✓" : ""}
              </button>
            ))}
          </nav>
          <div className="mt-6 space-y-4 border-t pt-5">
            <h3 className="font-medium">{labels[step]}</h3>
            {complete && <p className="supporting-text">Onboarding is complete.</p>}
            {editor && <a className="underline" href={`#${editor.id}`}>{editor.label}</a>}
            {step === "documents" && (
              <p className="supporting-text">Upload a résumé or supporting document, then approve or reject extracted details. You can continue without uploading a file.</p>
            )}
            {missing.length > 0 && (
              <div>
                <h4 className="font-medium">Required information</h4>
                <ul className="supporting-text list-disc pl-5">
                  {missing.map((field) => <li key={field}>{fieldLabel(field)}</li>)}
                </ul>
              </div>
            )}
            {optional.length > 0 && (
              <details>
                <summary>Optional information</summary>
                <ul className="supporting-text list-disc pl-5">
                  {optional.map((field) => <li key={field}>{fieldLabel(field)}</li>)}
                </ul>
                <button className="mt-2 underline" disabled={busy} onClick={() => void refresh("skip", optional)} type="button">
                  Skip these optional fields
                </button>
              </details>
            )}
            {pending.length > 0 && (
              <div>
                <h4 className="font-medium">Extracted details to review</h4>
                <ul className="supporting-text list-disc pl-5">
                  {pending.map((item) => (
                    <li key={item.candidate_id}>
                      {fieldLabel(item.field)}{item.conflict ? " conflicts with a confirmed value" : " awaits review"}
                    </li>
                  ))}
                </ul>
                {step === "review" && <a className="underline" href="#documents">Review extracted details in Documents</a>}
              </div>
            )}
            {unconfirmed.length > 0 && (
              <div>
                <h4 className="font-medium">Qualifications to confirm</h4>
                <ul className="supporting-text list-disc pl-5">
                  {unconfirmed.map((item) => <li key={item.entry_id}>{fieldLabel(item.category)} · {item.label}</li>)}
                </ul>
                {step === "review" && <a className="underline" href="#knowledge">Confirm entries in Knowledge Base</a>}
              </div>
            )}
            {step === "review" && missing.length > 0 && (
              <p className="supporting-text">Use the steps above to return to the relevant editor.</p>
            )}
            {step === "review" && review?.can_complete && !complete && (
              <label className="profile-check">
                <input className="profile-checkbox" type="checkbox" checked={confirmed} disabled={busy} onChange={(event) => setConfirmed(event.target.checked)} />
                I reviewed my profile and confirm the information is accurate.
              </label>
            )}
            <div className="flex flex-wrap gap-2">
              {step !== "review" && (
                <button className={primary} disabled={busy || !review || missing.length > 0 || pending.length > 0} onClick={() => void refresh("complete-step", step)} type="button">
                  Save progress and continue
                </button>
              )}
              {step === "review" && !complete && (
                <button className={primary} disabled={busy || !review?.can_complete || !confirmed} onClick={() => void refresh("finalize", { confirmed: true })} type="button">
                  Confirm profile
                </button>
              )}
              {step === "review" && complete && (
                <button className={button} disabled={busy} onClick={() => void refresh("reopen")} type="button">Reopen onboarding</button>
              )}
              <button className={button} disabled={busy} onClick={() => void refresh()} type="button">Refresh review</button>
              <button className={button} disabled={busy} onClick={lock} type="button">Lock onboarding</button>
            </div>
          </div>
        </>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Checking onboarding progress…" : message}</p>
    </section>
  );
}
