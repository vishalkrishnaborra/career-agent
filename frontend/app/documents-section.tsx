"use client";

import { useState } from "react";
import type { FormEvent } from "react";

type DocumentStatus =
  | "extracted"
  | "insufficient_text"
  | "encrypted"
  | "truncated";

type DocumentSummary = {
  document_id: string;
  original_filename: string;
  category: string;
  uploaded_at: string;
  file_size: number;
  extraction_status: DocumentStatus;
  section_headings: string[];
  pending_candidates: number;
};

type DocumentCandidate = {
  candidate_id: string;
  document_id: string;
  field: string;
  value: unknown;
  evidence: string;
  status: "pending" | "approved" | "rejected";
};

type DocumentPreview = {
  document_id: string;
  extraction_status: DocumentStatus;
  text: string;
  section_headings: string[];
};

type DocumentCategory =
  | "resume"
  | "certificate"
  | "transcript"
  | "project_report"
  | "experience_letter"
  | "other";

type DocumentsSectionProps = {
  backendUrl: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isDocumentSummary(value: unknown): value is DocumentSummary {
  return (
    isRecord(value) &&
    typeof value.document_id === "string" &&
    typeof value.original_filename === "string" &&
    typeof value.category === "string" &&
    typeof value.uploaded_at === "string" &&
    typeof value.file_size === "number" &&
    ["extracted", "insufficient_text", "encrypted", "truncated"].includes(
      String(value.extraction_status),
    ) &&
    Array.isArray(value.section_headings) &&
    value.section_headings.every((heading) => typeof heading === "string") &&
    typeof value.pending_candidates === "number"
  );
}

function isCandidate(value: unknown): value is DocumentCandidate {
  return (
    isRecord(value) &&
    typeof value.candidate_id === "string" &&
    typeof value.document_id === "string" &&
    typeof value.field === "string" &&
    typeof value.evidence === "string" &&
    ["pending", "approved", "rejected"].includes(String(value.status))
  );
}

function isPreview(value: unknown): value is DocumentPreview {
  return (
    isRecord(value) &&
    typeof value.document_id === "string" &&
    ["extracted", "insufficient_text", "encrypted", "truncated"].includes(
      String(value.extraction_status),
    ) &&
    typeof value.text === "string" &&
    Array.isArray(value.section_headings) &&
    value.section_headings.every((heading) => typeof heading === "string")
  );
}

async function responseError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (
      isRecord(body) &&
      typeof body.detail === "string"
    ) {
      return body.detail;
    }
  } catch {
    return `The request failed (${response.status}).`;
  }
  return `The request failed (${response.status}).`;
}

function statusLabel(status: DocumentStatus): string {
  switch (status) {
    case "insufficient_text":
      return "Little or no selectable text";
    case "encrypted":
      return "Password-protected PDF";
    case "truncated":
      return "Text extracted with a length limit";
    default:
      return "Text extracted";
  }
}

export default function DocumentsSection({
  backendUrl,
}: DocumentsSectionProps) {
  const [authorizationToken, setAuthorizationToken] = useState("");
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [category, setCategory] = useState<DocumentCategory>("resume");
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  const [candidates, setCandidates] = useState<DocumentCandidate[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [loaded, setLoaded] = useState(false);

  const token = authorizationToken.trim();

  async function loadDocuments(): Promise<void> {
    if (token.length < 32) {
      setMessage("Enter the local profile token to view documents.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(`${backendUrl}/api/documents`, {
        cache: "no-store",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      const data: unknown = await response.json();
      if (
        !Array.isArray(data) ||
        !data.every(isDocumentSummary)
      ) {
        throw new Error("The backend returned an invalid document list.");
      }
      setDocuments(data);
      setLoaded(true);
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "Documents could not be loaded.",
      );
      setLoaded(false);
    } finally {
      setBusy(false);
    }
  }

  async function uploadDocument(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (!selectedFile) {
      setMessage("Choose a document to upload.");
      return;
    }
    if (token.length < 32) {
      setMessage("Enter the local profile token before uploading.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(`${backendUrl}/api/documents`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/octet-stream",
          "X-Document-Filename": encodeURIComponent(selectedFile.name),
          "X-Document-Category": category,
        },
        body: selectedFile,
      });
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      setSelectedFile(null);
      setFileInputKey((current) => current + 1);
      setMessage("Document uploaded and processed locally.");
      await loadDocuments();
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "The document could not be uploaded.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function showPreview(documentId: string): Promise<void> {
    setBusy(true);
    setMessage("");
    setCandidates([]);
    try {
      const response = await fetch(
        `${backendUrl}/api/documents/${documentId}/preview`,
        {
          cache: "no-store",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      const data: unknown = await response.json();
      if (!isPreview(data)) {
        throw new Error("The backend returned an invalid document preview.");
      }
      setPreview(data);
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "The preview could not be loaded.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function showCandidates(documentId: string): Promise<void> {
    setBusy(true);
    setMessage("");
    setPreview(null);
    try {
      const response = await fetch(
        `${backendUrl}/api/documents/${documentId}/candidates`,
        {
          cache: "no-store",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      const data: unknown = await response.json();
      if (!Array.isArray(data) || !data.every(isCandidate)) {
        throw new Error("The backend returned invalid candidate information.");
      }
      setCandidates(data);
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "Candidates could not be loaded.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function reviewCandidate(
    candidate: DocumentCandidate,
    decision: "approve" | "reject",
  ): Promise<void> {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(
        `${backendUrl}/api/documents/${candidate.document_id}/candidates/${candidate.candidate_id}`,
        {
          method: "PATCH",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ decision }),
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      const data: unknown = await response.json();
      if (!isCandidate(data)) {
        throw new Error("The backend returned an invalid candidate.");
      }
      setCandidates((current) =>
        current.map((item) =>
          item.candidate_id === data.candidate_id ? data : item,
        ),
      );
      setMessage(
        decision === "approve"
          ? "Candidate approved and added to the profile."
          : "Candidate rejected.",
      );
      await loadDocuments();
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "The candidate could not be reviewed.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function deleteDocument(document: DocumentSummary): Promise<void> {
    if (!window.confirm(`Delete ${document.original_filename}?`)) {
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(
        `${backendUrl}/api/documents/${document.document_id}`,
        {
          method: "DELETE",
          headers: { Authorization: `Bearer ${token}` },
        },
      );
      if (!response.ok) {
        throw new Error(await responseError(response));
      }
      setDocuments((current) =>
        current.filter((item) => item.document_id !== document.document_id),
      );
      if (preview?.document_id === document.document_id) {
        setPreview(null);
      }
      setCandidates((current) =>
        current.filter((item) => item.document_id !== document.document_id),
      );
      setMessage("Document deleted.");
    } catch (error) {
      setMessage(
        error instanceof Error ? error.message : "The document could not be deleted.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      id="documents"
      aria-labelledby="documents-title"
      className="document-panel mt-5 rounded-2xl border p-6 md:p-8"
    >
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="eyebrow">Private document library</p>
          <h2 id="documents-title" className="mt-3 text-2xl font-medium">
            Documents
          </h2>
        </div>
        <p className="supporting-text">
          Files and extracted information are stored encrypted on this device.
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
            Used for document access only; it is not saved in the browser.
          </span>
        </label>
        <button
          className="profile-save self-end rounded-lg border px-5 py-3"
          disabled={busy}
          onClick={() => void loadDocuments()}
          type="button"
        >
          Load documents
        </button>
      </div>

      <form className="mt-6 grid gap-4 border-t pt-6 md:grid-cols-3" onSubmit={uploadDocument}>
        <label className="profile-field">
          Document
          <input
            key={fileInputKey}
            className="profile-input mt-2 w-full rounded-lg border p-3"
            accept=".pdf,.docx,.txt,.md,.markdown,.tex,.latex"
            type="file"
            onChange={(event) => setSelectedFile(event.target.files?.[0] ?? null)}
          />
        </label>
        <label className="profile-field">
          Category
          <select
            className="profile-input mt-2 w-full rounded-lg border p-3"
            value={category}
            onChange={(event) => setCategory(event.target.value as DocumentCategory)}
          >
            <option value="resume">Resume</option>
            <option value="certificate">Certificate</option>
            <option value="transcript">Transcript</option>
            <option value="project_report">Project report</option>
            <option value="experience_letter">Experience letter</option>
            <option value="other">Other</option>
          </select>
        </label>
        <div className="flex items-end">
          <button
            className="profile-save w-full rounded-lg border px-5 py-3"
            disabled={busy || !selectedFile}
            type="submit"
          >
            Upload document
          </button>
        </div>
      </form>

      <p className="supporting-text mt-3">
        PDF, DOCX, TXT, Markdown and LaTeX files up to 10 MiB. Scanned PDFs need
        OCR, which is not included.
      </p>
      <p className="profile-message mt-3" role="status" aria-live="polite">
        {busy ? "Working…" : message}
      </p>

      {loaded && (
        <div className="mt-6 space-y-4">
          {documents.length === 0 ? (
            <p className="supporting-text">No documents have been uploaded.</p>
          ) : (
            documents.map((document) => (
              <article
                key={document.document_id}
                className="document-item rounded-xl border p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <h3 className="font-medium">{document.original_filename}</h3>
                    <p className="supporting-text mt-1">
                      {document.category.replaceAll("_", " ")} ·{" "}
                      {Math.ceil(document.file_size / 1024)} KiB ·{" "}
                      {statusLabel(document.extraction_status)}
                    </p>
                    {document.section_headings.length > 0 && (
                      <p className="supporting-text mt-1">
                        Sections: {document.section_headings.join(", ")}
                      </p>
                    )}
                    {document.extraction_status === "insufficient_text" && (
                      <p className="supporting-text mt-1">
                        Little or no selectable text was found. Scanned files
                        cannot be read until OCR is added.
                      </p>
                    )}
                    {document.pending_candidates > 0 && (
                      <p className="supporting-text mt-1">
                        {document.pending_candidates} candidate item(s) need review.
                      </p>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void showPreview(document.document_id)}
                      type="button"
                    >
                      Preview text
                    </button>
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void showCandidates(document.document_id)}
                      type="button"
                    >
                      Review candidates
                    </button>
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void deleteDocument(document)}
                      type="button"
                    >
                      Delete
                    </button>
                  </div>
                </div>
              </article>
            ))
          )}
        </div>
      )}

      {preview && (
        <div className="mt-6 border-t pt-5">
          <h3 className="font-medium">Extracted text</h3>
          <pre className="document-preview mt-3 max-h-96 overflow-auto rounded-lg border p-4">
            {preview.text || "No text is available for preview."}
          </pre>
        </div>
      )}

      {candidates.length > 0 && (
        <div className="mt-6 border-t pt-5">
          <h3 className="font-medium">Candidate information</h3>
          <p className="supporting-text mt-1">
            Review each item. Approved details are added to the profile; confirmed
            information is not replaced.
          </p>
          <div className="mt-4 space-y-3">
            {candidates.map((candidate) => (
              <article
                key={candidate.candidate_id}
                className="document-item rounded-xl border p-4"
              >
                <p className="profile-field">{candidate.field.replaceAll(".", " ")}</p>
                <p className="mt-2 break-words">
                  {typeof candidate.value === "string"
                    ? candidate.value
                    : JSON.stringify(candidate.value)}
                </p>
                <p className="supporting-text mt-2 whitespace-pre-wrap">
                  Source: {candidate.evidence}
                </p>
                <p className="supporting-text mt-2">Status: {candidate.status}</p>
                {candidate.status === "pending" && (
                  <div className="mt-3 flex gap-2">
                    <button
                      className="profile-save rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void reviewCandidate(candidate, "approve")}
                      type="button"
                    >
                      Approve
                    </button>
                    <button
                      className="retry-button rounded-lg border px-3 py-2"
                      disabled={busy}
                      onClick={() => void reviewCandidate(candidate, "reject")}
                      type="button"
                    >
                      Reject
                    </button>
                  </div>
                )}
              </article>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
