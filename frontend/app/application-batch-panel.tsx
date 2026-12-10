"use client";

import { useEffect, useState } from "react";

type Item = {
  application_id: string; revision: number; status: string; reason: string | null;
  title: string | null; company: string | null; receipt: string | null;
};
type Batch = { id: string; status: string; created: string; items: Item[] };
type Index = { batches: Omit<Batch, "items">[]; daily_limit: number; concurrency: number };
type Render = { draft_id: string; version: number; render_id: string };
type Details = {
  application_link: string | null; job_id: string; version: number; platform: string; coverage: string;
  documents: Record<"resume" | "letter", { scope: Render | null; status: string }>;
  concerns: string[]; questions: { id: string; text: string; status: string; value?: unknown; required: boolean }[];
  review: {
    destination: string;
    requires_transfer: boolean;
    items: { label: string; value?: unknown; file?: string; sha256?: string }[];
    unresolved: { label: string; required: boolean }[];
  } | null;
};
type Props = {
  request: <T>(path: string, method?: string, body?: object) => Promise<T>;
  selected: { id: string } | null;
  reviewId?: string;
  requested?: { id: string } | null;
  openApplication: (id: string) => Promise<void>;
  download: (application: { job_id: string }, kind: "resume" | "letter", scope: Render) => Promise<void>;
  answerText: (value: unknown) => string;
};
const button = "retry-button rounded-lg border px-4 py-2";
const statusText: Record<string, string> = {
  pending_review: "Pending authorization", queued: "Authorized and pending", running: "Preparing dispatch",
  dispatching: "Dispatching", submitted: "Submitted", failed: "Failed", uncertain: "Uncertain. Check with the portal.",
  manual_intervention: "Manual intervention", cancelled: "Cancelled",
  daily_limit: "UTC daily limit reached", interrupted: "Interrupted", refresh_review: "Refresh and review this application",
  dispatch_paused: "Dispatch paused", execution_error: "Execution error", manual: "Manual review needed",
  user_confirmed: "Manual submission confirmed by you",
  captcha: "CAPTCHA detected. Continue manually at the application site.",
  worker_dispatch: "Local worker is checking the approved submission",
};

export default function ApplicationBatchPanel({ request, selected, reviewId, requested, openApplication, download, answerText }: Props) {
  const [index, setIndex] = useState<Index | null>(null);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [details, setDetails] = useState<{ item: Item; data: Details; batch: string } | null>(null);
  const [items, setItems] = useState<Record<string, number>>({});
  const [transfers, setTransfers] = useState<Record<string, boolean>>({});
  const [transferConfirmed, setTransferConfirmed] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [manualConfirmed, setManualConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function action(run: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await run(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Batch request failed."); }
    finally { setBusy(false); }
  }

  async function refresh() { setIndex(await request<Index>("/batches")); }

  useEffect(() => {
    if (requested) void action(async () => {
      await refresh();
      selectBatch(await request<Batch>("/batches/" + requested.id));
    });
  }, [requested]);

  const batchId = batch?.id;
  useEffect(() => {
    if (!batchId || batch?.status !== "running") return;
    let stopped = false;
    const timer = window.setInterval(() => {
      void request<Batch>("/batches/" + batchId).then((value) => {
        if (!stopped) setBatch(value);
      }).catch(() => {
        if (!stopped) setMessage("Batch status is temporarily unavailable.");
      });
    }, 1200);
    return () => { stopped = true; window.clearInterval(timer); };
    // The authenticated request is scoped to the mounted Applications workspace.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batchId, batch?.status]);

  function selectBatch(value: Batch | null) {
    setBatch(value); setDetails(null); setItems({}); setTransfers({}); setTransferConfirmed(false);
    setConfirmed(false); setManualConfirmed(false);
  }

  async function add(review?: string) {
    if (!batch || !selected) return;
    const updated = await request<Batch>("/batches/" + batch.id + "/items", "POST",
      { application_id: selected.id, review_id: review ?? null });
    selectBatch(updated);
  }

  async function read(item: Item) {
    if (!batch) return;
    setManualConfirmed(false);
    setDetails({ item, data: await request<Details>("/batches/" + batch.id + "/items/" + item.application_id), batch: batch.id });
  }

  async function command(name: string, body?: object) {
    if (!batch) return;
    selectBatch(await request<Batch>("/batches/" + batch.id + "/" + name, "POST", body));
  }

  const queued = batch?.items.some((item) => item.status === "queued");
  const settled = batch?.items.filter((item) =>
    ["submitted", "failed", "uncertain", "manual_intervention", "cancelled"].includes(item.status)).length ?? 0;
  const requiresTransfer = Object.keys(items).some((id) => transfers[id]);
  const reviewed = details && batch?.items.some((item) => item.application_id === details.item.application_id &&
    item.revision === details.item.revision && item.status === "pending_review");
  return <section id="application-batches" className="space-y-3 rounded-lg border p-4" aria-label="Application batches">
    <h3 className="font-medium">Application batches</h3>
    <div className="flex flex-wrap gap-2">
      <button className={button} disabled={busy} onClick={() => void action(refresh)}>Load application batches</button>
      <button className={button} disabled={busy} onClick={() => void action(async () => {
        selectBatch(await request<Batch>("/batches", "POST")); await refresh();
      })}>Create application batch</button>
      {index && <select aria-label="Saved application batches" disabled={busy} value={batch?.id ?? ""} onChange={(event) => {
        const id = event.target.value;
        void action(async () => selectBatch(id ? await request<Batch>("/batches/" + id) : null));
      }}>
        <option value="">Choose a batch</option>
        {index.batches.map((entry) => <option key={entry.id} value={entry.id}>
          {new Date(entry.created).toLocaleString()} · {entry.id.slice(0, 8)}
        </option>)}
      </select>}
    </div>
    {index && <p>Daily UTC limit {index.daily_limit} · Concurrent dispatch limit {index.concurrency}</p>}
    {batch && <>
      <p role="status">Batch status {batch.status}</p>
      {batch.items.length > 0 && <div>
        <progress className="w-full" value={settled} max={batch.items.length} aria-label="Batch entries with an outcome" />
        <p>{settled} of {batch.items.length} entries have an outcome. <a className="underline" href="#application-intervention">Review interventions</a></p>
      </div>}
      <div className="flex flex-wrap gap-2">
        <button className={button} disabled={busy || !selected || !reviewId || ["running", "cancelled"].includes(batch.status)}
          onClick={() => void action(() => add(reviewId))}>Save current submission review</button>
        <button className={button} disabled={busy || !selected || ["running", "cancelled"].includes(batch.status)}
          onClick={() => void action(() => add())}>Add current application for manual review</button>
        <button className={button} disabled={busy || !queued || ["running", "cancelled"].includes(batch.status)}
          onClick={() => void action(() => command("start"))}>Start or resume authorized applications</button>
        <button className={button} disabled={busy || batch.status !== "running"}
          onClick={() => void action(() => command("pause"))}>Pause batch</button>
        <button className={button} disabled={busy || ["completed", "cancelled"].includes(batch.status)}
          onClick={() => void action(() => command("cancel"))}>Cancel pending batch work</button>
      </div>
      <ul className="space-y-2">{batch.items.map((item) => <li key={item.application_id} className="rounded border p-2">
        <p>{[item.title ?? "Application", item.company].filter(Boolean).join(" · ")} · {statusText[item.status] ?? item.status}</p>
        {item.reason && <p>{statusText[item.reason] ?? item.reason}</p>}
        {item.receipt && <p>Receipt {item.receipt}</p>}
        <button className="underline" disabled={busy} onClick={() => void action(() => read(item))}>Review batch item</button>
        {["queued", "pending_review", "manual_intervention", "running", "dispatching"].includes(item.status) &&
          <button className="ml-3 underline" disabled={busy} onClick={() => void action(async () => {
            selectBatch(await request<Batch>("/batches/" + batch.id + "/items/" + item.application_id, "DELETE"));
          })}>Cancel batch item</button>}
        {items[item.application_id] === item.revision && <span> · Selected for authorization</span>}
      </li>)}</ul>
      {details && <div className="space-y-2 rounded border p-3">
        <h4 className="font-medium">{details.item.title ?? "Batch application"}</h4>
        <p>{details.data.platform} · {details.data.coverage}</p>
        {details.data.application_link && <a className="underline break-all" target="_blank" rel="noreferrer"
          href={details.data.application_link}>{details.data.application_link}</a>}
        <div className="flex flex-wrap gap-2">
          <button className={button} disabled={busy}
            onClick={() => void action(() => openApplication(details.item.application_id))}>Open application record</button>
          {(["resume", "letter"] as const).map((kind) => {
            const { scope, status } = details.data.documents[kind];
            return scope && status === "approved" && <button className={button} key={kind} disabled={busy}
              onClick={() => void action(() => download(details.data, kind, scope))}>Download approved {kind === "letter" ? "cover letter" : kind}</button>;
          })}
        </div>
        {details.data.review && <>
          <p>Reviewed destination {details.data.review.destination}</p>
          <ul>{details.data.review.items.map((item, i) => <li key={i}>
            <bdi>{item.label}</bdi> · {item.file ?? answerText(item.value)}
            {item.sha256 && <p className="break-all text-xs">SHA-256 {item.sha256}</p>}
          </li>)}</ul>
          {details.data.review.unresolved.map((field, i) => <p key={i}><bdi>{field.label}</bdi> · {field.required ? "Required" : "Omitted"}</p>)}
        </>}
        {details.data.concerns.length > 0 && <ul>{details.data.concerns.map((concern) => <li key={concern}>{concern.replaceAll("_", " ")}</li>)}</ul>}
        <details><summary>Current prepared answers and unresolved requirements</summary>
          {details.data.questions.map((question) => <p key={question.id}>
            {question.text} · {question.status} {question.required ? "· Required" : ""}
            {question.value !== undefined && question.value !== null && <> · {answerText(question.value)}</>}
          </p>)}
        </details>
        {details.item.status === "manual_intervention" && details.data.application_link && <>
          <label className="profile-check"><input type="checkbox" checked={manualConfirmed}
            onChange={(event) => setManualConfirmed(event.target.checked)} />I submitted this application myself</label>
          <button className={button} disabled={busy || !manualConfirmed} onClick={() => void action(async () => {
            selectBatch(await request<Batch>("/batches/" + batch.id + "/items/" + details.item.application_id + "/manual-submission",
              "POST", { confirmed: manualConfirmed, expected_version: details.data.version,
                expected_link: details.data.application_link }));
          })}>Record manual submission</button>
        </>}
        {reviewed && <label className="profile-check"><input type="checkbox"
          checked={items[details.item.application_id] === details.item.revision} onChange={(event) => {
            const selectedItems = { ...items };
            if (event.target.checked) selectedItems[details.item.application_id] = details.item.revision;
            else delete selectedItems[details.item.application_id];
            setItems(selectedItems);
            setTransfers({ ...transfers, [details.item.application_id]: !!details.data.review?.requires_transfer });
            setConfirmed(false); setTransferConfirmed(false);
          }} />Select this exact review for authorization</label>}
      </div>}
      {Object.keys(items).length > 0 && <div className="space-y-2">
        {requiresTransfer && <label className="profile-check"><input type="checkbox" checked={transferConfirmed}
          onChange={(event) => setTransferConfirmed(event.target.checked)} />I authorize transfer to the reviewed destinations</label>}
        <label className="profile-check"><input type="checkbox" checked={confirmed}
          onChange={(event) => setConfirmed(event.target.checked)} />I authorize submission of the exact selected reviews</label>
        <button className={button} disabled={busy || !confirmed || (requiresTransfer && !transferConfirmed) || batch.status === "running"} onClick={() => void action(() =>
          command("authorize", { authorize: confirmed, transfer: transferConfirmed, items: Object.entries(items).map(([application_id, revision]) =>
            ({ application_id, revision })) }))}>Authorize selected applications</button>
      </div>}
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}
