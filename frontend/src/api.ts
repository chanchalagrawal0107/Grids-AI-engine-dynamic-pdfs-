// Thin fetch wrapper for /v1. Dev-only: the tenant key lives in localStorage (README §K).

export class ApiError extends Error {
  constructor(public status: number, message: string, public category?: string) {
    super(message);
  }
}

export function getKey(): string {
  try {
    return localStorage.getItem("apiKey") ?? "";
  } catch {
    return "";
  }
}

export function setKey(key: string) {
  try {
    localStorage.setItem("apiKey", key);
  } catch {
    /* storage unavailable: key lasts for this page only */
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const key = getKey();
  if (key) headers.set("Authorization", `Bearer ${key}`);
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    // Gateway errors: {error: {category, message, request_id}}; auth/validation errors: {detail}.
    throw new ApiError(res.status, body.error?.message ?? (typeof body.detail === "string" ? body.detail : res.statusText), body.error?.category);
  }
  return res.status === 204 ? (undefined as T) : res.json();
}

export type Health = { status: string; version: string; db: string };
export type Me = { tenant_id: string; name: string };

export type DocStatus = "processing" | "ready" | "needs_review" | "failed";

export type DocSummary = {
  id: string;
  filename: string;
  status: DocStatus;
  page_count: number;
  title: string | null;
  title_alt: string | null;
  subject_en: string | null;
  subject_ar: string | null;
  grade: number | null;
  part: number | null;
  languages: string[];
  units: number;
  lessons: number;
  flagged_pages: number;
  cover_url: string;
  job: { id: string; status: string } | null;
};

export type PageInfo = {
  page: number;
  label: string;
  lang: string | null;
  page_type: string | null;
  summary: string | null;
  flags: string[];
  is_scanned: boolean;
  thumb_url: string;
  image_url: string;
};

export type Lesson = { id?: string; title: string; start_page: number; end_page: number };
export type Unit = { id?: string; title: string; start_page: number; end_page: number; lessons: Lesson[] };

export type DocDetail = DocSummary & {
  pages: PageInfo[];
  outline: Unit[];
  identity_meta: Record<string, unknown>;
  outline_meta: { source?: string; rejected_reason?: string };
};

export type StepState = { key: string; status: "pending" | "running" | "done" | "failed"; duration_ms: number | null };
export type Job = { id: string; status: "queued" | "running" | "succeeded" | "failed"; step: string | null; error: string | null; steps: StepState[]; duration_ms: number | null };
export type JobEvent = { id: number; ts: number; step: string | null; kind: string; data: Record<string, any> };
export type SearchHit = { chunk_id: number; page: number; label: string; lesson: string | null; heading: string; text: string };

export const listDocuments = () => api<{ documents: DocSummary[] }>("/v1/documents").then((r) => r.documents);
export const getDocument = (id: string) => api<DocDetail>(`/v1/documents/${id}`);
export const deleteDocument = (id: string) => api<void>(`/v1/documents/${id}`, { method: "DELETE" });
export const getJob = (id: string) => api<Job>(`/v1/jobs/${id}`);
export const getEvents = (id: string, after = 0) => api<{ events: JobEvent[] }>(`/v1/jobs/${id}/events?after=${after}`).then((r) => r.events);
export const retryJob = (id: string) => api<unknown>(`/v1/jobs/${id}/retry`, { method: "POST" });
export const searchDocument = (id: string, q: string) => api<{ results: SearchHit[] }>(`/v1/documents/${id}/search?q=${encodeURIComponent(q)}`).then((r) => r.results);

export function uploadDocument(file: File) {
  const body = new FormData();
  body.append("file", file);
  return api<{ duplicate: boolean; document: DocSummary }>("/v1/documents", { method: "POST", body });
}
