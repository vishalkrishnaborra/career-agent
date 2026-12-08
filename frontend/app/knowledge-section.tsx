"use client";

import { useState } from "react";
import type { FormEvent } from "react";

type KnowledgeCategory =
  | "summary"
  | "education"
  | "skill"
  | "experience"
  | "project"
  | "certification"
  | "award"
  | "language"
  | "leadership"
  | "achievement"
  | "links";

type EvidenceReference = {
  source_type: string;
  source_id: string | null;
  source_url: string | null;
  excerpt: string | null;
  recorded_at: string;
};

type KnowledgeEntry = {
  entry_id: string;
  category: KnowledgeCategory;
  data: Record<string, unknown>;
  evidence: EvidenceReference[];
  evidence_status: "evidence_backed" | "self_reported" | "unconfirmed_extracted";
  confirmation_status: "user_confirmed" | "unconfirmed";
  independently_verified: boolean;
  created_at: string;
  updated_at: string;
};

type FieldKind = "text" | "textarea" | "select" | "date" | "number" | "list";
const metricDimensions = ["time", "speed", "scale", "volume", "accuracy", "efficiency", "reliability"];
type Metric = { dimension: string; value: string; unit: string; measurement: string; outcome: string; action: string };
const emptyMetric: Metric = { dimension: "time", value: "", unit: "", measurement: "", outcome: "", action: "" };
const metricFields = { value: "Measured value", unit: "Unit", measurement: "What was measured", outcome: "Outcome", action: "Action you took" };
const metricCategories = ["experience", "project", "achievement"];
const savedMetrics = (entry: KnowledgeEntry) => Array.isArray(entry.data.metrics) ? entry.data.metrics as Metric[] : [];
type FieldDefinition = {
  key: string;
  label: string;
  kind: FieldKind;
  required?: boolean;
  options?: string[];
  defaultValue?: string;
};

type KnowledgeSectionProps = {
  backendUrl: string;
};

const categories: Array<{ value: KnowledgeCategory; label: string }> = [
  { value: "summary", label: "Professional summary" },
  { value: "education", label: "Education" },
  { value: "skill", label: "Skills" },
  { value: "experience", label: "Experience" },
  { value: "project", label: "Projects" },
  { value: "certification", label: "Certifications" },
  { value: "award", label: "Awards and competitions" },
  { value: "language", label: "Languages" },
  { value: "leadership", label: "Leadership and activities" },
  { value: "achievement", label: "Professional achievements" },
  { value: "links", label: "Professional links" },
];

const categoryFields: Record<KnowledgeCategory, FieldDefinition[]> = {
  summary: [{ key: "text", label: "Summary", kind: "textarea", required: true }],
  education: [
    { key: "university", label: "University", kind: "text" },
    { key: "degree", label: "Degree", kind: "text" },
    { key: "field_of_study", label: "Field of study", kind: "text" },
    { key: "graduation_date", label: "Graduation date", kind: "date" },
    { key: "currently_enrolled", label: "Currently enrolled", kind: "select", options: ["", "true", "false"] },
    { key: "gpa", label: "GPA", kind: "number" },
    { key: "grading_scale", label: "Grading scale", kind: "text" },
    { key: "relevant_coursework", label: "Relevant coursework (comma-separated)", kind: "list" },
  ],
  skill: [
    { key: "name", label: "Skill", kind: "text", required: true },
    {
      key: "category",
      label: "Skill type",
      kind: "select",
      options: ["technical", "interpersonal", "programming_language", "framework", "development_tool", "hardware_tool", "engineering_tool", "other"],
      defaultValue: "technical",
    },
    {
      key: "proficiency",
      label: "Proficiency",
      kind: "select",
      options: ["", "beginner", "intermediate", "advanced", "expert"],
    },
    {
      key: "experience_level",
      label: "How you have used it",
      kind: "select",
      options: ["", "studied", "used_with_assistance", "independent"],
    },
    { key: "years_experience", label: "Years of experience", kind: "number" },
  ],
  experience: [
    {
      key: "kind",
      label: "Experience type",
      kind: "select",
      required: true,
      options: ["work", "internship", "research"],
      defaultValue: "work",
    },
    { key: "organization", label: "Organization", kind: "text", required: true },
    { key: "title", label: "Title", kind: "text" },
    { key: "location", label: "Location", kind: "text" },
    { key: "start_date", label: "Start date", kind: "date" },
    { key: "end_date", label: "End date", kind: "date" },
    {
      key: "currently_working",
      label: "Currently working here",
      kind: "select",
      options: ["", "true", "false"],
    },
    { key: "summary", label: "Description", kind: "textarea" },
    { key: "accomplishments", label: "Accomplishments (comma-separated)", kind: "list" },
  ],
  project: [
    { key: "name", label: "Project name", kind: "text", required: true },
    { key: "summary", label: "Description", kind: "textarea" },
    { key: "technologies", label: "Tools and technologies (comma-separated)", kind: "list" },
    { key: "url", label: "Project URL", kind: "text" },
    { key: "start_date", label: "Start date", kind: "date" },
    { key: "end_date", label: "End date", kind: "date" },
  ],
  certification: [
    { key: "name", label: "Certification", kind: "text", required: true },
    { key: "issuer", label: "Issuer", kind: "text" },
    { key: "issued_on", label: "Issue date", kind: "date" },
    { key: "expires_on", label: "Expiry date", kind: "date" },
  ],
  award: [
    { key: "name", label: "Award or competition", kind: "text", required: true },
    { key: "issuer", label: "Issuer", kind: "text" },
    { key: "awarded_on", label: "Date", kind: "date" },
    { key: "details", label: "Details", kind: "textarea" },
  ],
  language: [
    { key: "name", label: "Language", kind: "text", required: true },
    { key: "proficiency", label: "Proficiency (self-reported)", kind: "text" },
  ],
  leadership: [
    { key: "name", label: "Activity", kind: "text", required: true },
    {
      key: "kind",
      label: "Type",
      kind: "select",
      required: true,
      options: ["leadership", "extracurricular"],
      defaultValue: "leadership",
    },
    { key: "organization", label: "Organization", kind: "text" },
    { key: "title", label: "Role", kind: "text" },
    { key: "summary", label: "Description", kind: "textarea" },
    { key: "start_date", label: "Start date", kind: "date" },
    { key: "end_date", label: "End date", kind: "date" },
  ],
  achievement: [
    { key: "name", label: "Achievement", kind: "text", required: true },
    { key: "issuer", label: "Issuer", kind: "text" },
    { key: "achieved_on", label: "Date", kind: "date" },
    { key: "details", label: "Details", kind: "textarea" },
  ],
  links: [
    { key: "linkedin", label: "LinkedIn URL", kind: "text" },
    { key: "github", label: "GitHub URL", kind: "text" },
    { key: "portfolio", label: "Portfolio URL", kind: "text" },
  ],
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isEntry(value: unknown): value is KnowledgeEntry {
  return (
    isRecord(value) &&
    typeof value.entry_id === "string" &&
    categories.some((category) => category.value === value.category) &&
    isRecord(value.data) &&
    Array.isArray(value.evidence) &&
    ["evidence_backed", "self_reported", "unconfirmed_extracted"].includes(
      String(value.evidence_status),
    ) &&
    ["user_confirmed", "unconfirmed"].includes(String(value.confirmation_status)) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string"
  );
}

async function responseError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (isRecord(body) && typeof body.detail === "string") {
      return body.detail;
    }
  } catch {
    return `The request failed (${response.status}).`;
  }
  return `The request failed (${response.status}).`;
}

function emptyForm(category: KnowledgeCategory): Record<string, string | boolean> {
  return Object.fromEntries(
    categoryFields[category].map((field) => [
      field.key,
      field.defaultValue ?? "",
    ]),
  );
}

function entryForm(entry: KnowledgeEntry): Record<string, string | boolean> {
  const form = emptyForm(entry.category);
  for (const field of categoryFields[entry.category]) {
    const value = entry.data[field.key];
    if (field.kind === "list") {
      form[field.key] = Array.isArray(value) ? value.join(", ") : "";
    } else {
      form[field.key] = value === undefined || value === null ? "" : String(value);
    }
  }
  return form;
}

function dataFromForm(
  category: KnowledgeCategory,
  form: Record<string, string | boolean>,
): Record<string, unknown> {
  const data: Record<string, unknown> = {};
  for (const field of categoryFields[category]) {
    const value = form[field.key];
    if (typeof value !== "string" || !value.trim()) {
      continue;
    }
    if (field.key === "currently_working" || field.key === "currently_enrolled") {
      data[field.key] = value === "true";
    } else if (field.kind === "number") {
      const number = Number(value);
      if (!Number.isFinite(number)) {
        throw new Error(`${field.label} must be a valid number.`);
      }
      data[field.key] = number;
    } else if (field.kind === "list") {
      data[field.key] = value.split(",").map((item) => item.trim()).filter(Boolean);
    } else {
      data[field.key] = value.trim();
    }
  }
  return data;
}

function titleForEntry(entry: KnowledgeEntry): string {
  const data = entry.data;
  const title =
    data.name ??
    data.text ??
    data.degree ??
    data.organization ??
    data.linkedin ??
    data.github ??
    data.portfolio;
  return typeof title === "string" && title.trim()
    ? title
    : categories.find((category) => category.value === entry.category)?.label ??
        "Professional information";
}

function evidenceLabel(status: KnowledgeEntry["evidence_status"]): string {
  switch (status) {
    case "evidence_backed":
      return "Evidence-backed (not independently verified)";
    case "unconfirmed_extracted":
      return "Extracted and unconfirmed";
    default:
      return "Self-reported";
  }
}

export default function KnowledgeSection({ backendUrl }: KnowledgeSectionProps) {
  const [authorizationToken, setAuthorizationToken] = useState("");
  const [entries, setEntries] = useState<KnowledgeEntry[]>([]);
  const [category, setCategory] = useState<KnowledgeCategory>("skill");
  const [filter, setFilter] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<KnowledgeEntry | null>(null);
  const [form, setForm] = useState<Record<string, string | boolean>>(
    emptyForm("skill"),
  );
  const [confirmed, setConfirmed] = useState(false);
  const [metrics, setMetrics] = useState<Metric[]>([]);
  const [confirmOverwrite, setConfirmOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [message, setMessage] = useState("");

  const token = authorizationToken.trim();
  const visibleEntries = entries.filter(
    (entry) =>
      (!filter || entry.category === filter) &&
      (!search.trim() ||
        JSON.stringify(entry).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())),
  );

  async function fetchEntries(): Promise<KnowledgeEntry[]> {
    const response = await fetch(`${backendUrl}/api/knowledge`, {
      cache: "no-store",
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!response.ok) {
      throw new Error(await responseError(response));
    }
    const data: unknown = await response.json();
    if (!Array.isArray(data) || !data.every(isEntry)) {
      throw new Error("The backend returned an invalid knowledge list.");
    }
    return data;
  }

  async function loadEntries(): Promise<void> {
    if (token.length < 32) {
      setMessage("Enter the local profile token to view professional information.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      setEntries(await fetchEntries());
      setLoaded(true);
    } catch (error) {
      setLoaded(false);
      setMessage(error instanceof Error ? error.message : "Knowledge could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  function startNewEntry(): void {
    setSelected(null);
    setForm(emptyForm(category));
    setMetrics([]);
    setConfirmed(false);
    setConfirmOverwrite(false);
    setMessage("");
  }

  function editEntry(entry: KnowledgeEntry): void {
    setSelected(entry);
    setCategory(entry.category);
    setForm(entryForm(entry));
    setMetrics(savedMetrics(entry));
    setConfirmed(entry.confirmation_status === "user_confirmed");
    setConfirmOverwrite(false);
    setMessage("");
  }

  async function saveEntry(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (token.length < 32) {
      setMessage("Enter the local profile token before saving.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const data = dataFromForm(category, form);
      if (metricCategories.includes(category)) data.metrics = metrics;
      const existingEvidence = selected?.evidence ?? [];
      const response = await fetch(
        selected
          ? `${backendUrl}/api/knowledge/${selected.entry_id}`
          : `${backendUrl}/api/knowledge`,
        {
          method: selected ? "PATCH" : "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            category,
            data,
            evidence: selected
              ? existingEvidence
              : [{ source_type: "manual" }],
            confirmed,
            confirm_overwrite: confirmOverwrite,
          }),
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      const updated: unknown = await response.json();
      if (!isEntry(updated)) {
        throw new Error("The backend returned an invalid knowledge entry.");
      }
      setEntries(await fetchEntries());
      setSelected(updated);
      setForm(entryForm(updated));
      setMetrics(savedMetrics(updated));
      setConfirmed(updated.confirmation_status === "user_confirmed");
      setConfirmOverwrite(false);
      setMessage("Professional information saved.");
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "Professional information could not be saved.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function deleteEntry(entry: KnowledgeEntry): Promise<void> {
    if (!window.confirm(`Remove "${titleForEntry(entry)}" from the knowledge base?`)) {
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(
        `${backendUrl}/api/knowledge/${entry.entry_id}?confirm=true`,
        {
          method: "DELETE",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      setEntries((current) =>
        current.filter((item) => item.entry_id !== entry.entry_id),
      );
      if (selected?.entry_id === entry.entry_id) {
        startNewEntry();
      }
      setMessage("Knowledge entry removed.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "The entry could not be removed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      id="knowledge"
      aria-labelledby="knowledge-title"
      className="document-panel mt-5 rounded-2xl border p-6 md:p-8"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">Professional information and evidence</p>
          <h2 id="knowledge-title" className="mt-3 text-2xl font-medium">
            Knowledge Base
          </h2>
        </div>
        <p className="supporting-text">
          Confirmation records your review; it does not independently verify a claim.
        </p>
      </div>

      <div className="mt-5 grid gap-4 md:grid-cols-[minmax(0,1fr)_auto]">
        <label className="profile-field">
          Local profile token
          <input
            autoComplete="off"
            className="profile-input mt-2 w-full rounded-lg border p-3"
            type="password"
            value={authorizationToken}
            onChange={(event) => setAuthorizationToken(event.target.value)}
          />
          <span className="supporting-text mt-1 block">
            Used for this session only; it is not saved in the browser.
          </span>
        </label>
        <button
          className="profile-save self-end rounded-lg border px-5 py-3"
          disabled={busy}
          onClick={() => void loadEntries()}
          type="button"
        >
          Load knowledge
        </button>
      </div>

      <div className="mt-5 grid gap-3 md:grid-cols-[1fr_1fr_auto]">
        <label className="profile-field">
          Search
          <input
            className="profile-input mt-2 w-full rounded-lg border p-3"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search professional information"
          />
        </label>
        <label className="profile-field">
          Category
          <select
            className="profile-input mt-2 w-full rounded-lg border p-3"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          >
            <option value="">All categories</option>
            {categories.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        <button
          className="retry-button self-end rounded-lg border px-4 py-3"
          disabled={busy}
          onClick={startNewEntry}
          type="button"
        >
          Add entry
        </button>
      </div>

      <p className="profile-message mt-3" role="status" aria-live="polite">
        {busy ? "Working…" : message}
      </p>

      <div className="mt-5 grid gap-6 border-t pt-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="space-y-3">
          {!loaded ? (
            <p className="supporting-text">Load the knowledge base to browse saved entries.</p>
          ) : visibleEntries.length === 0 ? (
            <p className="supporting-text">No matching professional information.</p>
          ) : (
            visibleEntries.map((entry) => (
              <article
                key={entry.entry_id}
                className="document-item rounded-xl border p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="font-medium">{titleForEntry(entry)}</h3>
                    <p className="supporting-text mt-1">
                      {categories.find((item) => item.value === entry.category)?.label} ·{" "}
                      {entry.confirmation_status === "user_confirmed"
                        ? "User-confirmed"
                        : "Unconfirmed"}{" "}
                      · {evidenceLabel(entry.evidence_status)}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => editEntry(entry)}
                      type="button"
                    >
                      Edit
                    </button>
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void deleteEntry(entry)}
                      type="button"
                    >
                      Remove
                    </button>
                  </div>
                </div>
                {entry.evidence.length > 0 && (
                  <ul className="supporting-text mt-3 space-y-1">
                    {entry.evidence.map((evidence, index) => (
                      <li key={`${evidence.source_type}-${evidence.source_id ?? index}`}>
                        Source: {evidence.source_type}
                        {evidence.source_id ? ` · ${evidence.source_id}` : ""}
                        {evidence.source_url ? ` · ${evidence.source_url}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </article>
            ))
          )}
        </div>

        <form className="space-y-4 rounded-xl border p-4" onSubmit={saveEntry}>
          <div>
            <h3 className="font-medium">
              {selected ? "Edit professional information" : "Add professional information"}
            </h3>
            <p className="supporting-text mt-1">
              Add only details you can support. Missing proficiency remains not assessed.
            </p>
          </div>
          <label className="profile-field">
            Category
            <select
              className="profile-input mt-2 w-full rounded-lg border p-3"
              disabled={Boolean(selected)}
              value={category}
              onChange={(event) => {
                const nextCategory = event.target.value as KnowledgeCategory;
                setCategory(nextCategory);
                setForm(emptyForm(nextCategory));
                setMetrics([]);
              }}
            >
              {categories.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          {categoryFields[category].map((field) => (
            <label className="profile-field block" key={field.key}>
              {field.label}
              {field.kind === "textarea" || field.kind === "list" ? (
                <textarea
                  className="profile-input mt-2 min-h-24 w-full rounded-lg border p-3"
                  required={field.required}
                  value={String(form[field.key] ?? "")}
                  onChange={(event) =>
                    setForm((current) => ({ ...current, [field.key]: event.target.value }))
                  }
                />
              ) : field.kind === "select" ? (
                <select
                  className="profile-input mt-2 w-full rounded-lg border p-3"
                  required={field.required}
                  value={String(form[field.key] ?? "")}
                  onChange={(event) =>
                    setForm((current) => ({ ...current, [field.key]: event.target.value }))
                  }
                >
                  {field.options?.map((option) => (
                    <option key={option || "not-assessed"} value={option}>
                      {option === ""
                        ? field.key === "currently_working" || field.key === "currently_enrolled"
                          ? "Not provided"
                          : "Not assessed"
                        : field.key === "currently_working" || field.key === "currently_enrolled"
                          ? option === "true"
                            ? "Yes"
                            : "No"
                          : option.replaceAll("_", " ")}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className="profile-input mt-2 w-full rounded-lg border p-3"
                  type={field.kind}
                  required={field.required}
                  value={String(form[field.key] ?? "")}
                  onChange={(event) =>
                    setForm((current) => ({ ...current, [field.key]: event.target.value }))
                  }
                />
              )}
            </label>
          ))}
          {metricCategories.includes(category) && <fieldset className="space-y-3">
            <legend className="font-medium">Measured accomplishments</legend>
            <p className="supporting-text">Enter the exact measurement and its context, then confirm it with the knowledge entry.</p>
            {metrics.map((metric, index) => <div key={index} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-2">
              <label>Metric dimension<select className="profile-input mt-1 w-full rounded-lg border p-2" value={metric.dimension}
                onChange={(event) => {
                  setMetrics(metrics.map((item, i) => i === index ? { ...item, dimension: event.target.value } : item));
                  setConfirmed(false);
                }}>{metricDimensions.map((value) => <option key={value} value={value}>{value}</option>)}</select></label>
              {(Object.keys(metricFields) as (keyof typeof metricFields)[]).map((key) => <label key={key}>{metricFields[key]}
                <input className="profile-input mt-1 w-full rounded-lg border p-2" value={metric[key]} required
                  maxLength={key === "value" ? 24 : key === "unit" ? 40 : key === "measurement" ? 120 : 160}
                  onChange={(event) => {
                    setMetrics(metrics.map((item, i) => i === index ? { ...item, [key]: event.target.value } : item));
                    setConfirmed(false);
                  }} /></label>)}
              <button className="underline text-left" type="button" disabled={busy} onClick={() => {
                setMetrics(metrics.filter((_, i) => i !== index)); setConfirmed(false);
              }}>Remove metric</button>
            </div>)}
            <button className="retry-button rounded-lg border px-4 py-2" type="button" disabled={busy || metrics.length >= 8}
              onClick={() => { setMetrics([...metrics, { ...emptyMetric }]); setConfirmed(false); }}>Add measured accomplishment</button>
          </fieldset>}
          <label className="profile-field flex items-center gap-2">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            I have reviewed and confirm this information
          </label>
          {selected?.confirmation_status === "user_confirmed" && (
            <label className="profile-field flex items-center gap-2">
              <input
                type="checkbox"
                checked={confirmOverwrite}
                onChange={(event) => setConfirmOverwrite(event.target.checked)}
              />
              I confirm changes to the existing confirmed information
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            <button
              className="profile-save rounded-lg border px-4 py-2"
              disabled={busy}
              type="submit"
            >
              Save entry
            </button>
            {selected && (
              <button
                className="retry-button rounded-lg border px-4 py-2"
                disabled={busy}
                onClick={startNewEntry}
                type="button"
              >
                Cancel edit
              </button>
            )}
          </div>
        </form>
      </div>
    </section>
  );
}
