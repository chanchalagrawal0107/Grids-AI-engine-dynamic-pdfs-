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
  width: number;
  height: number;
  text: string;
};

export type Lesson = { id?: string; title: string; start_page: number; end_page: number };
export type Unit = { id?: string; title: string; start_page: number; end_page: number; lessons: Lesson[] };

export type DocDetail = DocSummary & {
  image_token: { exp: number; sig: string };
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

export type Kind = "dialogue" | "video" | "listen" | "game" | "quiz";
export type Slide = { label: string; narration: string };
export type QuizQ = { question: string; options: string[]; answer: number; explanation: string };
export type DialogueQ = { question: string; idea: string | null; choices: string[] };
export type SectionContent = {
  slides?: Slide[];
  text?: string;
  sentences?: string[];
  columns?: string[];
  pairs?: { left: string; right: string }[];
  questions?: (QuizQ | DialogueQ)[];
};
export type Section = {
  id: string;
  page: number;
  kind: Kind;
  reason: string;
  title: string;
  heading: string;
  lang: string | null;
  bbox: [number, number, number, number];
  status: string;
  lesson_id: string | null;
  content: SectionContent | null;
  generator: string | null;
  ai_generated: boolean;
  crop_url: string;
};
export type Progress = { learner: string; completed: Record<string, number | null>; lessons: Record<string, { done: number; total: number; stars: number }> };

export const listSections = (id: string) => api<{ sections: Section[] }>(`/v1/documents/${id}/sections`).then((r) => r.sections);
export const getProgress = (id: string, learner: string) => api<Progress>(`/v1/documents/${id}/progress?learner=${learner}`);
export const putProgress = (id: string, learner: string, sectionId: string, score: number | null) =>
  api<Progress>(`/v1/documents/${id}/progress`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ learner, section_id: sectionId, score }) });
export const explainSection = (id: string, sid: string) => api<{ explanation: string; lang: string }>(`/v1/documents/${id}/sections/${sid}/explain`, { method: "POST" });
export const processDocument = (id: string) => api<{ job: { id: string } }>(`/v1/documents/${id}/process`, { method: "POST" });
export const sectionCropUrl = (docId: string, sid: string, token: { exp: number; sig: string }) => `/v1/documents/${docId}/sections/${sid}/image?exp=${token.exp}&sig=${token.sig}`;

/** Pseudonymous learner id kept on this device (no personal data). */
export function learnerId(): string {
  try {
    let id = localStorage.getItem("learner");
    if (!id) {
      id = "l-" + crypto.randomUUID();
      localStorage.setItem("learner", id);
    }
    return id;
  } catch {
    return "l-anonymous-device";
  }
}

// ---------------------------------------------------------------- tutor (Phase 5)

export type Citation = { n: number; chunk_id: number; page: number; label: string; lesson: string | null };
export type TutorMessage = { id?: number; role: "user" | "assistant"; content: string; citations: Citation[]; meta?: { refused?: boolean; unsupported?: boolean; grounded?: number } };
export type TutorEvent =
  | { type: "sources"; sources: Citation[] }
  | { type: "delta"; text: string }
  | { type: "done"; message: TutorMessage }
  | { type: "error"; message: string };

export const createTutorSession = (docId: string, learner?: string) =>
  api<{ id: string }>(`/v1/documents/${docId}/tutor/sessions`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ learner }) });

/** POST + Server-Sent Events (EventSource cannot POST or send the API key, so the stream is read with fetch). */
export async function askTutor(sessionId: string, content: string, page: number | undefined, onEvent: (e: TutorEvent) => void) {
  const headers = new Headers({ "Content-Type": "application/json" });
  const key = getKey();
  if (key) headers.set("Authorization", `Bearer ${key}`);
  const res = await fetch(`/v1/tutor/sessions/${sessionId}/messages`, { method: "POST", headers, body: JSON.stringify({ content, page }) });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body.error?.message ?? body.detail ?? res.statusText);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const type = block.match(/^event: (\w+)/m)?.[1];
      const data = block.match(/^data: (.*)$/m)?.[1];
      if (type && data) onEvent({ type, ...JSON.parse(data) } as TutorEvent);
    }
  }
}
