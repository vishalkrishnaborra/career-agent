"use client";

import { apiFetch } from "./session";

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import ApplicationBatchPanel from "./application-batch-panel";
import { ApplicationBoard, ApplicationPreparationMonitor, type TrackerCard } from "./application-workspace";
import RecruitmentPanel from "./recruitment-panel";
import OutreachPanel from "./outreach-panel";
import InterviewPanel from "./interview-panel";

type Career = { id: string; name: string };
type Job = { id: string; title: string | null; company: string | null };
type Scope = { country?: string | null; employer?: string | null; role?: string | null; career_id?: string | null };
type Render = { draft_id: string; version: number; render_id: string };
type Fact = { entry_id: string; text: string };
type Question = {
  id: string; text: string; standard?: string | null; required: boolean; status: string;
  value?: unknown; evidence?: string[]; suggestions?: Fact[];
  kind?: "screening" | "manual"; evidence_term?: string | null;
};
type Entry = {
  id: string; job_id: string; version: number; title: string | null; company: string | null;
  career_id: string | null; prepared: string | null;
};
type Application = Entry & {
  external?: { submitted_at: string; status: string; resume: Render | null; checked: string | null;
    monitor: boolean; intervention: string | null; can_monitor: boolean };
  intervention?: string | null;
  recruitment?: { kind: string; received: string } | null;
  application_link: string | null;
  context: Scope; country_override: string | null; ready: boolean; concerns: string[]; unanswered: number;
  questions: Question[]; standard_fields: string[];
  documents: Record<"resume" | "letter", { scope: Render | null; status: string }>;
  document_options?: Record<"resume" | "letter", Render[]>;
  eligibility_checks: { criterion: string; outcome: string; explanation: string }[];
  missing_qualifications: string[];
};
type Answer = {
  id: string; version: number; question: string; answer: string; scope: Scope; evidence_ids: string[];
  valid_until: string | null; status: string; created: string; confirmed: boolean;
};
type Workspace = { applications: (Entry & TrackerCard)[]; careers: Career[]; jobs: Job[]; fields: Record<string, string>; more: boolean };
type TimelineEntry = { channel: string; label: string; at: string };
type Editor = { id?: string; version?: number; question: string; answer: string; scope: Scope; evidence: string; valid: string };
type BrowserInspection = {
  id: string; application_id: string; status: string;
  report: { platform: string; multi_step: boolean; step_count: number;
    completion?: { filled: number; unresolved: number[]; required_unresolved: number; remaining_steps: boolean };
    fields: {
    label: string; context: string; type: string; required: boolean; mapping: string;
    standard: string | null; availability: string; fill_status?: string;
  }[] } | null;
};
type Execution = { status: string; receipt?: string | null };
type LiveReview = {
  status: string; review_id?: string; destination?: string; can_submit?: boolean; requires_transfer?: boolean;
  items?: { label: string; value?: string | boolean; file?: string; sha256?: string }[];
  unresolved?: { label: string; required: boolean }[];
};

const button = "retry-button rounded-lg border px-4 py-2";
const input = "profile-input mt-1 w-full rounded-lg border p-2";
const blank: Editor = { question: "", answer: "", scope: {}, evidence: "", valid: "" };
const labels: Record<string, string> = {
  answered: "Confirmed answer available", ambiguous: "Choose the applicable detail", missing: "Information needed",
  outdated: "Reconfirmation needed", conflicting: "Conflicting information", manual: "Requires manual handling",
  incomplete: "Confirmed fields are incomplete", unconfirmed: "Answer needs confirmation", review: "Evidence available for review",
  approved: "Approved PDF attached", job_unavailable: "The listing is unavailable", career_required: "Choose a career profile",
  country_conflict: "The country conflicts with the listing", uncertain: "Eligibility needs review",
  ineligible: "Eligibility requirements are unmet", missing_qualifications: "Qualifications need review",
  duplicate_listing: "Multiple records refer to a merged listing",
  resume_outdated: "The attached resume needs a current approval",
  letter_outdated: "The attached cover letter needs a current approval",
};
const label = (key: string) => labels[key] ?? key;
const browserStatus: Record<string, string> = {
  starting: "Starting", inspecting: "Inspecting the selected page", preview: "Read-only preview open",
  filled_preview: "Filled local preview open",
  closed: "Preview closed", interrupted: "Interrupted. Start another inspection to retry.",
  cancelled: "Cancelled", manual: "Handed off to your browser", timed_out: "Session timed out",
  captcha: "CAPTCHA detected", mfa: "Verification required", login: "Sign-in required",
  expired: "Listing expired", restricted: "Site restricted access", unsupported: "No supported form found",
  manual_navigation: "Site requested navigation", manual_only: "Site requires manual browsing",
  restricted_network: "The address is outside the allowed network scope", unavailable: "Page unavailable",
  policy_blocked: "Supervisor stopped inspection", browser_unavailable: "Chromium preview unavailable",
  dynamic_not_permitted: "Dynamic inspection is outside the configured site scope",
  failed: "Inspection failed", listing_changed: "The application link changed",
  ambiguous_status: "The portal status needs review",
  conflicting_status: "The portal and recruitment records disagree",
  job_details_unavailable: "Enter the job details manually if needed",
};
const externalStatuses: Record<string, string> = {
  submitted: "Submitted", acknowledged: "Received or under review", interview: "Interview",
  assessment: "Assessment", offer: "Offer", rejected: "Rejected",
};
const browserActive = (inspection: BrowserInspection | null) =>
  !!inspection && ["starting", "inspecting", "preview", "filled_preview"].includes(inspection.status);
const fillLabels: Record<string, string> = {
  filled: "Filled locally", attached: "Exact approved PDF attached locally",
  validation_required: "Check the field format or options", document_missing: "Select an approved PDF",
  document_outdated: "The selected PDF needs current approval", unsupported_file: "This field does not accept a PDF",
  field_error: "The control needs manual attention",
};
const title = (item: Pick<Job, "title" | "company">) => [item.title ?? "Untitled listing", item.company].filter(Boolean).join(" · ");
const field = (form: FormData, name: string) => String(form.get(name) ?? "").trim();

function answerText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.map(answerText).join("\n");
  if (typeof value === "object") return Object.entries(value).map(([key, item]) =>
    key.replaceAll("_", " ") + " · " + (Array.isArray(item) ? item.join(", ") : String(item))).join("\n");
  return String(value);
}

export default function ApplicationSection({ view }: { view: string }) {
  const tracker = view === "tracker";
  const reviewing = view === "application-review";
  const showingHistory = view === "application-history";
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [offset, setOffset] = useState(0);
  const [selectedJob, setSelectedJob] = useState<Job | null>(null);
  const [incomingJobs, setIncomingJobs] = useState<Job[]>([]);
  const [selectedRecords, setSelectedRecords] = useState<string[]>([]);
  const [preparationRun, setPreparationRun] = useState("");
  const [reviewTarget, setReviewTarget] = useState<{ kind: string; id: string; application?: string } | null>(null);
  const [timeline, setTimeline] = useState<TimelineEntry[] | null>(null);
  const [requestedApplication, setRequestedApplication] = useState("");
  const [detail, setDetail] = useState<Application | null>(null);
  const [queue, setQueue] = useState<{ items: Application[]; more: boolean } | null>(null);
  const [queueOffset, setQueueOffset] = useState(0);
  const [answers, setAnswers] = useState<Answer[] | null>(null);
  const [editor, setEditor] = useState<Editor>(blank);
  const [history, setHistory] = useState<Answer[] | null>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [workflowId, setWorkflowId] = useState("");
  const [inspection, setInspection] = useState<BrowserInspection | null>(null);
  const [sitePermitted, setSitePermitted] = useState(false);
  const [dynamicInspection, setDynamicInspection] = useState(false);
  const [handoffAuthorized, setHandoffAuthorized] = useState(false);
  const [livePermitted, setLivePermitted] = useState(false);
  const [liveAuthorized, setLiveAuthorized] = useState(false);
  const [transferAuthorized, setTransferAuthorized] = useState(false);
  const [liveReview, setLiveReview] = useState<LiveReview | null>(null);
  const [execution, setExecution] = useState<Execution | null>(null);
  const [dispatching, setDispatching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const runKey = useRef<{ scope: string; id: string } | null>(null);

  useEffect(() => {
    function select(event: Event) {
      const item = (event as CustomEvent<Job>).detail;
      if (item?.id) setSelectedJob(item);
    }
    window.addEventListener("friday:prepare-application", select);
    function selectBatch(event: Event) {
      const items = (event as CustomEvent<Job[]>).detail;
      if (Array.isArray(items) && items.length <= 6) setIncomingJobs(items.filter((item) => item?.id));
    }
    window.addEventListener("friday:prepare-applications-batch", selectBatch);
    function selectRun(event: Event) {
      const id = (event as CustomEvent<string>).detail;
      if (typeof id === "string" && /^[\da-f-]{36}$/i.test(id)) setPreparationRun(id);
    }
    window.addEventListener("friday:open-application-preparation", selectRun);
    function reviewSelection(event: Event) {
      const target = (event as CustomEvent<typeof reviewTarget>).detail;
      if (target && typeof target.id === "string" && /^[\da-f-]{36}$/i.test(target.id)) setReviewTarget(target);
    }
    window.addEventListener("friday:open-approval-record", reviewSelection);
    function selectRecord(event: Event) {
      const id = (event as CustomEvent<string>).detail;
      if (/^[\da-f-]{36}$/i.test(id)) setRequestedApplication(id);
    }
    window.addEventListener("friday:open-application-record", selectRecord);
    return () => {
      window.removeEventListener("friday:prepare-application", select);
      window.removeEventListener("friday:prepare-applications-batch", selectBatch);
      window.removeEventListener("friday:open-application-preparation", selectRun);
      window.removeEventListener("friday:open-approval-record", reviewSelection);
      window.removeEventListener("friday:open-application-record", selectRecord);
    };
  }, []);

  useEffect(() => {
    if (!workspace || !requestedApplication || dispatching || busy) return;
    setRequestedApplication("");
    void act(() => open(requestedApplication));
  }, [workspace, requestedApplication, dispatching, busy]);

  useEffect(() => {
    if (!detail?.id) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const response = await apiFetch("/api/applications/" + detail.id + "/browser", {
          cache: "no-store",
        });
        if (!response.ok || stopped) return;
        const next: BrowserInspection | null = await response.json();
        if (!stopped) {
          setInspection(next);
          if (browserActive(next)) timer = setTimeout(read, 1000);
        }
      } catch {
        if (!stopped) setMessage("Browser status is temporarily unavailable.");
      }
    };
    void read();
    return () => { stopped = true; clearTimeout(timer); };
  }, [detail?.id, inspection?.id, inspection?.status]);

  async function request<T>(path = "", method = "GET", body?: object): Promise<T> {
    const response = await apiFetch("/api/applications" + path, {
      method, cache: "no-store", headers: {
        ...(body ? { "Content-Type": "application/json" } : {}) }, body: body ? JSON.stringify(body) : undefined,
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Application request failed.");
    return payload;
  }

  async function act(action: () => Promise<void>) {
    setBusy(true); setMessage("");
    try { await action(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Application request failed."); }
    finally { setBusy(false); }
  }

  async function refresh(page = offset) {
    setWorkspace(await request<Workspace>("?offset=" + page));
    setOffset(page);
    setSelectedRecords([]);
  }

  async function planPreparation(body: object) {
    const result = await request<{ workflow: { id: string } | null; issues: { job_id: string; issue: string }[] }>(
      "/preparation-batch", "POST", { ...body, request_id: crypto.randomUUID() },
    );
    setPreparationRun(result.workflow?.id ?? "");
    setMessage(result.issues.map((issue) =>
      `${incomingJobs.find((job) => job.id === issue.job_id)?.title ?? "Job"}: ${issue.issue}`).join(" · "));
    setIncomingJobs([]);
    await refresh(0);
  }

  function reviewRecord(identifier: string) {
    void act(async () => {
      await open(identifier);
      if (view === "needs-attention") window.location.hash = "application-record";
      requestAnimationFrame(() => document.getElementById("application-record")?.scrollIntoView({ block: "start" }));
    });
  }

  async function open(identifier: string) {
    if (detail?.id !== identifier) await closeInspection();
    const next = await request<Application>("/" + identifier + "?options=true");
    if (detail?.id !== identifier) {
      setTimeline(null);
      setInspection(null);
      setHandoffAuthorized(false);
      setLiveReview(null);
      setLiveAuthorized(false);
      setLivePermitted(false);
      setExecution(await request<Execution | null>("/" + identifier + "/execution"));
    }
    if (detail?.id !== identifier || detail.application_link !== next.application_link) {
      setSitePermitted(false);
      setDynamicInspection(false);
    }
    setDetail(next);
    setQuestion(null);
    if (detail?.id !== identifier) setWorkflowId("");
  }

  async function closeInspection() {
    if (inspection && browserActive(inspection)) {
      await request("/" + inspection.application_id + "/browser/" + inspection.id, "DELETE");
    }
    setInspection(null);
    setHandoffAuthorized(false);
    setLiveReview(null);
    setLiveAuthorized(false);
    setTransferAuthorized(false);
  }

  async function submitLive(application: Application, review: LiveReview) {
    setDispatching(true);
    setMessage("");
    try {
      setExecution(await request<Execution>("/" + application.id + "/execution", "POST", {
        review_id: review.review_id, expected_version: application.version,
        expected_link: application.application_link, authorize: liveAuthorized, transfer: transferAuthorized,
      }));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Refresh submission status before taking further action.");
      try { setExecution(await request<Execution | null>("/" + application.id + "/execution")); } catch {}
    } finally {
      setDispatching(false);
      setLiveReview(null);
      setLiveAuthorized(false);
      setTransferAuthorized(false);
    }
  }

  async function handoff(application: Application) {
    const tab = window.open("about:blank", "_blank");
    if (!tab) throw new Error("Allow pop-ups to open the employer page.");
    tab.opener = null;
    try {
      const result = await request<{ url: string }>("/" + application.id + "/browser/manual", "POST", {
        expected_version: application.version, expected_link: application.application_link,
        authorized: handoffAuthorized,
      });
      const link = new URL(result.url);
      if (link.protocol !== "https:" || link.username || link.password) throw new Error("Invalid application link.");
      const anchor = tab.document.createElement("a");
      anchor.href = link.href;
      anchor.rel = "noreferrer";
      tab.document.body.append(anchor);
      anchor.click();
      setInspection(await request<BrowserInspection | null>("/" + application.id + "/browser"));
      setHandoffAuthorized(false);
    } catch (error) {
      tab.close();
      throw error;
    }
  }

  async function downloadApproved(application: Pick<Application, "job_id">, kind: "resume" | "letter", scope: Render) {
    const route = kind === "resume" ? "approved-documents" : "approved-cover-letters";
    const response = await apiFetch("/api/tailoring/" + route + "/" + application.job_id + "/" +
      scope.draft_id + "/" + scope.version + "/" + scope.render_id, {
      cache: "no-store",
    });
    if (!response.ok || !response.headers.get("Content-Type")?.startsWith("application/pdf")) {
      throw new Error("The approved PDF is unavailable. Refresh readiness and review the document.");
    }
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = kind === "resume" ? "resume.pdf" : "cover-letter.pdf";
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function mutate(path: string, method: string, body: object) {
    const result = await request<Application>(path, method, body);
    await open(result.id);
  }

  async function loadQueue(page = queueOffset) {
    setQueue(await request("/review?offset=" + page));
    setQueueOffset(page);
  }

  async function refreshBank() { setAnswers(await request<Answer[]>("/answers")); }

  function editAnswer(answer: Answer) {
    setHistory(null);
    setEditor({ id: answer.id, version: answer.version, question: answer.question, answer: answer.answer,
      scope: answer.scope, evidence: answer.evidence_ids.join(", "), valid: answer.valid_until ?? "" });
  }

  function submitAnswer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void act(async () => {
      const saved = await request<Answer>("/answers" + (editor.id ? "/" + editor.id : ""), editor.id ? "PUT" : "POST", {
        question: editor.question, answer: editor.answer, scope: editor.scope,
        evidence_ids: editor.evidence.split(",").map((value) => value.trim()).filter(Boolean),
        valid_until: editor.valid || null, ...(editor.id ? { expected_version: editor.version } : {}),
      });
      editAnswer(saved);
      await refreshBank();
      if (detail) await open(detail.id);
      setMessage("Answer draft saved. Review and confirm it before reuse.");
    });
  }

  function reviewAnswer(answer: Answer, confirmed: boolean) {
    void act(async () => {
      const saved = await request<Answer>("/answers/" + answer.id + "/confirmation?confirmed=" + confirmed,
        "POST", { expected_version: answer.version });
      if (editor.id === saved.id) editAnswer(saved);
      await refreshBank();
      if (detail) await open(detail.id);
      setMessage(confirmed ? "Answer revision confirmed." : "Answer confirmation withdrawn.");
    });
  }

  const path = detail ? "/" + detail.id : "";
  const answerScope = (scope: Scope) => [scope.country, scope.employer, scope.role,
    workspace?.careers.find((career) => career.id === scope.career_id)?.name].filter(Boolean).join(" · ") || "Any context";

  return <section id="applications" className={tracker ? "info-panel mt-5 rounded-2xl border p-6 md:p-8" : "mt-5"}>
    {!workspace ? <form className="mt-3 space-y-2" onSubmit={(event) => { event.preventDefault(); void act(() => refresh(0)); }}>
      <button data-open-workspace className={button} type="submit" disabled={busy}>Open applications</button>
    </form> : <div className="mt-4 space-y-5">
      <div hidden={!tracker} className="space-y-5">
      <ApplicationBoard cards={workspace.applications} busy={busy || dispatching} selected={selectedRecords}
        setSelected={setSelectedRecords} open={reviewRecord} />
      <div className="flex flex-wrap items-center gap-3">
        <a className="underline" href="#application-intervention">Manual intervention</a>
        <button type="button" className={button} disabled={busy || dispatching || !selectedRecords.length}
          onClick={() => void act(() => planPreparation({ items: workspace.applications.filter((entry) =>
            selectedRecords.includes(entry.id)).map(({ id, version }) => ({ application_id: id, version })) }))}>
          Plan preparation for selected records</button>
      </div>
      {incomingJobs.length > 0 && <form className="space-y-2 rounded-lg border p-3" onSubmit={(event) => {
        event.preventDefault();
        const career = field(new FormData(event.currentTarget), "career");
        void act(() => planPreparation({ job_ids: incomingJobs.map((job) => job.id), career_id: career || null }));
      }}>
        <h3 className="font-semibold">Selected jobs</h3>
        <ul className="list-disc pl-5">{incomingJobs.map((job) => <li key={job.id}>{title(job)}</li>)}</ul>
        <label className="block max-w-sm">Batch career profile
          <select className={input} name="career"><option value="">Match each job to a profile</option>
            {workspace.careers.map((career) => <option value={career.id} key={career.id}>{career.name}</option>)}
          </select>
        </label>
        <button className={button} type="submit" disabled={busy || dispatching}>Open records and plan preparation</button>
      </form>}
      {preparationRun && <div id="application-preparation-progress"><ApplicationPreparationMonitor
        key={preparationRun} id={preparationRun} cards={workspace.applications} open={reviewRecord}
        finished={() => void refresh().catch(() => setMessage("Refresh the board to see the latest records."))} /></div>}
      <form id="application-preparation" className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
        event.preventDefault();
        if (dispatching) return;
        const form = new FormData(event.currentTarget);
        void act(async () => {
          const created = await request<Application>("", "POST", { job_id: field(form, "job"), career_id: field(form, "career") || null });
          await open(created.id);
          await refresh(0);
        });
      }}>
        <label className="block min-w-56 flex-1">Target job
          <select className={input} key={selectedJob?.id ?? ""} defaultValue={selectedJob?.id ?? ""} name="job" required disabled={busy}>
            <option value="">Choose a shortlisted job</option>
            {selectedJob && !workspace.jobs.some((job) => job.id === selectedJob.id) &&
              <option value={selectedJob.id}>{title(selectedJob)}</option>}
            {workspace.jobs.map((job) => <option value={job.id} key={job.id}>{title(job)}</option>)}
          </select>
        </label>
        <label className="block min-w-48">Career profile
          <select className={input} name="career" disabled={busy}>
            <option value="">Match from configured profiles</option>
            {workspace.careers.map((career) => <option value={career.id} key={career.id}>{career.name}</option>)}
          </select>
        </label>
        <button className={button} type="submit" disabled={busy || dispatching}>Open or create application</button>
      </form>
      </div>
      <div hidden={!showingHistory} className="space-y-4">
      <h3 className="font-medium">Recorded submissions and outcomes</h3>
      {!workspace.applications.some((item) => ["submitted", "interview", "outcome"].includes(item.lane) || item.recruitment) &&
        <p className="supporting-text">No submissions or recruitment outcomes on this page.</p>}
      <ul className="space-y-2">{workspace.applications.filter((item) =>
        ["submitted", "interview", "outcome"].includes(item.lane) || item.recruitment).map((item) => <li key={item.id}>
        <button type="button" className="underline" disabled={busy || dispatching} onClick={() => reviewRecord(item.id)}>{title(item)}</button>
        <span className="supporting-text"> · {label(item.recruitment?.kind ?? item.execution_status ?? item.lane)}</span>
      </li>)}</ul>
      <details id="external-applications">
        <summary>Record a manually submitted application</summary>
        <form className="grid gap-3 pt-3 sm:grid-cols-2" onSubmit={(event) => {
          event.preventDefault();
          const element = event.currentTarget;
          const form = new FormData(element);
          void act(async () => {
            const selected = form.has("use_record") ? detail : null;
            const date = new Date(field(form, "submitted") + "T00:00:00");
            const resume = field(form, "resume");
            const result = await request<{ id: string }>("/external", "POST", {
              job_id: selected?.job_id ?? null, job_url: selected ? null : field(form, "job_url") || null,
              title: field(form, "title") || null, company: field(form, "company") || null,
              status_url: field(form, "status_url") || null, reference: field(form, "reference") || null,
              submitted_at: date.toISOString(), status: field(form, "status"),
              resume: selected && resume ? JSON.parse(resume) : null,
              fetch_details: form.has("fetch_details"), monitor: form.has("monitor"), confirmed: form.has("confirmed"),
            });
            element.reset();
            await open(result.id);
            await refresh(0);
          });
        }}>
          {detail && <label className="sm:col-span-2"><input type="checkbox" name="use_record" /> Use the open application record</label>}
          <label>Public job URL<input type="url" name="job_url" className={input} maxLength={2048} /></label>
          <label>Submission date<input type="date" name="submitted" className={input} required /></label>
          <label>Role title<input name="title" maxLength={150} className={input} /></label>
          <label>Employer<input name="company" maxLength={150} className={input} /></label>
          <label>Application status link<input type="password" name="status_url" maxLength={2048} autoComplete="off" className={input} /></label>
          <label>Application reference ID<input name="reference" maxLength={80} autoComplete="off" className={input} /></label>
          <label>Status<select className={input} name="status">
            {Object.entries(externalStatuses).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select></label>
          {(detail?.document_options?.resume.length ?? 0) > 0 && <label>Submitted resume for the open record
            <select name="resume" className={input}><option value="">Unspecified</option>
              {detail?.document_options?.resume.map((scope) => <option key={scope.render_id} value={JSON.stringify(scope)}>
                Version {scope.version} · {scope.draft_id.slice(0, 8)}
              </option>)}
            </select>
          </label>}
          <label><input type="checkbox" name="fetch_details" /> Retrieve job details from the permitted public listing</label>
          <label><input type="checkbox" name="monitor" /> This status page is public and permits scheduled checks</label>
          <label><input type="checkbox" name="confirmed" required /> I submitted this application manually</label>
          <button type="submit" className={button} disabled={busy || dispatching}>Record submission</button>
        </form>
      </details>
      </div>
      <div hidden={!tracker && !showingHistory} className="space-y-4">
      <label className="block max-w-xl">Application record
        <select className={input} value={detail?.id ?? ""} disabled={busy || dispatching} onChange={(event) => {
          const id = event.target.value;
          if (id) void act(() => open(id));
          else void act(async () => { await closeInspection(); setDetail(null); });
        }}>
          <option value="">Choose a record</option>
          {detail && !workspace.applications.some((item) => item.id === detail.id) && <option value={detail.id}>{title(detail)}</option>}
          {workspace.applications.map((item) => <option value={item.id} key={item.id}>{title(item)}</option>)}
        </select>
      </label>
      {(offset > 0 || workspace.more) && <div className="flex gap-2">
        <button className={button} type="button" disabled={busy || offset === 0} onClick={() => void act(() => refresh(offset - 20))}>Newer applications</button>
        <button className={button} type="button" disabled={busy || !workspace.more} onClick={() => void act(() => refresh(offset + 20))}>Older applications</button>
      </div>}
      {detail && <article id="application-record" className="space-y-4 rounded-lg border p-4">
        <h3 className="font-medium">{title(detail)}</h3>
        {detail.external && <div className="space-y-2">
          <p>Manually submitted {new Date(detail.external.submitted_at).toLocaleDateString()} · {externalStatuses[detail.external.status]}</p>
          {detail.external.resume && <p>Submitted resume version {detail.external.resume.version}</p>}
          {detail.external.checked && <p>Last public status check {new Date(detail.external.checked).toLocaleString()}</p>}
          {detail.external.intervention && <p>{browserStatus[detail.external.intervention] ?? "Review the status manually."}</p>}
          {detail.external.can_monitor && <button type="button" className={button} disabled={busy}
            onClick={() => void act(async () => {
              await request(path + "/external/monitor", "PUT", { enabled: !detail.external?.monitor });
              await open(detail.id);
            })}>{detail.external.monitor ? "Pause public status checks" : "Allow checks of the permitted public status page"}</button>}
          <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            void act(async () => {
              await request(path + "/external/status", "POST", { status: field(form, "status"), confirmed: form.has("confirmed") });
              await open(detail.id);
              await refresh();
            });
          }}>
            <label>Observed status<select name="status" className={input} defaultValue={detail.external.status}>
              {Object.entries(externalStatuses).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select></label>
            <label><input name="confirmed" type="checkbox" required /> I verified this status</label>
            <button type="submit" className={button} disabled={busy}>Record status</button>
          </form>
        </div>}
        <div className="flex flex-wrap gap-3">
          <a className="underline" href="#conversation" onClick={() => window.dispatchEvent(new CustomEvent("friday:discuss-job", {
            detail: { id: detail.job_id, title: detail.title, company: detail.company },
          }))}>Discuss application in Conversation</a>
          <a className="underline" href="#prepare-documents" onClick={() => window.dispatchEvent(new CustomEvent("friday:queue-preparation", {
            detail: [{ id: detail.job_id, title: detail.title, company: detail.company }],
          }))}>Open document preparation for this job</a>
          <button type="button" className="underline" disabled={busy} onClick={() => void act(async () =>
            setTimeline(await request<TimelineEntry[]>(path + "/timeline")))}>Load communication history</button>
        </div>
        {timeline && (timeline.length ? <ul aria-label="Communication history" className="list-disc pl-5">
          {timeline.map((item, index) => <li key={index}>{item.label} · {item.channel} · {new Date(item.at).toLocaleString()}</li>)}
        </ul> : <p>No matched communication history yet.</p>)}
        <p>{detail.ready ? "Ready for your review" : "Preparation needs attention"} · {detail.unanswered} required questions unresolved</p>
        {detail.recruitment && <p>Recruitment status · {detail.recruitment.kind} · {new Date(detail.recruitment.received).toLocaleString()}</p>}
        {detail.prepared && <p>Last supervisor preparation · {new Date(detail.prepared).toLocaleString()}</p>}
        {detail.concerns.length > 0 && <ul className="list-disc pl-5">{detail.concerns.map((issue) => <li key={issue}>{label(issue)}</li>)}</ul>}
        {detail.eligibility_checks.length > 0 && <details><summary>Eligibility checks</summary>
          {detail.eligibility_checks.map((check, index) => <p key={index}>{check.criterion} · {check.explanation}</p>)}
        </details>}
        {detail.missing_qualifications.length > 0 && <p>Missing qualifications · {detail.missing_qualifications.join(", ")}</p>}
        <div className="flex flex-wrap gap-2">
          <button className={button} type="button" disabled={busy || dispatching} onClick={() => void act(async () => {
            await open(detail.id);
            setExecution(await request<Execution | null>(path + "/execution"));
          })}>Refresh readiness</button>
          <button className={button} type="button" disabled={busy} onClick={() => void act(async () => {
            const scope = detail.id + ":" + detail.version;
            if (runKey.current?.scope !== scope) runKey.current = { scope, id: crypto.randomUUID() };
            const run = await request<{ id: string }>(path + "/prepare", "POST",
              { expected_version: detail.version, request_id: runKey.current.id });
            runKey.current = null;
            setWorkflowId(run.id);
            setMessage("Review the Application Agent preview in Workflows.");
          })}>Plan application preparation</button>
          {workflowId && <a className="underline self-center" href="#workflow-executions"
            onClick={() => window.dispatchEvent(new CustomEvent("friday:open-workflow", { detail: workflowId }))}>Review application workflow</a>}
        </div>
        <section key={detail.application_link} className="space-y-2 rounded-lg border p-3" aria-label="Browser inspection">
          <h4 className="font-medium">Application form inspection</h4>
          {detail.application_link
            ? <p className="break-all text-sm" dir="ltr">{detail.application_link}</p>
            : <p>This record has no available application link.</p>}
          <label className="profile-check">
            <input type="checkbox" disabled={!detail.application_link} checked={sitePermitted}
              onChange={(event) => setSitePermitted(event.target.checked)} />
            I confirmed that the employer and platform allow automated read-only inspection.
          </label>
          <label className="profile-check">
            <input type="checkbox" disabled={!sitePermitted} checked={dynamicInspection}
              onChange={(event) => setDynamicInspection(event.target.checked)} />
            Inspect script-rendered fields on a configured site
          </label>
          <div className="flex flex-wrap gap-2">
            <button className={button} type="button" disabled={busy || !detail.application_link || !sitePermitted || browserActive(inspection)}
              onClick={() => void act(async () => {
                setInspection(await request<BrowserInspection>(path + "/browser", "POST", {
                  expected_version: detail.version, permitted: sitePermitted, expected_link: detail.application_link,
                  dynamic: dynamicInspection,
                }));
                setSitePermitted(false);
              })}>Start browser inspection</button>
            {inspection && browserActive(inspection) && <button className={button} type="button" disabled={busy || dispatching}
              onClick={() => void act(async () => {
                setInspection(await request<BrowserInspection>(path + "/browser/" + inspection.id, "DELETE"));
              })}>Cancel inspection</button>}
            {(inspection?.status === "preview" || inspection?.status === "filled_preview") && <button className={button} type="button" disabled={busy || dispatching || !detail.application_link}
              onClick={() => void act(async () => {
                setHandoffAuthorized(false);
                setLiveReview(null);
                setLiveAuthorized(false);
                setInspection(await request<BrowserInspection>(path + "/browser/" + inspection.id + "/fill", "POST", {
                  expected_version: detail.version, expected_link: detail.application_link,
                }));
              })}>{inspection.status === "filled_preview" ? "Refresh filled local preview" : "Prepare filled local preview"}</button>}
            <button className={button} type="button" disabled={busy || dispatching || !detail.application_link ||
              (inspection?.status === "filled_preview" && !handoffAuthorized)}
              onClick={() => void act(() => handoff(detail))}>Take over in my browser</button>
          </div>
          {inspection?.status === "filled_preview" && <label className="profile-check">
            <input type="checkbox" checked={handoffAuthorized} onChange={(event) => setHandoffAuthorized(event.target.checked)} />
            I authorize assisted use of the reviewed answers and attachments at this destination.
          </label>}
          {inspection && <p role="status">{browserStatus[inspection.status] ?? "Inspection status unavailable"}</p>}
          {inspection?.report && <details open>
            <summary>{inspection.report.platform} form · {inspection.report.fields.length} recognized fields</summary>
            {inspection.report.step_count > 0
              ? <p>{inspection.report.step_count} steps available in the local preview.</p>
              : inspection.report.multi_step && <p>Multiple steps detected. Review additional steps manually.</p>}
            {inspection.report.completion && <div className="space-y-2">
              <p>{inspection.report.completion.filled} fields prepared locally · {inspection.report.completion.required_unresolved} required fields unresolved</p>
              <p>Review answers and attachments in the Chromium preview. Any transfer to the employer requires your action in the separate browser tab.</p>
              {inspection.report.completion.unresolved.length > 0 && <div>
                <h5 className="font-medium">Needs your review</h5>
                <ul className="list-disc pl-5 break-words">{inspection.report.completion.unresolved.map((index) => {
                  const item = inspection.report!.fields[index];
                  return <li key={index}><bdi>{item.label || "Unlabelled field"}</bdi>{" · "}
                    {fillLabels[item.fill_status ?? ""] ?? label(item.fill_status ?? item.availability)}</li>;
                })}</ul>
              </div>}
            </div>}
            <ul className="list-disc pl-5 break-words">{inspection.report.fields.map((item, index) => <li key={index}>
              <bdi>{item.label || "Unlabelled field"}</bdi>{item.context && item.context !== item.label && <> · <bdi>{item.context}</bdi></>}
              {" · "}{item.type}{item.required ? " · Required" : ""}{" · "}
              {item.standard ? workspace.fields[item.standard] : item.mapping}{" · "}
              {fillLabels[item.fill_status ?? ""] ?? label(item.fill_status ?? item.availability)}
            </li>)}</ul>
          </details>}
        </section>
        <section className="space-y-2 rounded-lg border p-3" aria-label="Live application submission">
          <h4 className="font-medium">Live application submission</h4>
          {execution && <p role="status">{({
            submitted: "Submitted and confirmed", failed: "Submission failed",
            uncertain: "Submission outcome unknown. Check with the portal before taking further action.",
            manual_intervention: "This portal needs manual handling",
            dispatching: "Submission in progress",
          } as Record<string, string>)[execution.status] ?? execution.status}</p>}
          {execution?.receipt && <p>Receipt {execution.receipt}</p>}
          {inspection?.status === "filled_preview" && (!execution || execution.status === "manual_intervention") && !dispatching && <>
            <label className="profile-check">
              <input type="checkbox" checked={livePermitted} onChange={(event) => setLivePermitted(event.target.checked)} />
              I confirmed that this portal permits automated submission.
            </label>
            <button className={button} type="button" disabled={busy || !livePermitted}
              onClick={() => void act(async () => {
                setLiveAuthorized(false);
                setTransferAuthorized(false);
                const review = await request<LiveReview>(path + "/execution/review", "POST", {
                  expected_version: detail.version, expected_link: detail.application_link, permitted: livePermitted,
                });
                setLiveReview(review.status === "review" ? review : null);
                if (review.status !== "review") setExecution(review);
              })}>Review live submission</button>
          </>}
          {liveReview && !dispatching && <div className="space-y-2">
            <p className="break-all">Destination {liveReview.destination}</p>
            <ul className="list-disc pl-5 break-words">{liveReview.items?.map((item, index) =>
              <li key={index}><bdi>{item.label}</bdi>{" · "}{item.file ?? answerText(item.value)}
                {item.sha256 && <div className="text-xs">SHA-256 {item.sha256}</div>}</li>)}</ul>
            {liveReview.unresolved?.map((item, index) => <p key={index}><bdi>{item.label}</bdi>
              {item.required ? " · Required and unresolved" : " · Optional and omitted"}</p>)}
            {liveReview.requires_transfer && <label className="profile-check">
              <input type="checkbox" checked={transferAuthorized} disabled={!liveReview.can_submit}
                onChange={(event) => setTransferAuthorized(event.target.checked)} />
              I authorize transfer of the reviewed answers and attachments to this destination.
            </label>}
            <label className="profile-check">
              <input type="checkbox" checked={liveAuthorized} disabled={!liveReview.can_submit}
                onChange={(event) => setLiveAuthorized(event.target.checked)} />
              {liveReview.requires_transfer ? "I authorize submitting this exact application."
                : "I authorize sending these exact answers and documents and submitting this application."}
            </label>
            <button className={button} type="button" disabled={busy || !liveAuthorized || !liveReview.can_submit ||
              (liveReview.requires_transfer && !transferAuthorized)}
              onClick={() => void submitLive(detail, liveReview)}>Submit authorized application</button>
          </div>}
          {(dispatching || liveReview) && <button className={button} type="button" onClick={() => void act(async () => {
            setExecution(await request<Execution | null>(path + "/execution", "DELETE"));
            setLiveReview(null);
            setLiveAuthorized(false);
          })}>Cancel live submission</button>}
        </section>
        <details>
          <summary>Application context and standard fields</summary>
          <form className="mt-2 space-y-2" key={detail.id + detail.version} onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            void act(() => mutate(path, "PUT", { expected_version: detail.version, career_id: field(form, "career") || null,
              country: field(form, "country") || null, fields: form.getAll("field") }));
          }}>
            <label className="block max-w-sm">Application career profile<select name="career" className={input} defaultValue={detail.career_id ?? ""}>
              <option value="">Choose during preparation</option>
              {workspace.careers.map((career) => <option value={career.id} key={career.id}>{career.name}</option>)}
            </select></label>
            <label className="block max-w-sm">Application country
              <input className={input} name="country" maxLength={100} defaultValue={detail.country_override ?? ""}
                placeholder={detail.context.country ?? "Choose if the listing is ambiguous"} />
            </label>
            <fieldset className="grid gap-2 sm:grid-cols-2">
              <legend className="font-medium">Required standard fields</legend>
              {Object.entries(workspace.fields).map(([name, caption]) => <label key={name} className="profile-check">
                <input type="checkbox" name="field" value={name} defaultChecked={detail.standard_fields.includes(name)} />{caption}
              </label>)}
            </fieldset>
            <button className={button} type="submit" disabled={busy}>Save application context</button>
          </form>
        </details>
        <form className="space-y-2" key={detail.id + ":" + detail.version + ":documents"} onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void act(() => mutate(path + "/documents", "PUT", {
            expected_version: detail.version,
            resume: detail.document_options?.resume.find((item) => item.render_id === form.get("resume")) ?? null,
            letter: detail.document_options?.letter.find((item) => item.render_id === form.get("letter")) ?? null,
          }));
        }}>
          <h4 className="font-medium">Approved documents</h4>
          <div className="grid gap-2 sm:grid-cols-2">{(["resume", "letter"] as const).map((kind) => {
            const selected = detail.documents[kind];
            const options = detail.document_options?.[kind] ?? [];
            return <label key={kind}>{kind === "resume" ? "Resume" : "Cover letter"} · {label(selected.status)}
              <select className={input} name={kind} defaultValue={options.some((item) => item.render_id === selected.scope?.render_id)
                ? selected.scope?.render_id : ""} disabled={busy}>
                <option value="">Choose an approved PDF</option>
                {options.map((entry) => <option key={entry.render_id} value={entry.render_id}>
                  Draft {entry.draft_id.slice(0, 8)} · v{entry.version} · PDF {entry.render_id.slice(0, 8)}
                </option>)}
              </select>
            </label>;
          })}</div>
          <button className={button} type="submit" disabled={busy}>Save document selection</button>
          {(["resume", "letter"] as const).map((kind) => {
            const { scope, status } = detail.documents[kind];
            return scope && status === "approved" && <button key={kind}
              className={button + " ml-2"} type="button" disabled={busy}
              onClick={() => void act(() => downloadApproved(detail, kind, scope))}>
              {kind === "resume" ? "Download approved resume" : "Download approved cover letter"}
            </button>;
          })}
        </form>
        <div className="space-y-2">
          <h4 className="font-medium">Application questions</h4>
          <ul className="space-y-2">{detail.questions.map((item) => <li className="rounded-lg border p-3" key={item.id}>
            <p>{item.text} · {label(item.status)}{!item.required && " · Optional"}</p>
            {item.value !== undefined && item.value !== null && <p className="whitespace-pre-wrap">{answerText(item.value)}</p>}
            {item.evidence?.length ? <p className="supporting-text">Evidence · {item.evidence.join(", ")}</p> : null}
            {item.suggestions?.length ? <ul className="list-disc pl-5">{item.suggestions.map((fact, index) =>
              <li key={index}>{fact.text} · Knowledge entry {fact.entry_id}</li>)}</ul> : null}
            {!item.standard && <div className="flex gap-3">
              <button type="button" className="underline" disabled={busy} onClick={() => setQuestion(item)}>Edit question</button>
              {item.status !== "manual" && <button type="button" className="underline" disabled={busy} onClick={() => {
                setEditor({ ...blank, question: item.text, scope: detail.context,
                  answer: item.suggestions?.map((fact) => fact.text).join("\n") ?? "",
                  evidence: [...new Set(item.suggestions?.map((fact) => fact.entry_id))].join(", ") });
                setHistory(null);
                document.getElementById("application-answer-bank")?.scrollIntoView();
              }}>Draft an answer to review</button>}
            </div>}
          </li>)}</ul>
          <form className="space-y-2" key={detail.id + detail.version + (question?.id ?? "")} onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            void act(() => mutate(path + "/questions" + (question ? "/" + question.id : ""), question ? "PUT" : "POST", {
              expected_version: detail.version, text: field(form, "text"), kind: field(form, "kind"),
              evidence_term: field(form, "term") || null, required: form.get("required") === "on",
            }));
          }}>
            <label className="block">Screening question<input name="text" className={input} maxLength={500} required defaultValue={question?.text ?? ""} /></label>
            <div className="grid gap-2 sm:grid-cols-2">
              <label>Question type<select name="kind" className={input} defaultValue={question?.kind ?? "screening"}>
                <option value="screening">Screening</option><option value="manual">Manual review or declaration</option>
              </select></label>
              <label>Professional evidence term<input name="term" className={input} maxLength={80} defaultValue={question?.evidence_term ?? ""} /></label>
            </div>
            <label className="profile-check"><input type="checkbox" name="required" defaultChecked={question?.required ?? true} />Required question</label>
            <button className={button} type="submit" disabled={busy}>{question ? "Save question" : "Add screening question"}</button>
            {question && <button className={button} type="button" onClick={() => setQuestion(null)}>Cancel question edit</button>}
          </form>
        </div>
      </article>}
      </div>
      <div hidden={!reviewing} className="space-y-4">
      <ApplicationBatchPanel request={request} selected={detail} reviewId={liveReview?.review_id}
        requested={reviewTarget?.kind === "batch" ? reviewTarget : null}
        openApplication={async (identifier) => {
          await open(identifier);
          window.location.hash = "application-record";
        }} download={downloadApproved} answerText={answerText} />
      </div>
      <div id="application-intervention" hidden={view !== "needs-attention"} className="space-y-2">
        <h3 className="font-medium">Application review and intervention queue</h3>
        <button className={button} type="button" disabled={busy} onClick={() => void act(() => loadQueue(0))}>Refresh review queue</button>
        {queue && <>
          {queue.items.length === 0 && <p>No unresolved items on this page.</p>}
          <ul className="space-y-2">{queue.items.map((item) => <li className="rounded-lg border p-3" key={item.id}>
            <button type="button" className="underline" disabled={busy} onClick={() => reviewRecord(item.id)}>{title(item)}</button>
            {item.intervention && <p className="capitalize">{item.intervention.replaceAll("_", " ")}</p>}
            <div className="flex flex-wrap gap-3">
              {item.application_link && <a className="underline" href={item.application_link} target="_blank" rel="noreferrer">Open employer listing</a>}
              {(["resume", "letter"] as const).map((kind) => {
                const { scope, status } = item.documents[kind];
                return scope && status === "approved" && <button key={kind} className="underline" type="button" disabled={busy}
                  onClick={() => void act(() => downloadApproved(item, kind, scope))}>Download approved {kind === "resume" ? "resume" : "cover letter"}</button>;
              })}
            </div>
            <p>{item.unanswered} required questions unresolved · Resume {label(item.documents.resume.status)} · Cover letter {label(item.documents.letter.status)}</p>
            {item.questions.map((entry) => <p key={entry.id}>{entry.text} · {label(entry.status)}</p>)}
          </li>)}</ul>
          {queueOffset > 0 && <button className={button} type="button" disabled={busy} onClick={() => void act(() => loadQueue(queueOffset - 20))}>Previous review page</button>}
          {queue.more && <button className={button} type="button" disabled={busy} onClick={() => void act(() => loadQueue(queueOffset + 20))}>Next review page</button>}
        </>}
      </div>
      <div hidden={view !== "inbox"}>
        <RecruitmentPanel applications={workspace.applications}
          onReview={async () => { if (detail) await open(detail.id); }} />
      </div>
      <div hidden={view !== "outreach" && view !== "follow-ups"}>
        <OutreachPanel applications={workspace.applications} selected={detail}
          followUps={view === "follow-ups"} requested={reviewTarget?.kind === "outreach" ? reviewTarget : null} />
      </div>
      <div hidden={view !== "interviews"}>
        <InterviewPanel applications={workspace.applications} requested={reviewTarget?.kind === "interview" ? reviewTarget : null} />
      </div>
      <div id="application-answer-bank" hidden={!reviewing} className="space-y-3 border-t pt-3">
        <h3 className="font-medium">Answer bank</h3>
        <form className="space-y-2" onSubmit={submitAnswer}>
          <label className="block">Reusable question<input className={input} required maxLength={500} value={editor.question}
            onChange={(event) => setEditor({ ...editor, question: event.target.value })} /></label>
          <label className="block">Reusable answer<textarea className={input} required maxLength={4000} rows={4} value={editor.answer}
            onChange={(event) => setEditor({ ...editor, answer: event.target.value })} /></label>
          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend>Apply only in matching contexts</legend>
            {(["country", "employer", "role"] as const).map((key) => <label className="capitalize" key={key}>{key}
              <input className={input} maxLength={key === "country" ? 100 : 200} value={editor.scope[key] ?? ""}
                onChange={(event) => setEditor({ ...editor, scope: { ...editor.scope, [key]: event.target.value || null } })} />
            </label>)}
            <label>Answer career profile<select className={input} value={editor.scope.career_id ?? ""}
              onChange={(event) => setEditor({ ...editor, scope: { ...editor.scope, career_id: event.target.value || null } })}>
              <option value="">Any career profile</option>{workspace.careers.map((career) => <option key={career.id} value={career.id}>{career.name}</option>)}
            </select></label>
          </fieldset>
          <label className="block">Evidence IDs, separated by commas<input className={input} value={editor.evidence}
            onChange={(event) => setEditor({ ...editor, evidence: event.target.value })} /></label>
          <label className="block max-w-sm">Valid through<input type="date" className={input} value={editor.valid}
            onChange={(event) => setEditor({ ...editor, valid: event.target.value })} /></label>
          <div className="flex flex-wrap gap-2">
            <button className={button} type="submit" disabled={busy}>Save answer draft</button>
            {editor.id && <button className={button} type="button" disabled={busy} onClick={() => { setEditor(blank); setHistory(null); }}>New answer</button>}
            <button className={button} type="button" disabled={busy} onClick={() => void act(refreshBank)}>Load answer bank</button>
          </div>
        </form>
        {answers && <ul className="space-y-2">{answers.map((answer) => <li key={answer.id} className="space-y-1 rounded-lg border p-3">
          <p>{answer.question} · v{answer.version} · {answer.status}</p>
          <p className="whitespace-pre-wrap">{answer.answer}</p>
          <p className="supporting-text">{answerScope(answer.scope)}</p>
          <div className="flex flex-wrap gap-2">
            <button className={button} type="button" disabled={busy} onClick={() => editAnswer(answer)}>Edit answer</button>
            {answer.status !== "confirmed" && <button className={button} type="button" disabled={busy}
              onClick={() => reviewAnswer(answer, true)}>Confirm answer revision</button>}
            {answer.status !== "withdrawn" && <button className={button} type="button" disabled={busy}
              onClick={() => reviewAnswer(answer, false)}>Withdraw from reuse</button>}
            <button className={button} type="button" disabled={busy} onClick={() => void act(async () =>
              setHistory(await request<Answer[]>("/answers/" + answer.id)))}>View answer history</button>
          </div>
        </li>)}</ul>}
        {history && <div className="space-y-2">
          <h4 className="font-medium">Answer history</h4>
          {history.map((revision) => <div key={revision.version} className="border-t pt-2">
            <p>Version {revision.version} · {revision.confirmed ? "Confirmed at this revision" : revision.status} · {new Date(revision.created).toLocaleString()}</p>
            <p>{revision.question} · {answerScope(revision.scope)}{revision.valid_until && " · Through " + revision.valid_until}</p>
            <p className="whitespace-pre-wrap">{revision.answer}</p>
            {revision.evidence_ids.length > 0 && <p>Evidence · {revision.evidence_ids.join(", ")}</p>}
          </div>)}
        </div>}
      </div>
      <button hidden={!tracker} className={button} type="button" disabled={busy || dispatching} onClick={() => void act(async () => {
        await closeInspection();
        setWorkspace(null); setDetail(null); setQueue(null); setAnswers(null);
        setEditor(blank); setHistory(null); setQuestion(null); setMessage(""); setWorkflowId("");
        runKey.current = null;
      })}>Close applications</button>
    </div>}
    <p className="profile-message mt-3" role="status">{busy ? "Working…" : message}</p>
  </section>;
}
