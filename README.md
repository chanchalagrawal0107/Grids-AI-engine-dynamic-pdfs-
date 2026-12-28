# Grids AI Engine — Book-to-Learning Engine

> Turns a school textbook PDF into **(1) an interactive book for children** guided by an AI teacher ("المعلّمة هالة" / Teacher Hala) and **(2) narrated lesson videos**. It sits on a **unified, provider-agnostic AI gateway**.

This is the first vertical slice of the **Grids AI Engine** platform. It covers engines **E01 (Unified AI Gateway)**, **E02 (AI Tutor, text)**, **E03 (Document Intelligence)**, **E04 (Learning Content & Games)** and **E05 (Grids AI Studio, lesson video)** from the master requirements.

| Status | Current phase | Last updated |
|---|---|---|
| In development | Phase 1 — Repository audit & foundation | 2026-12-28 |

---

## Table of contents

- [A. Project overview](#a-project-overview)
- [B. Requirements extracted from reference materials](#b-requirements-extracted-from-reference-materials)
- [C. Consolidated technical requirements](#c-consolidated-technical-requirements)
- [D. Phase-by-phase development roadmap](#d-phase-by-phase-development-roadmap)
- [E. Proposed project architecture](#e-proposed-project-architecture)
- [F. Technology stack](#f-technology-stack)
- [G. Repository structure](#g-repository-structure)
- [H. Testing strategy](#h-testing-strategy)
- [I. Progress tracker](#i-progress-tracker)
- [J. Repository audit (Phase 1)](#j-repository-audit-phase-1)
- [K. Setup, running and API usage](#k-setup-running-and-api-usage)
- [L. Known limitations and open questions](#l-known-limitations-and-open-questions)

Legend used throughout: **[R1]** Recording 1 · **[R2]** Recording 2 · **[PDF]** Master Requirements · **[PROPOSED]** an engineering decision not dictated by the sources.

---

## A. Project overview

### Purpose
Schools and publishers (Dorosak, EDIVARO LMS, iBALBooks, Aleem, iBook.ps — see [PDF] integration map) have curricula locked in static PDF textbooks. The engine:

1. **Reads** a whole textbook, identifies it (subject, grade, part) and splits it into units and lessons.
2. **Cuts every page into sections** and decides what each section should become: a narrated *video*, a *listen* (read-aloud) block, a *dialogue* (open discussion questions), a matching *game* or a *quiz*.
3. **Generates** those activities, grounded in the page they came from, and presents them in a child-friendly **interactive book reader** with Teacher Hala.
4. **Writes, voices and renders a lesson video** for any lesson: script, verification against the source pages, word-timed narration, scenes, and MP4 export.
5. Lets the learner **talk to Teacher Hala**, an AI tutor grounded in the book with page citations.

### Problem statement
Turning a textbook into interactive, narrated, gamified content is slow manual work. Generic AI tools hallucinate, ignore the source page, handle Arabic (RTL, diacritics) poorly and lock you into one model vendor. The [PDF] mandate is a **company-owned, API-first, multi-model** platform that does this with **evidence (page citations), human review, cost metering and tenant isolation**.

### Objectives and expected outcomes
- A PDF goes in and a playable interactive book comes out. The engine's work is visible as a step-by-step **replay** ([R1], [R2]).
- Any lesson can be turned into a **verified, narrated video** with word-level captions ([R2]).
- Every generated artifact keeps **source page references** and a **verification score** ([R2], [PDF] E03/E04).
- All AI calls go through **one gateway** that can switch providers by configuration and logs tokens, latency and cost ([PDF] E01).
- The UI is bilingual (**Arabic/English, RTL/LTR**) ([R1], [PDF] principles).

### Major features
| Feature | Source |
|---|---|
| Book ingestion, page understanding, book identification | [R1] [R2] [PDF E03] |
| Unit/lesson segmentation (e.g. 20 lessons in 5 units) | [R1] [R2] |
| Page → section segmentation with type, title and rationale | [R1] |
| Activity generation: video, listen, dialogue, game, quiz | [R1] [PDF E04] |
| Interactive book reader with Teacher Hala, stars, "Read to me" | [R1] |
| Word-timed narration ("each word has its time"), cached per device | [R1] [R2] |
| Lesson video: script → verifier → voice → scenes → MP4 | [R2] [PDF E05] |
| Engine replay view (stepper, pause/next, real duration) | [R1] [R2] |
| Teacher Hala chat tutor (grounded, cited) | [R1] button + [PDF E02] |
| Unified AI gateway: adapters, routing, budgets, usage/cost logs | [PDF E01] |

### Place in the Grids AI Engine ecosystem
```mermaid
flowchart LR
  subgraph This repository
    E01[E01 Unified AI Gateway]
    E03[E03 Document Intelligence]
    E04[E04 Learning Content & Games]
    E05[E05 Studio: lesson video]
    E02[E02 Tutor: Teacher Hala text]
  end
  E03 --> E04 --> E02
  E03 --> E05
  E04 & E05 & E02 & E03 --> E01
  E01 --> P[(Bedrock / OpenAI-compatible / local models)]
  Dorosak & EDIVARO & iBook[iBook.ps / iBALBooks / Aleem] -. "versioned API /v1" .-> E03
  Later[E06–E15: CMS, CRM, Marketing, BI, Agents...] -. "reuse E01 later" .-> E01
```
E06–E15 (CMS, sales, marketing, commerce, BI, agents, support, engineering automation, vertical assistants) are **out of scope** for this repository. They will reuse the E01 gateway later.

---

## B. Requirements extracted from reference materials

> **Important finding:** neither recording has spoken instructions. Both are **screen captures of a working product**. The only audio is the product's own Arabic narration (Teacher Hala reading lessons about microscopes and cells). Every requirement below was **inferred from the on-screen UI, labels and behaviour**, frame by frame. See [L. Open questions](#l-known-limitations-and-open-questions), Q1.

### B.1 Recording 1 — "PDF textbook → interactive book" (4 min 0 s)

The demo book is *العلوم والحياة – الصف الثامن – الجزء الأول* (Science & Life, Grade 8, Part 1). The header reads *"إعادة لما فعله المحرك · استغرق فعليًا دقيقة"*: "a replay of what the engine did · it actually took one minute".

**Engine replay (6 steps)**

| ID | Requirement | Evidence (on-screen) |
|---|---|---|
| R1-01 | Ingest a full textbook PDF and show the page count | Step ① *يفتح الكتاب* "opens the book": thumbnail grid fills, big counter **"87 صفحة دخلت المحرك"** ("87 pages entered the engine") |
| R1-02 | Read and understand every page, with visible progress and a short summary per page | Step ② *يقرأ ويفهم* "reads & understands": processed pages get a yellow outline, per-page summaries scroll on the side |
| R1-03 | Identify the book: title, subject, grade, part | Card *عرف وحده* ("identified it on its own"): title, المادة subject = علوم, الصف grade = 8, الجزء part = 1 |
| R1-04 | Split the book into **units and lessons**. Colour-code units, show each lesson as a card with title and page thumbnails | Step ③ *يقسمه إلى دروس* "splits it into lessons": **"20 درسًا في 5 وحدات"** ("20 lessons in 5 units"), "each colour is a unit, each box is one lesson the engine understands on its own" |
| R1-05 | Cut each page into **regions (bounding boxes)** and decide for each what it should become, with a **title and a one-line rationale** | Step ④ *يقطع كل صفحة* "cuts each page": "it cuts the page into sections and decides what suits each one". Coloured boxes on the page plus a card list (type badge, title, rationale) |
| R1-06 | Five section types: **حوار Dialogue** (open questions/discussion), **فيديو Video** (narrated explanation of an image/story), **صوت / استمع Listen** (short text to hear/reflect on), **لعبة Game** (matching), **اختبار Quiz** (questions with definite answers) | Badges and rationales, e.g. Video: "the picture needs explaining — the discovery of cells is a story better seen than read". Game: "parts with a function each — matching through play is easier to memorise" |
| R1-07 | Turn each section into an interactive component and show **source crop → result** | Step ⑤ *كل قسم يصير…* "each section becomes…": "section from the book · page 9" →(صار "became")→ game/quiz/video preview |
| R1-08 | Summarise the page as activity counts by type, with actions **Open for kids / Review lesson / From start** | Step ⑥ *كتاب تفاعلي* "interactive book": "every section of the page became something the student does". 2 quiz · 1 game · 3 video · 3 listen · 3 dialogue. Buttons *افتح للأطفال*, *راجع الدرس*, *من البداية* |
| R1-09 | Replay UI: stepper with done-ticks, **Back, Pause, Next**, real elapsed duration | Header controls *رجوع* back, *توقف* pause, *التالي* next |

**Library**

| ID | Requirement | Evidence |
|---|---|---|
| R1-10 | Grade → semester → book navigation. Semester cards show date range and book count. Language toggle | *الصف الثامن · اختر الفصل* "Grade 8 · choose the semester". Semester 1 "from the start of the year to winter" (1 book). Semester 2 "from winter to summer" (0 books). **English** button, Hala avatar |

**Interactive reader**

| ID | Requirement | Evidence |
|---|---|---|
| R1-11 | Two-page spread with the book's original pages. Section regions are **overlaid** with coloured borders and type badges. Completed sections show a ✓ | Spread view, badges *حوار / فيديو / استمع / لعبة / اختبار*, ✓ after completion |
| R1-12 | Header: back, menu, book title + unit subtitle, page indicator *"صفحة ٨ – ٩ من ١٠٨"* ("pages 8–9 of 108"). Large prev/next arrows | Visible throughout |
| R1-13 | Side panel: **Teacher Hala** avatar with greeting bubble (*"الخلية والحياة. هيا نكتشفها معًا!"*, "Cell & Life — let's discover it together!"), current lesson card with **3-star progress**, **اقرأ لي "Read to me"**, **"Sections of this page — tap any section"** list (type, title, play button, page number), **تكلّم مع المعلّمة هالة "Talk to Teacher Hala"** | Side panel |
| R1-14 | "Read to me" reads the page aloud with a **bottom karaoke bar** highlighting the current word. While playing, controls become **توقف pause / أبطأ slower / أوقف stop** | Karaoke bar with highlighted word, three controls |
| R1-15 | Narration audio is generated **the first time it is played on a device and cached** after that | Toast *"صوت هالة لهذا القسم يُسجَّل عند تشغيله لأول مرة على الجهاز"* ("Hala's voice for this section is recorded the first time it is played on the device") |
| R1-16 | Section modal (all types): back, title, lesson name, **ما فهمت "I didn't understand"** button, Hala avatar with expressions (neutral / speaking / happy thumbs-up), speech bubble with a replay-audio button | Modal chrome |
| R1-17 | **Video** section: a sequence of narrated slides. Each slide has an image (book crop **or** an external public-domain image with attribution *"Public domain · Wikimedia Commons"*), a label chip, and a caption with the current word highlighted. Also playable as a standard video (player shows 0:00 / 0:27) | Leeuwenhoek / Hooke / honeycomb slides |
| R1-18 | **Game** (matching): "connect each part to its function". Tap pairs; correct pairs turn green. Praise on success (*"ممتاز، أنت بطل!"*, "Excellent, you're a hero!") | Microscope parts ↔ functions |
| R1-19 | **Quiz**: MCQ series with progress dots. Spoken feedback with an explanation on a correct answer (*"…أربعون ضرب خمسة عشر يساوي ستمئة"*, "40 × 15 = 600"). Wrong options greyed. End card with **stars** and "you finished the game! 4 of 4" + Next | Quiz flow |
| R1-20 | **Listen** section: read-aloud of the section text with karaoke highlighting | Bottom bar during listen |
| R1-21 | **Progress**: the lesson's stars fill as sections are completed (0 → 2 → 3) | Lesson card |
| R1-22 | All learner-facing Arabic text is **fully diacritised** for children | Captions |

### B.2 Recording 2 — "PDF textbook → lesson video" (2 min 41 s)

Same book (96 pages in this run). The header reads *"إعادة لما فعله المحرك · استغرق فعليًا 6 دقائق"*: "replay … it actually took 6 minutes".

| ID | Requirement | Evidence |
|---|---|---|
| R2-01 | Seven-step engine pipeline with replay UI (back / pause / next) | ① يفتح الكتاب *opens book* ② يقرأ ويفهم *reads & understands* ③ يقسم الكتاب *splits the book* ④ يكتب الدرس *writes the lesson* ⑤ يصنع الصوت *makes the voice* ⑥ يصنع الفيديو *makes the video* ⑦ جاهز *ready* |
| R2-02 | Ingestion, page summaries, identification and unit/lesson split as in R1-01…R1-04 | "96 pages entered the engine". Page 3–6 summaries. Same 20 lessons / 5 units |
| R2-03 | **Lesson writing** for one lesson (*المجاهر (١)* Microscopes 1): shows the lesson's source pages and *ما كتبه المحرك* "what the engine wrote" as **numbered key-point sentences** | Five numbered, diacritised sentences |
| R2-04 | Extract **lesson words** (vocabulary chips) and **questions** | *كلمات الدرس*: الكائنات الحية الدقيقة، المجهر المركب، العدسة الشيئية، الخلية، الشريحة. *أسئلة*: three questions |
| R2-05 | A **verifier** checks the written lesson against the source pages and reports a score | *"المدقِّق راجع الدرس على الصفحات — الدرجة 72%"* ("the verifier checked the lesson against the pages — score 72%") |
| R2-06 | **Voice**: "each sentence becomes audio, and each word has its time". Per-sentence progress (44 of 44), waveform, current word highlighted | Step ⑤ |
| R2-07 | **Scene plan**: typed scenes: *بداية* start (title card), *صورة من الكتاب* image from the book (with caption), *كلمة* word, *سؤال* question, *نهاية* end ("What did we learn?") | *مشاهد الفيديو* "video scenes" grid |
| R2-08 | **Rendered video**: 16:9 slides with title, image and bullet cards that appear in sync with narration, Hala avatar, **karaoke captions**, a question scene that highlights the correct answer, a summary scene, and a closing line ("in the next lesson we learn more about microscopes") | *الفيديو الذي صنعه المحرك* "the video the engine made" |
| R2-09 | Narration persona: a friendly teacher addressing children (*"مرحبًا يا أصدقائي"* "hello my friends", *"أحسنتم"* "well done") | Audio transcript |

### B.3 Master Requirements PDF (18 pages) — what applies here

| ID | Requirement | PDF section | Applies |
|---|---|---|---|
| PDF-01 | Every engine exposes a **versioned API**, works standalone and embedded, has **tenant isolation**, **AR/EN UI and RTL/LTR**, **usage metering**, and provider switching **without changing provider-specific code** | 01 Product principles | Yes |
| PDF-02 | Provider adapters (Bedrock incl. Nova/Claude/Cohere, OpenAI, Gemini, Anthropic, open models). Chat, streaming, structured output, embeddings, rerank, image, STT, TTS are **separate capabilities**. Never assume every provider has every feature | 03 E01 | Yes (subset) |
| PDF-03 | Model registry (IDs, region, capability flags, rate cards, quota). Per-tenant budgets, timeouts, bounded retries, circuit breakers, idempotency, policy-approved fallbacks. Log input/output/cache units, media seconds, cost | 03 E01 | Yes |
| PDF-04 | Retrieval: embeddings, hybrid keyword/vector search, rerank, **source citations**. Respect tenant/source access before retrieval | 03 E01 | Yes |
| PDF-05 | E01 acceptance: **two text adapters + one embedding adapter pass a shared contract test**. Streaming, budget enforcement, fallback under simulated failure, per-request cost/latency logs with redacted payloads, AR vs EN comparison | 03 E01 | Yes |
| PDF-06 | Tutor: standalone API + embeddable widget. Lesson mode, free chat, correction with examples, flashcards, practice. **Retrieve passages with page/lesson citations. Refuse unsupported claims or say what is uncertain** | 04 E02 | Text slice |
| PDF-07 | Voice tutor (STT → reasoning → TTS or speech-to-speech), learning analytics, entitlements | 04 E02 | Later |
| PDF-08 | Ingestion: PDF (+DOCX/PPTX/EPUB/images later). Validate type/size, quarantine/scan, **OCR scanned pages**, recover headings/tables/captions, **page coordinates**, **page citations and confidence**, flag extraction failures | 05 E03 | Yes (PDF first) |
| PDF-09 | Transformation: summaries, structured lessons, flashcards, quizzes **with answer keys/rationales**, interactive exercises, audio narration, video scripts, **mini-games**, concept maps / knowledge trees. **Educator review** | 05 E04 | Yes (subset) |
| PDF-10 | Workflow: upload → extract/OCR → normalize → chunk/index → draft JSON → **validate** → editor review → render → publish/export. **Versions and citations per artifact; edits regenerate only affected units**. Export HTML/JSON/PDF/MP3/MP4/CSV | 05 E03/E04 | Yes (core path) |
| PDF-11 | Studio: scene intelligence → editable storyboard, timed shots. Captions, TTS, brand templates. **Async render pipeline with scene-level status, progress, preview, cancel/resume, retry, cost estimate before generation**. FFmpeg composition. **MP4 16:9, 9:16, 1:1 + SRT/VTT + project JSON**. Approval before publication | 06 E05 | Yes (lesson video) |
| PDF-12 | Studio acceptance: 30–60 s bilingual video, ≥4 coherent scenes, readable captions, narration, **failed-scene retry without full re-render**, asset provenance, 3 aspect ratios | 06 E05 | Yes |
| PDF-13 | API conventions: `POST /v1/chat`, `/v1/documents`, `/v1/jobs`, `GET /v1/jobs/{id}`, signed webhooks. Data contract fields `tenant_id, user_id, request_id, job_id, model_id, source_refs, usage, cost, status, errors` | 11 | Yes |
| PDF-14 | Security: tenant-scoped queries/storage, RBAC, encrypted transport, secret management, upload scanning, **sanitize rendered HTML, validate tool args, defend against prompt injection**, retention/deletion, **no raw student data in logs** | 12 | Yes |
| PDF-15 | Quality: AR/EN eval sets, hallucination and citation tests, RTL, **WCAG**, mobile. **Label generated content**. Versioned prompts | 12 | Yes |
| PDF-16 | Targets (proposed): text success ≥99%, **p95 first token ≤3 s**, job status visible, retries bounded, no cross-tenant exposure | 12 | Baseline |
| PDF-17 | Cost: rate cards with effective dates, per-plan quotas with warning and hard cap, **estimate expensive media jobs first**, reuse generated audio | 13 | Yes |
| PDF-18 | No external publishing, spending or irreversible operations without explicit authorization. No credentials or customer data in Git | 01, 16 | Yes |
| PDF-19 | Definition of Done: reviewed, reproducible setup, documented API, automated tests, bilingual UX, cost logs, permission checks, demo, deploy/rollback steps, known limitations. **No placeholders marked as shipped** | 16 | Yes |
| PDF-20 | Visual reference: indigo `#4840EF`, navy `#182849`, pale `#F3F8FD` (iBook palette only, no logo) | 17 | See conflict C5 |

**Not in scope for this repository** (documented so nothing is silently dropped): E06 CMS, E07 Sales, E08 Marketing, E09 Workflow agents, E10 Commerce, E11 BI, E12 Product research, E13 Support, E14 Engineering automation, E15 Vertical assistants, voice/real-time tutor, SCORM/xAPI, avatar lip-sync, billing/entitlements, mobile SDKs.

### B.4 Conflicts between sources (and recommended interpretation)

| # | Conflict | Recommendation |
|---|---|---|
| C1 | Page count differs: 87 (R1 replay), 96 (R2 replay), "of 108" (R1 reader) | Use the PDF's physical page count as the source of truth. Show the **printed page label** when one is detected. The runs probably used different PDF exports |
| C2 | The same section type is labelled *صوت* "audio" in the R1 pipeline and *استمع* "listen" in the reader | One type id `listen`, label استمع / "Listen" |
| C3 | Step 3 is *يقسمه إلى دروس* (R1) vs *يقسم الكتاب* (R2) | Same step: `segment` → units + lessons |
| C4 | R1 "video" sections play as in-reader narrated slides. R2 produces a whole-lesson MP4 | **One scene model and one renderer**: the browser plays scenes live, FFmpeg exports them to MP4. A section video is a short lesson video |
| C5 | Recordings use a warm cream/ink/red/green/yellow kids palette. The PDF references the iBook palette (indigo/navy/pale blue) | Follow the recordings for the learner UI (explicit instruction: follow the visual references). All colours are CSS tokens so a brand theme can swap them |
| C6 | R1 video slides use external Wikimedia Commons images. The PDF requires owned/licensed assets with provenance | Default to **book crops**. External images are optional, limited to public-domain/CC sources, and the **licence and attribution are stored with the asset** |

---

## C. Consolidated technical requirements

### Functional
1. Upload a textbook PDF and track processing as a **job with named steps, live progress and a replayable event log** (R1-01..09, R2-01, PDF-11).
2. Per-page text and image extraction with coordinates. OCR fallback for scanned pages (PDF-08).
3. Per-page summaries. Book identification (title, subject, grade, part, language) (R1-02/03).
4. Unit and lesson segmentation with page ranges (R1-04).
5. Page section segmentation: bbox, type ∈ {dialogue, video, listen, game, quiz}, title, rationale (R1-05/06).
6. Activity generation per section, validated against a JSON schema, with source refs (R1-07, PDF-09/10).
7. Interactive reader with overlays, side panel, modals for all five types, progress stars (R1-11..21).
8. TTS with **word-level timings**, cached by content hash ("generated on first play") (R1-14/15, R2-06).
9. Lesson script + vocabulary + questions + **verifier score** (R2-03..05).
10. Scene planning and MP4 rendering with karaoke captions. 16:9 / 9:16 / 1:1, SRT/VTT, scene-level retry (R2-07/08, PDF-11/12).
11. Teacher Hala chat: grounded answers with page citations, refusal when unsupported, re-explanation on "I didn't understand" (R1-13/16, PDF-06).
12. Library: grade → semester → book. AR/EN toggle (R1-10).

### Non-functional
- **Bilingual + RTL/LTR** everywhere, diacritised Arabic for learners (R1-22, PDF-01).
- **Observability:** every AI call logs request_id, tenant, model, tokens, latency and cost. Payloads are redacted (PDF-03/05/14).
- **Resumability:** a failed job resumes from its last completed step. A failed scene re-renders alone (PDF-10/12).
- **Provider independence:** business logic never imports a vendor SDK (PDF-01/02).
- **Accessibility:** keyboard navigation, focus states, alt text, WCAG AA contrast, captions on all audio (PDF-15).

### Frontend
React SPA. Library, upload, engine replay (6-step book flow and 7-step video flow), interactive reader, section modals, video player, tutor chat. ar/en i18n with `dir` switching. Design tokens derived from the recordings. Responsive down to tablet portrait. Child-friendly large hit targets.

### Backend
FastAPI service exposing `/v1/*`. Job runner. Document pipeline. Learning content generators. Studio renderer. Tutor. Tenant-scoped data access. OpenAPI docs at `/docs`.

### AI/ML
- Gateway capabilities: `chat`, `chat_stream`, `json` (structured), `embed`, `tts` (+word marks). `vision` is optional, for OCR/page understanding.
- **Versioned prompts** stored in the repo. Structured outputs validated with Pydantic, with a bounded repair-retry.
- Groundedness: every generated item carries `source_refs` (page, bbox). The verifier scores the lesson against its pages (R2-05).
- Eval: AR/EN labelled scenarios for tutor and generation (PDF-05/06).

### Database and storage
- Relational store with SQL migrations. Every row is tenant-scoped (`tenant_id`).
- Full-text index (FTS5) + embeddings for hybrid retrieval.
- File storage for PDFs, page images, crops, audio and video behind one storage module (local disk now, S3 later).

### API and integration
REST `/v1`, JSON, `X-Request-Id` echo, SSE for streams, `GET /v1/jobs/{id}` polling + `/events`. Data contract fields per PDF-13. Signed webhooks are deferred to the hardening phase.

### Authentication and authorization
**[PROPOSED]** API keys per tenant (`Authorization: Bearer <key>`). Only the key's SHA-256 is stored. Every query is filtered by the caller's tenant. OIDC/RBAC/MFA are deferred until there is a user directory to integrate with (PDF-14 lists them "where required").

### Security and privacy
Upload limits (type sniffing, size, page count). Files stored outside the web root with random names. HTML output sanitized (React escapes by default; no `dangerouslySetInnerHTML` on model output). Prompt-injection defence: book text is passed as delimited *data*, never as instructions. Tool/JSON outputs are validated. No raw learner messages in logs. Secrets only via environment. CORS allow-list.

### Performance and scalability
p95 first token ≤3 s on chosen routes (PDF-16). Job steps parallelise per page with bounded concurrency. TTS and generations are content-hash cached. **[PROPOSED]** The single-process worker and SQLite are pilot-scale; upgrade paths to Postgres + pgvector, Redis queue and S3 are documented in §F.

### Testing and deployment
pytest unit and contract tests. API tests with FastAPI TestClient. Live provider tests are opt-in via env. Frontend typecheck and build. Playwright E2E in Phase 8. Dockerfile and runbook in Phase 8. **No deploys without explicit authorization** (PDF-18).

---

## D. Phase-by-phase development roadmap

Phases follow dependency order. Each phase is a **vertical slice** (backend + UI where applicable), per the PDF's "ship small end-to-end vertical slices".

### Phase 0 — Requirements analysis & README
1. **Objective:** understand the recordings and PDF and document the scope.
2. **Features:** none (documentation).
3. **Tasks:** transcribe audio, analyse frames, read the PDF, extract requirements, consolidate, record conflicts and ambiguities, write the roadmap.
4. **Frontend:** —  5. **Backend:** —  6. **AI/ML:** —
7. **Dependencies:** access to the reference files.
8. **Output:** this README (sections A–I, L).
9. **Validation:** every on-screen feature in both recordings maps to a requirement ID.
10. **DoD:** README committed. The user has reviewed the scope interpretation (Q1).

### Phase 1 — Repository audit & foundation
1. **Objective:** a runnable, tested skeleton that every later phase builds on.
2. **Features:** health endpoint, tenant API-key auth, DB migrations, config, frontend shell with AR/EN + RTL/LTR.
3. **Tasks:** audit the repo (§J). `.gitignore`, `.env.example`. FastAPI app factory, settings from env, SQLite connection + numbered SQL migration runner, `tenants` table, bearer-key auth dependency, request-id middleware, CORS. Vite + React + TS shell: i18n dictionary, `dir` switching, design tokens, API client, backend status indicator. pytest harness.
4. **Frontend:** app shell, language toggle, design tokens, API client.
5. **Backend:** `app/main.py`, `config.py`, `db.py`, `auth.py`, `migrations/0001_init.sql`, `GET /v1/health`, `GET /v1/me`, tenant CLI (`python -m app.tenants create <name>`).
6. **AI/ML:** —
7. **Dependencies:** Phase 0.
8. **Output:** `uvicorn` serves `/v1/health`. `npm run dev` shows the bilingual shell connected to the API.
9. **Validation:** pytest (health, auth required, bad key rejected, migrations idempotent, request-id echo). Frontend `npm run build` + typecheck.
10. **DoD:** tests green, README §J/§K updated, commit suggestion provided.

### Phase 2 — Unified AI Gateway (E01 slice)
1. **Objective:** the only path to any model, swappable by configuration.
2. **Features:** chat, streaming, structured JSON output, embeddings. Model registry with capability flags and rate cards. Routing by task alias (`fast`, `smart`, `embed`). Timeouts, bounded retries, simple circuit breaker, policy fallback chain. Per-tenant monthly budget (warn + hard cap). Usage/cost logs with redacted payloads.
3. **Tasks:** `Provider` protocol. **OpenAI-compatible adapter** (covers OpenAI, Ollama, LiteLLM proxy, vLLM) and **AWS Bedrock adapter** (Converse + Titan/Cohere embeddings). `models.yaml` registry. `usage_logs` migration. Endpoints `POST /v1/chat` (SSE when `stream=true`), `POST /v1/embeddings`, `GET /v1/models`, `GET /v1/usage`. Shared contract test suite run against each adapter (stubbed transport + opt-in live). AR/EN mini-eval script.
4. **Frontend:** — (usage view comes with Phase 8 dashboards).
5. **Backend:** `app/gateway/*`, migration `0002_usage.sql`.
6. **AI/ML:** prompt/JSON-schema validation helper with repair retry.
7. **Dependencies:** Phase 1.
8. **Output:** `curl /v1/chat` answers via local Ollama. Switching to OpenAI/Bedrock is an env change.
9. **Validation:** contract tests for 2 text adapters + 1 embedding adapter (PDF-05). Fallback under simulated failure. Budget hard-cap returns 402. Usage rows contain tokens/latency/cost and no payload.
10. **DoD:** PDF-05 acceptance met for the adapters that can run. Live Bedrock is marked *blocked on credentials* if none are provided.

### Phase 3 — Document ingestion & understanding (E03; R1 steps ①–③, R2 steps ①–③)
1. **Objective:** PDF in → identified book with pages, summaries, units and lessons.
2. **Features:** upload + validation, page rendering, text/image blocks with bboxes, OCR fallback hook, per-page summaries, identification, unit/lesson segmentation. Job engine with steps, progress and an event log. Library and engine-replay UI for steps ①–③.
3. **Tasks:** `documents`, `pages`, `blocks`, `units`, `lessons`, `jobs`, `job_events` migrations. Storage module. PyMuPDF extraction (text spans, image rects, printed page labels). Scanned-page detection → vision-LLM OCR when the configured model has `vision`, otherwise flag for review. Prompts: `page_summary`, `identify_book`, `segment_lessons` (uses the TOC page + summaries). Resumable steps. Endpoints `POST /v1/documents`, `GET /v1/documents[/{id}]`, page image route, `GET /v1/jobs/{id}`, `GET /v1/jobs/{id}/events`.
4. **Frontend:** Library (grade → semester → books), upload, **EngineReplay** component (stepper, thumbnail grid, counter, summaries feed, identification card, unit/lesson board), live polling or replay with real duration.
5. **Backend:** `app/documents/*`, `app/jobs.py`, `app/storage.py`.
6. **AI/ML:** summary/identify/segment prompts with schema validation and page citations.
7. **Dependencies:** Phases 1–2.
8. **Output:** uploading the demo textbook reproduces R1/R2 steps ①–③.
9. **Validation:** unit tests on extraction with generated PDFs (AR + EN). Job resume after a forced failure. Tenant isolation on documents. E2E smoke with the master PDF as a real document.
10. **DoD:** the demo book (when provided) segments into units/lessons with page ranges. Replay works.

### Phase 4 — Interactive book (E04; R1 steps ④–⑥ + reader)
1. **Objective:** every page becomes playable sections.
2. **Features:** section segmentation (bbox, type, title, rationale), generation per type (video slides, listen text, dialogue questions, matching game, MCQ quiz with feedback/rationale), schema validation, page/lesson activity counts, learner progress. Reader UI.
3. **Tasks:** `sections` + `progress` migrations. Prompts `segment_page`, `gen_video`, `gen_listen`, `gen_dialogue`, `gen_game`, `gen_quiz` (versioned). Book-image crops per section. Regenerate one section without touching the others. Endpoints for page sections, section content, progress.
4. **Frontend:** replay steps ④–⑥ (section cards, source → result, type counts, Open for kids / Review lesson / From start). **Reader:** spread view, overlays + badges + ✓, header and page indicator, side panel (Hala, lesson stars, Read to me, sections list, Talk to Hala), **modals** for video/listen/dialogue/game/quiz, "I didn't understand", Hala expressions, stars end-card. Original SVG Hala avatar (no copied art).
5. **Backend:** `app/learning/*`.
6. **AI/ML:** section typing heuristics + LLM. Diacritised Arabic output for learners. Answer keys and rationales.
7. **Dependencies:** Phase 3.
8. **Output:** R1 reader flow is playable end to end. Narration uses browser speech until Phase 5.
9. **Validation:** schema tests per generator. A golden page fixture produces ≥1 section per type. Progress → stars logic tests. UI typecheck/build. Manual walkthrough against R1 frames.
10. **DoD:** every R1 reader requirement (R1-11…R1-21) demonstrable.

### Phase 5 — Teacher Hala's voice (TTS with word timings)
1. **Objective:** "each sentence becomes audio, each word has its time" (R2-06), generated on first play and cached (R1-15).
2. **Features:** TTS capability in the gateway with **word marks**. Content-hash audio cache (server) + browser cache. Karaoke highlighting in reader, modals and Read-to-me. Pause / slower / stop.
3. **Tasks:** **AWS Polly adapter** (Arabic neural voice + `SpeechMarkTypes=word`). Fallback chain to an OpenAI-compatible TTS + proportional timing (marked approximation). Browser `speechSynthesis` fallback when no server TTS is configured. `audio_assets` migration. `POST /v1/tts`.
4. **Frontend:** `useNarration` hook (server audio + marks, or browser speech + boundary events), karaoke bar, speed control.
5. **Backend:** `app/gateway/tts_*`, cache.
6. **AI/ML:** sentence splitting with Arabic punctuation. Diacritics preserved.
7. **Dependencies:** Phases 2 and 4.
8. **Output:** Read-to-me and every section narrate with word highlights. A second play hits the cache.
9. **Validation:** cache-hit test, mark/offset alignment test, adapter contract test (stubbed). Live test blocked until AWS credentials exist.
10. **DoD:** R1-14/15 and R2-06 met with a configured provider. The fallback is clearly labelled in the UI.

### Phase 6 — Lesson video studio (E05 slice; R2 steps ④–⑦)
1. **Objective:** lesson → verified script → voice → scenes → MP4.
2. **Features:** lesson writer (key points, lesson words, questions), **verifier score**, scene planner (start / book-image / word / question / summary-end), cost estimate before render, FFmpeg renderer (16:9, 9:16, 1:1), SRT/VTT, project JSON, scene-level status and retry, cancel/resume. Replay steps ④–⑦ and video player.
3. **Tasks:** `videos` + `scenes` migrations. Prompts `write_lesson`, `verify_lesson`, `plan_scenes`. Slide rasteriser (Pillow + HarfBuzz/raqm for Arabic shaping, bundled OFL Arabic font). Per-scene clip render → concat. Captions from word marks. `POST /v1/documents/{id}/lessons/{lid}/video`, scene retry endpoint, file downloads.
4. **Frontend:** replay steps ④–⑦ (written lesson + chips + verifier bar, waveform + sentence counter, scene grid, live scene preview), video player with aspect-ratio downloads. Section-level videos in the reader reuse the scene player.
5. **Backend:** `app/studio/*`.
6. **AI/ML:** verifier prompt (claim-by-claim support check vs pages → score).
7. **Dependencies:** Phases 3, 5 (narration) and 4 (scene player).
8. **Output:** a 30–60 s Arabic lesson video with ≥4 scenes and karaoke captions, in 3 aspect ratios.
9. **Validation:** PDF-12 acceptance: failed scene retried alone (forced failure test), outputs exist with the expected durations (ffprobe), captions parse, verifier score stored.
10. **DoD:** R2-01…R2-09 demonstrable. The bilingual video passes the acceptance checklist.

### Phase 7 — Teacher Hala tutor (E02 text slice)
1. **Objective:** "Talk to Teacher Hala", grounded in the book.
2. **Features:** hybrid retrieval (FTS5 keyword + embedding cosine) scoped to tenant + book, answers with **page citations**, refusal / uncertainty when unsupported, child-appropriate tone and level, re-explanation for "I didn't understand", streaming, session memory (summaries in DB).
3. **Tasks:** `chunks` (+FTS) and `chat_*` migrations. Indexing step added to the Phase 3 pipeline. Tutor prompt (versioned). `POST /v1/tutor/sessions`, `POST /v1/tutor/sessions/{id}/messages` (SSE).
4. **Frontend:** chat drawer from the reader with citations that jump to the page. The "I didn't understand" button opens the tutor pre-filled with section context.
5. **Backend:** `app/tutor/*`.
6. **AI/ML:** retrieval eval (hit@k on labelled questions). Groundedness checks.
7. **Dependencies:** Phases 2–4.
8. **Output:** questions about the book get cited answers. Off-book questions are politely declined.
9. **Validation:** retrieval tests, refusal tests, tenant isolation of retrieval, 50-scenario AR/EN eval harness (PDF-06; content to be teacher-reviewed).
10. **DoD:** citations are correct on the eval set. Tenant isolation is proven by test.

### Phase 8 — Hardening, evaluation & release readiness
1. **Objective:** meet the PDF release gate for a pilot.
2. **Features:** upload hardening (magic bytes, limits, quarantine dir, optional ClamAV hook), prompt-injection test set, signed webhooks for job completion, usage dashboard, educator review/approve flag on generated content, exports (JSON, question-bank CSV, MP3/MP4).
3. **Tasks:** Playwright E2E (upload → replay → reader → quiz → video). Load baseline (first-token latency). Dockerfile(s). Runbook (backup/restore of DB + data dir, rollback). Threat model. Known limitations.
4. **Frontend:** usage view, review/approve toggles, export buttons, a11y pass.
5. **Backend:** webhooks, exports, review state.
6. **AI/ML:** AR/EN eval report, cost report per book/lesson.
7. **Dependencies:** Phases 1–7.
8. **Output:** pilot-ready build plus documentation.
9. **Validation:** full test suite, E2E green, eval and cost reports produced.
10. **DoD:** PDF release gate checklist satisfied, or each gap explicitly listed.

---

## E. Proposed project architecture

### System
```mermaid
flowchart TB
  subgraph Client["React SPA (AR/EN, RTL/LTR)"]
    Lib[Library] --- Rep[Engine replay] --- Rd[Interactive reader] --- Vid[Video player] --- Chat[Hala chat]
  end
  Client -- "REST /v1 + SSE, Bearer key" --> API
  subgraph API["FastAPI service"]
    Auth[Auth + tenant scope + request id]
    Docs[E03 documents]
    Learn[E04 learning content]
    Studio[E05 studio]
    Tutor[E02 tutor]
    Jobs[Job runner + event log]
    GW[E01 gateway: registry, router, budgets, usage]
  end
  Auth --> Docs & Learn & Studio & Tutor
  Docs & Learn & Studio --> Jobs
  Docs & Learn & Studio & Tutor --> GW
  GW --> OAI["OpenAI-compatible (OpenAI / Ollama / LiteLLM)"]
  GW --> BR["AWS Bedrock (chat, embeddings)"]
  GW --> PL["AWS Polly (TTS + word marks)"]
  API --> DB[("SQLite now → PostgreSQL + pgvector")]
  API --> FS[("Local data/ now → S3")]
  Studio --> FF[FFmpeg]
```

### Book pipeline (one job, resumable steps)
```mermaid
flowchart LR
  U[Upload PDF] --> V[validate] --> X[extract pages + blocks + images] --> S[summarise pages] --> I[identify book] --> L[segment units/lessons] --> C[cut pages into sections] --> G[generate activities] --> K[validate + index] --> R[ready: interactive book]
  L -. "per lesson, on request" .-> W[write lesson] --> VF[verify vs pages] --> T[voice: TTS + word marks] --> SC[plan scenes] --> RN[render scenes → MP4/SRT/VTT]
```
Every step writes `job_events` rows (`step`, `kind`, `payload`, `ts`). The UI either **streams them live** or **replays** them with the real elapsed time ("actually took N minutes").

### Backend modules
| Module | Responsibility | Talks to |
|---|---|---|
| `app/main.py` | app factory, routers, middleware | all |
| `app/auth.py` | bearer key → tenant | db |
| `app/db.py` | connection, migrations, tenant-scoped helpers | SQLite |
| `app/gateway/` | provider adapters, registry, routing, budgets, usage logs | providers |
| `app/documents/` | ingest, extract, summarise, identify, segment | gateway, storage |
| `app/learning/` | section cut/typing, activity generators, progress | gateway |
| `app/studio/` | lesson writer, verifier, scenes, render | gateway, ffmpeg |
| `app/tutor/` | retrieval, chat | gateway, db |
| `app/jobs.py` | step runner, events, resume | db |

### AI provider integration
- Business code calls `gateway.chat(task="smart", messages=..., schema=...)`, never a vendor SDK.
- `models.yaml` maps task aliases → an ordered list of `(provider, model)` with capability flags and rate cards. Fallback walks the list on retryable errors or an open circuit.
- Adapters: `openai_compat` (HTTP via httpx) and `bedrock` (boto3 Converse). TTS: `polly`. A capability the adapter lacks raises `CapabilityNotSupported` instead of degrading silently.

### Data model (target; tables are added phase by phase)
```mermaid
erDiagram
  tenants ||--o{ documents : owns
  documents ||--o{ pages : has
  pages ||--o{ blocks : has
  documents ||--o{ units : has
  units ||--o{ lessons : has
  pages ||--o{ sections : has
  lessons ||--o{ sections : groups
  lessons ||--o{ videos : has
  videos ||--o{ scenes : has
  documents ||--o{ jobs : runs
  jobs ||--o{ job_events : logs
  tenants ||--o{ usage_logs : meters
  tenants ||--o{ audio_assets : caches
  documents ||--o{ chunks : indexes
  tenants ||--o{ chat_sessions : has
  chat_sessions ||--o{ chat_messages : has
  tenants ||--o{ progress : tracks
```
Every table carries `tenant_id`. JSON columns hold generated content (`content_json`) plus `source_refs`, `prompt_version` and `model_id` (provenance, PDF-10/15).

### API surface (v1)
| Method & path | Phase | Purpose |
|---|---|---|
| `GET /v1/health` | 1 | liveness (no auth) |
| `GET /v1/me` | 1 | caller's tenant |
| `POST /v1/chat` | 2 | gateway chat, `stream=true` → SSE |
| `POST /v1/embeddings` | 2 | embeddings |
| `GET /v1/models` · `GET /v1/usage` | 2 | registry · metering |
| `POST /v1/documents` · `GET /v1/documents[/{id}]` | 3 | upload / list / detail (pages, units, lessons) |
| `GET /v1/documents/{id}/pages/{n}/image` | 3 | page raster |
| `GET /v1/jobs/{id}` · `GET /v1/jobs/{id}/events` | 3 | status · replay log |
| `GET /v1/documents/{id}/pages/{n}/sections` · `POST .../sections/{sid}/regenerate` | 4 | sections + content |
| `GET/PUT /v1/progress` | 4 | learner progress |
| `POST /v1/tts` | 5 | narration + word marks (cached) |
| `POST /v1/documents/{id}/lessons/{lid}/video` · `POST /v1/videos/{vid}/scenes/{n}/retry` | 6 | lesson video |
| `POST /v1/tutor/sessions` · `POST /v1/tutor/sessions/{id}/messages` | 7 | Hala chat |

### External services
| Service | Use | Needs |
|---|---|---|
| Ollama (local) | dev LLM + embeddings via the OpenAI-compatible API | installed locally ✓ |
| OpenAI / any OpenAI-compatible endpoint | chat, embeddings, TTS | API key |
| AWS Bedrock | chat (Nova/Claude…), embeddings (Titan/Cohere) | AWS credentials + model access |
| AWS Polly | Arabic neural TTS with word speech marks | AWS credentials |
| Wikimedia Commons API (optional) | public-domain images for video slides, with attribution | none (public), licence stored |

---

## F. Technology stack

| Layer | Choice | Source / rationale |
|---|---|---|
| Backend | **Python 3.11+ · FastAPI · Uvicorn** | [PDF] "AI orchestration: Python/FastAPI" |
| PDF processing | **PyMuPDF** | text spans, image rects, rasterising, page labels |
| HTTP to providers | **httpx** | already a FastAPI test dependency |
| AWS | **boto3** (Bedrock, Polly) | [PDF] AWS Bedrock as primary cloud |
| DB | **SQLite (stdlib `sqlite3`) + SQL migrations** | **[PROPOSED]** no Postgres or Docker on the dev machine. SQL is kept Postgres-portable. Upgrade to **PostgreSQL + pgvector** ([PDF]) before multi-instance deploy |
| Search | SQLite **FTS5** + numpy cosine over stored embeddings | **[PROPOSED]** brute-force vectors are fine per book. pgvector later |
| Jobs | in-process worker thread, state in DB | **[PROPOSED]** Redis/queue + dead-letter ([PDF]) when running >1 instance |
| Files | local `data/` via `app/storage.py` | **[PROPOSED]** S3 ([PDF]) behind the same interface |
| Video | **FFmpeg** + **Pillow** (raqm/HarfBuzz for Arabic shaping) | [PDF] "FFmpeg-based composition workers" |
| Frontend | **React 19 + TypeScript + Vite 8** | [PDF] proposes Next.js/React. **[PROPOSED]** Vite: the app is a client-rendered SPA with no SSR/SEO need. Next.js remains an option if marketing pages are added |
| Styling | plain CSS with design tokens | **[PROPOSED]** instead of Tailwind ([PDF]): fewer dependencies, and logical properties give RTL/LTR for free |
| Tests | **pytest**, FastAPI TestClient · `tsc` + `vite build` · Playwright (Phase 8) | [PDF] release gate |
| Local models | Ollama (`qwen3:8b`, `qwen2.5:3b`, `ALLaM-7B` Arabic) | already installed on the dev machine |

---

## G. Repository structure

Target layout. Folders are created in the phase that needs them; there are no empty scaffolds.
```
.
├── README.md
├── .env.example                # all configuration keys, no secrets
├── .gitignore
├── backend/
│   ├── requirements.txt
│   ├── models.yaml             # (P2) model registry: aliases, capabilities, rate cards
│   ├── migrations/             # 0001_init.sql, 0002_usage.sql, ...
│   ├── prompts/                # (P3+) versioned prompt templates
│   ├── app/
│   │   ├── main.py  config.py  db.py  auth.py  tenants.py
│   │   ├── jobs.py  storage.py # (P3)
│   │   ├── gateway/            # (P2) E01
│   │   ├── documents/          # (P3) E03
│   │   ├── learning/           # (P4) E04
│   │   ├── studio/             # (P6) E05
│   │   └── tutor/              # (P7) E02
│   └── tests/
├── frontend/
│   ├── package.json  vite.config.ts  tsconfig.json  index.html
│   └── src/
│       ├── main.tsx  App.tsx  api.ts  i18n.ts  tokens.css
│       ├── pages/              # Library, Upload, Replay, Reader, Video
│       └── components/         # Hala, Stepper, SectionModal, Quiz, MatchGame, Karaoke...
└── data/                       # runtime files + SQLite DB (git-ignored)
```

---

## H. Testing strategy

| Level | What | Tooling | When |
|---|---|---|---|
| Unit | pure logic: migrations, auth, routing/fallback, budget math, PDF extraction, schema validators, progress → stars, caption timing | pytest | every phase |
| Contract | one suite every provider adapter must pass (chat, stream, json, embed, errors → typed exceptions) using stubbed transports. **Live** runs opt-in via `LIVE_PROVIDERS=ollama,bedrock` | pytest | P2, P5 |
| API / integration | endpoints through TestClient with a temp DB and data dir. Tenant isolation (tenant A cannot read B). Job resume after an injected failure | pytest | P1+ |
| AI evaluation | AR/EN labelled sets: groundedness of summaries/lessons (verifier), quiz answer-key correctness, tutor citations and refusals (50 scenarios, teacher-reviewed), retrieval hit@k | `backend/evals/` scripts → JSON report | P3–P7 |
| Frontend | typecheck + production build. Component logic (quiz/game state) | `tsc`, `vite build` | P1+ |
| End-to-end | upload → replay → reader → quiz → video, AR and EN, RTL snapshot | Playwright | P8 |
| Performance | first-token latency p95, pages/minute, render seconds per video second | scripts + usage logs | P2, P8 |
| Media | ffprobe duration/aspect assertions, SRT/VTT parse | pytest | P6 |

Run: `cd backend && .venv/Scripts/python -m pytest` (Windows) or `.venv/bin/python -m pytest`.

---

## I. Progress tracker

A box is ticked only after the phase is **implemented, run and validated**.

- [x] **Phase 0 — Requirements analysis & README**
  - [x] Verify reference files · [x] Transcribe + frame-analyse Recording 1 · [x] Recording 2 · [x] Read the PDF (18 pp.)
  - [x] Requirements by source · [x] Conflicts & ambiguities · [x] Roadmap, architecture, stack, testing
- [x] **Phase 1 — Repository audit & foundation**
  - [x] Audit (§J) · [x] `.gitignore`, `.env.example`
  - [x] FastAPI app, settings, request-id, CORS · [x] SQLite + migrations · [x] Tenant API keys + CLI
  - [x] Frontend shell: Vite/React/TS, i18n AR/EN, RTL/LTR, tokens, API status
  - [x] Tests green · [x] Frontend builds
- [ ] **Phase 2 — Unified AI Gateway**
  - [ ] Provider protocol + OpenAI-compatible adapter · [ ] Bedrock adapter · [ ] Registry (`models.yaml`)
  - [ ] Streaming SSE · [ ] Structured JSON + repair · [ ] Embeddings
  - [ ] Timeouts / retries / circuit breaker / fallback · [ ] Budgets · [ ] Usage + cost logs (redacted)
  - [ ] Contract tests (2 text + 1 embed) · [ ] AR/EN mini-eval
- [ ] **Phase 3 — Document ingestion & understanding**
  - [ ] Upload + validation · [ ] Extraction (text/images/bbox/labels) · [ ] OCR fallback hook
  - [ ] Page summaries · [ ] Identification · [ ] Units/lessons · [ ] Job runner + events + resume
  - [ ] Library UI · [ ] Upload UI · [ ] Replay steps ①–③
- [ ] **Phase 4 — Interactive book**
  - [ ] Section cut + typing · [ ] Generators ×5 + schemas · [ ] Crops · [ ] Section regenerate · [ ] Progress API
  - [ ] Replay steps ④–⑥ · [ ] Reader spread + overlays · [ ] Side panel · [ ] Modals ×5 · [ ] Stars · [ ] Hala avatar
- [ ] **Phase 5 — Hala's voice**
  - [ ] TTS capability + Polly adapter · [ ] Fallback + browser speech · [ ] Audio cache · [ ] Karaoke + speed controls
- [ ] **Phase 6 — Lesson video studio**
  - [ ] Lesson writer · [ ] Verifier score · [ ] Scene planner · [ ] Cost estimate
  - [ ] Renderer 16:9/9:16/1:1 · [ ] SRT/VTT + project JSON · [ ] Scene retry / cancel / resume
  - [ ] Replay steps ④–⑦ · [ ] Video player
- [ ] **Phase 7 — Teacher Hala tutor**
  - [ ] Chunking + FTS + embeddings · [ ] Hybrid retrieval · [ ] Cited answers + refusal · [ ] Chat UI · [ ] Eval harness
- [ ] **Phase 8 — Hardening & release readiness**
  - [ ] Upload hardening · [ ] Prompt-injection tests · [ ] Webhooks · [ ] Review/approve · [ ] Exports
  - [ ] Playwright E2E · [ ] Perf baseline · [ ] Docker + runbook · [ ] Eval & cost reports

### Suggested commits per phase
| Phase | Commit message |
|---|---|
| 0 | `docs: add requirements analysis and phased roadmap (Phase 0)` |
| 1 | `chore: scaffold FastAPI backend, SQLite migrations, tenant auth and bilingual React shell (Phase 1)` |
| 2 | `feat(gateway): unified AI gateway with adapters, routing, budgets and usage logs (Phase 2)` |
| 3 | `feat(documents): PDF ingestion, understanding, lesson segmentation and replay UI (Phase 3)` |
| 4 | `feat(learning): section generation and interactive book reader (Phase 4)` |
| 5 | `feat(voice): word-timed TTS with caching and karaoke narration (Phase 5)` |
| 6 | `feat(studio): lesson writer, verifier and FFmpeg lesson video renderer (Phase 6)` |
| 7 | `feat(tutor): grounded Teacher Hala chat with citations (Phase 7)` |
| 8 | `chore: hardening, E2E tests, evals and deployment docs (Phase 8)` |

---

## J. Repository audit (Phase 1)

Audited **2026-12-28**, before any code was written.

| Area | Finding |
|---|---|
| Git | Repository initialised on `main`, **no commits**, no remote configured |
| Files | Only the three reference files: `Recording 1.mp4` (15.7 MB, 1366×768, 4:00), `Recording 2.mp4` (9.4 MB, 1280×720, 2:41), `Grids_AI_Engine_Master_Requirements_AR_EN.pdf` (18 pp., marked **INTERNAL**) |
| Code, endpoints, schemas, migrations, UI, auth, env vars, dependencies | **None.** Nothing to reuse, nothing to preserve. Everything is built from scratch |
| Bugs / inconsistencies | None in the repo (it is empty). Source conflicts are listed in §B.4 |

**Development machine (relevant to what can run now):**

| Tool | State |
|---|---|
| Python 3.13.5, `uv` 0.11 | ✓ (backend venv is created with `uv`) |
| Node 22.17, npm 11.7 | ✓ |
| FFmpeg 9.1 (full build) | ✓ (video rendering) |
| Ollama with `qwen3:8b`, `qwen2.5:3b`, `ALLaM-7B-Instruct` (Arabic) | ✓ a **real, credential-free LLM path** for development |
| GPU | NVIDIA RTX 3050 6 GB |
| Docker, PostgreSQL | ✗ not installed → SQLite + local storage (see §F) |
| Cloud AI credentials (OpenAI, AWS, Gemini…) | ✗ none in the environment → Bedrock / Polly / OpenAI adapters cannot be live-tested yet |
| Local Arabic TTS voice | ✗ (Windows has English voices only) → Arabic narration needs a cloud TTS (Polly). The browser `speechSynthesis` fallback depends on the viewer's OS voices |

**Gap vs target:** 100%. Phase 1 builds the foundation.

**Repository hygiene decision:** the reference PDF is marked *INTERNAL* and the recordings show a copyrighted textbook. All three are listed in `.gitignore` so they are **not pushed by accident**. Remove those lines if they should be versioned (for example in a private repo).

---

## K. Setup, running and API usage

### Prerequisites
Python ≥3.11, Node ≥20, FFmpeg on PATH (Phase 6), optionally Ollama for a local LLM.

### Backend
```bash
cd backend
uv venv .venv                                  # or: python -m venv .venv
uv pip install -r requirements.txt --python .venv   # or: .venv/bin/pip install -r requirements.txt
cp ../.env.example ../.env                     # then edit as needed
.venv/Scripts/python -m app.tenants create demo   # Windows; prints an API key once (store it)
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
```
OpenAPI docs: <http://localhost:8000/docs>.

### Frontend
```bash
cd frontend
npm install
npm run dev            # http://localhost:5173 (proxies /v1 to :8000)
```
Paste the tenant API key into the key field in the header. It is stored in `localStorage` for development only.

### Tests
```bash
cd backend && .venv/Scripts/python -m pytest -q
cd frontend && npm run build
```

### API examples
```bash
curl http://localhost:8000/v1/health
# {"status":"ok","version":"0.1.0","db":"ok"}

curl -H "Authorization: Bearer $GRIDS_KEY" http://localhost:8000/v1/me
# {"tenant_id":"...","name":"demo"}
```
Every response echoes `X-Request-Id`. Send your own to correlate logs.

### Configuration
All keys are documented in [.env.example](.env.example). Secrets are never committed.

---

## L. Known limitations and open questions

### Open questions (non-blocking; defaults chosen)
| # | Question | Default taken |
|---|---|---|
| Q1 | The recordings contain **no spoken instructions**; scope was inferred from the demonstrated product. Is "rebuild the demonstrated engine (interactive book + lesson video + Hala tutor) on the E01 gateway" the intended scope? | Yes, as documented in §B and §D |
| Q2 | Can you provide the **demo textbook PDF** (*العلوم والحياة – الصف الثامن – الجزء الأول*) and confirm its usage rights? | Tests use generated PDFs and the master PDF until then |
| Q3 | Which **cloud credentials** will be available (AWS Bedrock/Polly, OpenAI, Gemini)? | Local Ollama for development. Cloud adapters are built and contract-tested with stubs |
| Q4 | Hala's voice: is a specific voice required? | AWS Polly Arabic neural voice (supports word speech marks) |
| Q5 | Is the engine replay a learner-facing showcase or an admin/teacher tool? | Teacher/admin view, reachable from the book card. The kids' reader is separate |
| Q6 | The grade picker before "Grade 8 · choose semester" is not shown | Grades 1–12 list, filtered to grades that have books |

### Current limitations
- Cloud adapters (Bedrock, Polly, OpenAI) cannot be verified live without credentials.
- SQLite, the in-process worker and local storage are pilot-scale (upgrade path in §F).
- The Teacher Hala avatar will be an **original** illustration. The character art from the recordings is not reused.
