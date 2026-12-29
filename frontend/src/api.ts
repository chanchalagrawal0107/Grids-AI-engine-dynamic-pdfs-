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
  audience: "child" | "student" | "general" | "professional";
  outputs: string[];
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
  review: string | null;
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

export type Citation = { n: number; chunk_id: number; page: number; label: string; lesson: string | null; article?: string | null };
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

// ---------------------------------------------------------------- studio (Phase 6)

export type Mark = { start_ms: number; end_ms: number; char_start: number; char_end: number };
export type TtsAsset = { id: string; url: string; format: string; duration_ms: number; marks: Mark[]; marks_estimated: boolean; model: string; cached: boolean };
export const tts = (text: string, lang: string, voice = "hala") =>
  api<TtsAsset>("/v1/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, lang, voice }) });

export type MediaKind = "lesson_video" | "book_video" | "dialogue";
export type Aspect = "16:9" | "9:16" | "1:1";
export type MediaSummary = {
  id: string;
  document_id: string;
  kind: MediaKind;
  scope_id: string | null;
  lang: "ar" | "en";
  title: string;
  status: "queued" | "running" | "ready" | "failed";
  job_id: string | null;
  aspects: Aspect[];
  duration_ms: number | null;
  score: number | null;
};
export type Scene = {
  n: number;
  kind: "start" | "image" | "word" | "question" | "end" | "turn";
  speaker: "hala" | "zaid";
  narration: string;
  data: Record<string, any>;
  status: "pending" | "ready" | "failed";
  error: string | null;
  duration_ms: number | null;
  marks: Mark[];
  marks_estimated: boolean;
  start_ms: number | null;
  audio_url: string | null;
};
export type LessonScript = {
  title: string;
  greeting: string;
  key_points: string[];
  words: { term: string; meaning: string }[];
  questions: { question: string; options: string[]; answer: number; explanation: string }[];
  summary: string;
  closing: string;
};
export type DialogueScript = { title: string; turns: { speaker: "hala" | "zaid"; text: string }[] };
export type Media = MediaSummary & {
  script: LessonScript | DialogueScript | null;
  verify: { score: number; fallback?: boolean; dropped?: Record<string, number>; flagged_turns?: number[] } | null;
  meta: { generator?: string; ai_generated?: boolean; model?: string; audience?: string };
  outputs: { duration_ms?: number; audio?: { file: string; peaks: number[] }; videos?: Record<string, { file: string; duration_ms: number }> };
  files: Partial<Record<Aspect | "srt" | "vtt" | "audio", string>>;
  scenes: Scene[];
};

const json = (body: unknown) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const listMedia = (docId: string) => api<{ media: MediaSummary[] }>(`/v1/documents/${docId}/media`).then((r) => r.media);
export const createMedia = (docId: string, kind: MediaKind, scopeId?: string) => api<MediaSummary>(`/v1/documents/${docId}/media`, json({ kind, scope_id: scopeId }));
export const getMedia = (id: string) => api<Media>(`/v1/media/${id}`);
export const retryScene = (id: string, n: number) => api<MediaSummary>(`/v1/media/${id}/scenes/${n}/retry`, { method: "POST" });
export const renderAspect = (id: string, aspect: Aspect) => api<MediaSummary>(`/v1/media/${id}/render`, json({ aspect }));

// ---------------------------------------------------------------- knowledge outputs (Phase 7)

export type ReviewState = "unreviewed" | "approved" | "rejected";
export type UnitKnowledge = {
  unit_id: string;
  title: string;
  start_page: number;
  end_page: number;
  article: { title: string; sections: number; reading_minutes: number; tags: string[]; review: ReviewState; lang: string } | null;
  mindmap: { ideas: number; relations: number } | null;
  questions: number;
};
export type Knowledge = {
  summary: { summary: string; tags: string[]; review: ReviewState; lang: string; generator: string } | null;
  units: UnitKnowledge[];
  counts: { chapters: number; sections: number; ideas: number; relations: number; questions: number; explainers: number };
  media: Partial<Record<MediaKind, { count: number; duration_ms: number | null }>>;
  review: { unreviewed: number };
  job: { id: string; status: Job["status"]; step: string | null } | null;
};
export type Article = {
  unit_id: string;
  unit: string;
  start_page: number;
  end_page: number;
  lang: string;
  title: string;
  intro: string;
  tags: string[];
  sections: { heading: string; body: string; pages: { page: number; label: string }[] }[];
  takeaway: string;
  reading_minutes: number;
  review: ReviewState;
  generator: string;
  dialogue: { id: string; status: string } | null;
};
export type MapUnit = { unit_id: string; title: string; review: ReviewState; ideas: { label: string; detail: string; pages: number[] }[]; relations: { source: number; target: number; label: string }[] };
export type MindMap = { units: MapUnit[]; links: { source: [string, number]; target: [string, number]; shared: string[] }[] };
export type UnitMastery = { unit_id: string; title: string; total: number; answered: number; mastered: number; mastery: number };
export type PracticeQ = { id: string; unit_id: string; origin: "book" | "generated"; lang: string; question: string; options: string[]; pages: number[] };
export type AnswerResult = { correct: boolean; answer: number; explanation: string; pages: number[]; unit: { total: number; mastered: number; mastery: number } };
export type ReviewItem = { type: "section" | "media" | "knowledge" | "question"; id: string; kind: string; title: string; page: number | null; preview: string; score: number | null; unsupported: string[]; review: ReviewState; note: string | null };

export const getKnowledge = (docId: string) => api<Knowledge>(`/v1/documents/${docId}/knowledge`);
export const buildKnowledge = (docId: string) => api<{ job: { id: string } }>(`/v1/documents/${docId}/knowledge`, { method: "POST" });
export const getArticle = (docId: string, unitId: string) => api<Article>(`/v1/documents/${docId}/knowledge/articles/${unitId}`);
export const getMindMap = (docId: string) => api<MindMap>(`/v1/documents/${docId}/knowledge/mindmap`);
export const getPractice = (docId: string, learner: string) => api<{ units: UnitMastery[]; total: number; mastery: number }>(`/v1/documents/${docId}/practice?learner=${learner}`);
export const getRound = (docId: string, learner: string, unit?: string) =>
  api<{ questions: PracticeQ[] }>(`/v1/documents/${docId}/practice/round?learner=${learner}${unit ? `&unit=${unit}` : ""}`).then((r) => r.questions);
export const answerQuestion = (docId: string, learner: string, questionId: string, choice: number) =>
  api<AnswerResult>(`/v1/documents/${docId}/practice/answers`, json({ learner, question_id: questionId, choice }));
export const getReview = (docId: string, status: ReviewState | "all") =>
  api<{ items: ReviewItem[]; counts: Record<ReviewState, number> }>(`/v1/documents/${docId}/review?status=${status}`);
export const decide = (docId: string, item: Pick<ReviewItem, "type" | "id">, decision: ReviewState, note?: string) =>
  api<ReviewItem>(`/v1/documents/${docId}/review`, json({ type: item.type, id: item.id, decision, note }));

// ---------------------------------------------------------------- Matn mode (Phase 8)

export type Audience = "child" | "student" | "general" | "professional";
export type OutputName = "activities" | "knowledge" | "lesson_videos" | "book_video" | "dialogues";
export type EstimateItem = { output: "understand" | OutputName; model_calls: number; input_tokens: number; output_tokens: number; tts_chars: number; minutes: number; cost_usd: number | null; required: boolean };
export type Estimate = { pages: number; chars: number; lang: string; chapters_estimated: number; lessons_estimated: number; priced: boolean; currency: string;
  models: { chat: string | null; speech: string | null; embeddings: string | null }; items: EstimateItem[] };
export type ArticleRef = { number: number; label: string; title: string; page: number; page_label: string };
export type Tree = { num: number } | { var: string } | { op: string; args: Tree[] };
export type Explainer = {
  id: string; unit_id: string; lang: string; kind: "calculator" | "rule_check" | "comparison" | "decision"; title: string; review: string;
  citation: { article: string | null; article_title: string | null; page: number; page_label: string };
  inputs?: { name: string; label: string; unit: string; min: number; max: number; default: number }[];
  formula?: string; tree?: Tree; result_label?: string; result_unit?: string;
  rules?: { when: string; tree: Tree; message: string }[]; ok_message?: string;
  columns?: string[]; rows?: string[][];
  start?: string; nodes?: { id: string; question: string; yes: string; no: string; outcome: string }[];
};
export type ExportFile = { name: string; label: string; url: string; media_id?: string; kind?: string };

export function estimateDocument(file: File) {
  const body = new FormData();
  body.append("file", file);
  return api<Estimate>("/v1/documents/estimate", { method: "POST", body });
}
export function uploadWithOptions(file: File, audience: Audience, outputs: OutputName[]) {
  const body = new FormData();
  body.append("file", file);
  body.append("audience", audience);
  body.append("outputs", outputs.length ? outputs.join(",") : "none");
  return api<{ duplicate: boolean; document: DocSummary }>("/v1/documents", { method: "POST", body });
}
export const getArticles = (docId: string) => api<{ articles: ArticleRef[] }>(`/v1/documents/${docId}/articles`).then((r) => r.articles);
export const getExplainers = (docId: string, unit?: string) =>
  api<{ explainers: Explainer[] }>(`/v1/documents/${docId}/knowledge/explainers${unit ? `?unit=${unit}` : ""}`).then((r) => r.explainers);
export const listExports = (docId: string) => api<{ files: ExportFile[] }>(`/v1/documents/${docId}/exports`).then((r) => r.files);
