import { apiFetch } from "./session";

export const documentAccept = ".pdf,.docx,.txt,.md,.markdown,.tex,.latex";
export const documentCategories = {
  resume: "Resume", certificate: "Certificate", transcript: "Transcript",
  project_report: "Project report", experience_letter: "Experience letter", other: "Other",
} as const;

export async function documentResponseError(response: Response): Promise<string> {
  const body: unknown = await response.json().catch(() => null);
  return body && typeof body === "object" && "detail" in body && typeof body.detail === "string"
    ? body.detail : `The request failed (${response.status}).`;
}

export async function uploadEvidence(file: File, category: string) {
  const response = await apiFetch("/api/documents", {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Document-Filename": encodeURIComponent(file.name),
      "X-Document-Category": category,
    },
    body: file,
  });
  if (!response.ok) throw new Error(await documentResponseError(response));
}
