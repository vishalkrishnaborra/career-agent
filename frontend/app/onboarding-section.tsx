"use client";

import { apiFetch } from "./session";

import { useState } from "react";
import type { FormEvent } from "react";
import { uploadEvidence } from "./document-upload";

const steps = ["personal", "professional", "preferences", "documents", "review"] as const;
type Step = (typeof steps)[number];

const labels: Record<Step, string> = {
  personal: "Personal information",
  professional: "Professional background",
  preferences: "Career preferences",
  documents: "Documents",
  review: "Review and confirm",
};
const prompts: Record<Step, string> = {
  personal: "Let’s check what’s already in your vault. Would you like to start from a resume or fill in the remaining details?",
  professional: "Are these qualifications accurate? I’ll ask you to review claims that still need confirmation.",
  preferences: "What roles and working arrangements should I look for? I’ll use your saved preferences where available.",
  documents: "Which documents should I extract evidence from? You can upload a resume or a supporting file, or continue with your existing evidence.",
  review: "Here’s what still needs your decision. Review the outstanding items before confirming your profile.",
};
const categories = [["resume", "Resume"], ["certificate", "Certificate"], ["transcript", "Transcript"],
  ["project_report", "Project report"], ["experience_letter", "Experience letter"], ["other", "Other"]];
type Master = { id: string; version: number; name: string };
type Candidate = { candidate_id: string; document_id: string; value: unknown; evidence: string; status: string };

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

export default function OnboardingSection() {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [masters, setMasters] = useState<Master[]>([]);
  const [master, setMaster] = useState("");
  const [template, setTemplate] = useState<{ id: string; version: number; status: string } | null>(null);
  const [candidate, setCandidate] = useState<Candidate | null>(null);

  async function request<T>(route: string, method = "GET", body?: unknown): Promise<T> {
    const response = await apiFetch(`/api/onboarding/${route}`, {
      method,
      headers: {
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
    setCandidate(null);
    try {
      const next = action
        ? await request<Progress>(action, "POST", body)
        : await request<Progress>("state");
      setProgress(next);
      const [report, saved] = await Promise.all([request<Review>("review"), apiFetch("/api/templates/masters", { cache: "no-store" })]);
      setReview(report);
      if (saved.ok) setMasters(await saved.json());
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

  async function extract(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const file = data.get("document");
    if (!(file instanceof File) || !file.size) return;
    setBusy(true);
    setMessage("");
    setConfirmed(false);
    try {
      await uploadEvidence(file, String(data.get("category")));
      form.reset();
      setReview(await request<Review>("review"));
      setMessage("Extraction finished locally. Review the proposed details below.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Extraction could not be completed.");
    } finally { setBusy(false); }
  }

  async function mapMaster() {
    const selected = masters.find((item) => item.id === master);
    if (!selected) return;
    setBusy(true);
    setMessage("");
    setTemplate(null);
    try {
      const result = await apiFetch("/api/templates/masters/" + selected.id + "/working-template", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_version: selected.version }),
      });
      const data = await result.json();
      if (!result.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Template mapping failed.");
      setTemplate(data);
      setMessage(data.status === "ready" ? "Content slots mapped and source validated. Check the exact PDF before locking or making it default."
        : "The working template needs a mapping review.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Template mapping failed.");
    } finally { setBusy(false); }
  }

  async function reviewCandidate(documentId: string, candidateId: string, decision?: "approve" | "reject") {
    setBusy(true);
    setMessage("");
    setConfirmed(false);
    const path = "/api/documents/" + documentId + "/candidates";
    try {
      const result = await apiFetch(path + (decision ? "/" + candidateId : ""), {
        method: decision ? "PATCH" : "GET", cache: "no-store",
        ...(decision && { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision }) }),
      });
      const data = await result.json();
      if (!result.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Candidate review failed.");
      if (decision) {
        setCandidate(null);
        setReview(await request<Review>("review"));
      } else {
        const item = (data as Candidate[]).find((item) => item.candidate_id === candidateId && item.status === "pending");
        if (!item) throw new Error("This item has changed. Refresh the review.");
        setCandidate(item);
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Candidate review failed.");
    } finally { setBusy(false); }
  }

  function lock() {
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
          {review && !complete && step !== "review" && <section className="mt-4 space-y-2" aria-label="Onboarding still needed">
            <h3 className="font-medium">Still needed</h3>
            {review.missing_required.length > 0 && <p className="supporting-text">
              {review.missing_required.map(fieldLabel).join(" · ")}
            </p>}
            {(review.pending_documents.length > 0 || review.unconfirmed.length > 0) && <p className="supporting-text">
              {review.pending_documents.length} extracted details and {review.unconfirmed.length} evidence entries to review
            </p>}
            <button className={button} type="button" disabled={busy} onClick={() => void refresh("step", "review")}>
              Open consolidated review
            </button>
          </section>}
          <div className="mt-6 space-y-4 border-t pt-5">
            <h3 className="font-medium">{labels[step]}</h3>
            <p className="rounded-lg border p-3"><strong>FRIDAY</strong> · {prompts[step]}</p>
            {complete && <p className="supporting-text">Onboarding is complete.</p>}
            {editor && <a className="underline" href={`#${editor.id}`}>{editor.label}</a>}
            {step === "personal" && <button className={button} type="button" disabled={busy}
              onClick={() => void refresh("step", "documents")}>Start with a resume</button>}
            {step === "documents" && <>
              <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => void extract(event)}>
                <label className="block">Resume or supporting document
                  <input className="profile-input block rounded border p-2" type="file" name="document"
                    accept=".pdf,.docx,.txt,.md,.markdown,.tex,.latex" required disabled={busy} />
                </label>
                <label className="block">Document category
                  <select className="profile-input block rounded border p-2" name="category" disabled={busy}>
                    {categories.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                  </select>
                </label>
                <button className={primary} type="submit" disabled={busy}>Upload and extract locally</button>
              </form>
              {masters.length > 0 ? <div className="flex flex-wrap items-end gap-2">
                <label className="block">Saved LaTeX master
                  <select className="profile-input block rounded border p-2" value={master} disabled={busy}
                    onChange={(event) => { setMaster(event.target.value); setTemplate(null); }}>
                    <option value="">Choose a saved master</option>
                    {masters.map((item) => <option key={item.id} value={item.id}>{item.name} · v{item.version}</option>)}
                  </select>
                </label>
                <button className={button} type="button" disabled={busy || !master} onClick={() => void mapMaster()}>Map working template</button>
                {template && <a className="underline" href="#resume-templates" onClick={() =>
                  window.dispatchEvent(new CustomEvent("friday:open-template", { detail: template.id }))}>Review mapped template and PDF</a>}
                {!template && <a className="underline" href="#resume-templates">Open template editor</a>}
              </div> : <a className="underline" href="#resume-templates">Import a master LaTeX layout if you have one</a>}
            </>}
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
                      <button type="button" className="underline" disabled={busy}
                        onClick={() => void reviewCandidate(item.document_id, item.candidate_id)}>{fieldLabel(item.field)}</button>
                      {item.conflict ? " conflicts with a confirmed value" : " awaits review"}
                      {candidate?.candidate_id === item.candidate_id && <div className="my-2 space-y-2 rounded border p-3">
                        <pre className="whitespace-pre-wrap break-words">{typeof candidate.value === "string"
                          ? candidate.value : JSON.stringify(candidate.value, null, 2)}</pre>
                        <p className="whitespace-pre-wrap">{candidate.evidence}</p>
                        <p>{item.conflict ? "Resolve the conflict in your profile before approving this value." : "Approval adds this extracted detail to your local profile."}</p>
                        <div className="flex flex-wrap gap-2">
                          <button className={primary} type="button" disabled={busy || item.conflict}
                            onClick={() => void reviewCandidate(item.document_id, item.candidate_id, "approve")}>Approve this detail</button>
                          <button className={button} type="button" disabled={busy}
                            onClick={() => void reviewCandidate(item.document_id, item.candidate_id, "reject")}>Reject this detail</button>
                        </div>
                      </div>}
                    </li>
                  ))}
                </ul>
                <a className="underline" href="#documents">Review extracted details in Documents</a>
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
                  {step === "documents" && pending.length === 0 ? "Continue to final review" : "Save progress and continue"}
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
              {step === "review" && <a className="underline self-center" href="#activation-checklist">Review background activation checklist</a>}
              <button className={button} disabled={busy} onClick={() => void refresh()} type="button">Refresh review</button>
              <button className={button} disabled={busy} onClick={lock} type="button">Close onboarding</button>
            </div>
          </div>
        </>
      )}
      <p className="profile-message mt-3" role="status">{busy ? "Checking onboarding progress…" : message}</p>
    </section>
  );
}
