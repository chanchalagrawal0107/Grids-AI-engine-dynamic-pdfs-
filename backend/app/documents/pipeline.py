"""The ingest job: open -> read -> identify -> segment -> index -> cut -> create.

Every step is idempotent (retry = resume), and a step that skips finished work re-emits its events from stored
data, so every job's event log fully describes the book (the replay UI depends on it)."""
import json
import uuid

import pymupdf

from ..auth import TENANT_COLUMNS
from ..gateway.api import policy_of
from ..gateway.schemas import EmbedRequest, ErrorCategory as C, GatewayError, GenerateRequest
from ..jobs import JobContext, JobFailed
from ..learning import steps as L
from ..text import article_heading, script_lang, search_norm
from . import understand as U
from .extract import extract_document

INGEST_STEPS = ["open", "read", "identify", "segment", "index", "cut", "create"]
THUMB_W, PAGE_W = 160, 1000
CHUNK_CHARS = 700
# Provider-level failures stop the job (it can be retried); anything else degrades one page/step gracefully.
FATAL = {C.provider_unavailable, C.unsupported_capability, C.forbidden, C.provider_auth, C.model_not_found, C.budget_exceeded}


def _is_fatal(e: GatewayError) -> bool:
    """Fatal only if no model could be reached at all (routing failed, or every attempt was a provider-level failure)."""
    return e.category in FATAL and all(a.status in FATAL for a in e.attempts)


def _fatal(e: GatewayError) -> JobFailed:
    return JobFailed(f"AI provider problem ({e.category.value}): {e.message}")


def make_ingest_handler(state):
    gateway, storage = state.gateway, state.storage

    def handler(ctx: JobContext) -> None:
        conn = ctx.conn()
        try:
            doc = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (ctx.document_id, ctx.tenant_id)).fetchone()
            tenant = conn.execute(f"SELECT {TENANT_COLUMNS} FROM tenants WHERE id = ?", (ctx.tenant_id,)).fetchone()
            if doc is None or tenant is None:
                raise JobFailed("Document no longer exists")
            policy = policy_of(tenant)
            src = storage.source_pdf(ctx.tenant_id, ctx.document_id)

            def ask(messages, lang, schema, tag, max_tokens):
                req = GenerateRequest(messages=messages, language=lang, temperature=0.2, max_tokens=max_tokens)
                res = gateway.generate(req, policy, f"job:{ctx.id}:{tag}", schema_model=schema)
                meta = {"source": "llm", "model": res.model, "prompt_version": U.PROMPT_VERSION, "request_id": res.request_id, "duration_ms": res.duration_ms}
                return schema.model_validate(res.data), meta

            def embed(texts, pin):
                return gateway.embed(EmbedRequest(input=texts), policy, f"job:{ctx.id}:embed", pin=pin)

            with ctx.step("open"):
                _open(ctx, conn, doc, src, storage)
            with ctx.step("read"):
                _read(ctx, conn, doc, ask)
            with ctx.step("identify"):
                _identify(ctx, conn, doc, ask)
            with ctx.step("segment"):
                _segment(ctx, conn, doc, ask)
            with ctx.step("index"):
                _index(ctx, conn, doc, embed)
            outputs = json.loads(doc["options"]).get("outputs", ["activities"])
            with ctx.step("cut"):
                if "activities" in outputs or conn.execute("SELECT 1 FROM sections WHERE document_id = ?", (doc["id"],)).fetchone():
                    L.cut(ctx, conn, doc, src, storage)
                else:
                    ctx.emit("step_skipped", {"reason": "not selected"})
            with ctx.step("create"):
                if "activities" in outputs or conn.execute("SELECT 1 FROM sections WHERE document_id = ?", (doc["id"],)).fetchone():
                    L.create(ctx, conn, doc, ask, _is_fatal, _fatal)
                else:
                    ctx.emit("step_skipped", {"reason": "not selected"})

            flagged = conn.execute("SELECT COUNT(*) FROM pages WHERE document_id = ? AND flags != '[]'", (doc["id"],)).fetchone()[0]
            status = "needs_review" if flagged else "ready"
            with conn:
                conn.execute("UPDATE documents SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, doc["id"]))
            ctx.emit("document_ready", {"status": status, "flagged_pages": flagged}, step="create")
            queued = queue_outputs(state, conn, doc, outputs)
            if queued:
                ctx.emit("outputs_queued", {"outputs": queued}, step="create")
        except Exception:
            with conn:
                conn.execute("UPDATE documents SET status = 'failed', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (ctx.document_id,))
            raise
        finally:
            conn.close()

    return handler


def queue_outputs(state, conn, doc, outputs: list[str]) -> list[str]:
    """Queue the outputs chosen at upload once the document is understood. Idempotent: existing items are not redone."""
    from ..studio.pipeline import ensure_media

    queued = []
    if "knowledge" in outputs and not conn.execute("SELECT 1 FROM jobs WHERE document_id = ? AND kind = 'knowledge'", (doc["id"],)).fetchone():
        state.jobs.submit(state.jobs.create(conn, doc["tenant_id"], "knowledge", doc["id"]))
        queued.append("knowledge")
    targets = []
    if "book_video" in outputs:
        targets.append(("book_video", None, (1, doc["page_count"])))
    if "dialogues" in outputs:
        targets.append(("dialogue", None, (1, doc["page_count"])))
        targets += [("dialogue", u["id"], (u["start_page"], u["end_page"])) for u in conn.execute("SELECT * FROM units WHERE document_id = ? ORDER BY ord", (doc["id"],))]
    if "lesson_videos" in outputs:
        targets += [("lesson_video", l["id"], (l["start_page"], l["end_page"])) for l in conn.execute("SELECT * FROM lessons WHERE document_id = ? ORDER BY start_page", (doc["id"],))]
    for kind, scope_id, rng in targets:
        ensure_media(state, conn, doc["tenant_id"], doc["id"], kind, scope_id, rng)
    queued += sorted({o for o in outputs if o in ("book_video", "dialogues", "lesson_videos")})
    return queued


# ----------------------------------------------------------------------------- steps


def _open(ctx, conn, doc, src, storage) -> None:
    ctx.emit("pages_total", {"count": doc["page_count"]})
    stored = conn.execute("SELECT COUNT(*) FROM pages WHERE document_id = ?", (doc["id"],)).fetchone()[0]
    if stored == doc["page_count"]:
        ctx.emit("step_skipped", {"reason": "already extracted"})
        for p in conn.execute("SELECT page_no, label, lang, flags, (SELECT COUNT(*) FROM blocks b WHERE b.document_id = pages.document_id AND b.page_no = pages.page_no) AS n "
                              "FROM pages WHERE document_id = ? ORDER BY page_no", (doc["id"],)):
            ctx.emit("page_opened", {"page": p["page_no"], "label": p["label"], "blocks": p["n"], "lang": p["lang"], "flags": json.loads(p["flags"])})
        return
    pages = extract_document(str(src))
    pdf = pymupdf.open(str(src))
    try:
        with conn:
            conn.execute("DELETE FROM pages WHERE document_id = ?", (doc["id"],))
            conn.execute("DELETE FROM blocks WHERE document_id = ?", (doc["id"],))
            for p in pages:
                conn.execute(
                    "INSERT INTO pages (document_id, page_no, tenant_id, label, width, height, lang, is_scanned, quality, flags, text) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (doc["id"], p.page_no, doc["tenant_id"], p.label, p.width, p.height, p.lang, int(p.is_scanned), p.quality, json.dumps(p.flags), p.text),
                )
                conn.executemany(
                    "INSERT INTO blocks (document_id, tenant_id, page_no, ord, kind, level, lang, text, bbox, meta) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(doc["id"], doc["tenant_id"], p.page_no, i, b.kind, b.level, b.lang, b.text, json.dumps([round(v, 2) for v in b.bbox]), json.dumps(b.meta, ensure_ascii=False))
                     for i, b in enumerate(p.blocks)],
                )
        for p in pages:
            page = pdf[p.page_no - 1]
            for size, width in (("thumb", THUMB_W), ("page", PAGE_W)):
                out = storage.page_image(doc["tenant_id"], doc["id"], p.page_no, size)
                out.parent.mkdir(parents=True, exist_ok=True)
                zoom = width / page.rect.width
                page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(str(out))
            ctx.emit("page_opened", {"page": p.page_no, "label": p.label, "blocks": len(p.blocks), "lang": p.lang, "flags": p.flags})
    finally:
        pdf.close()


def _read(ctx, conn, doc, ask) -> None:
    for p in conn.execute("SELECT page_no, label, lang, summary, page_type, summary_meta FROM pages WHERE document_id = ? AND summary_meta IS NOT NULL ORDER BY page_no", (doc["id"],)):
        meta = json.loads(p["summary_meta"])
        if p["summary"]:
            ctx.emit("page_read", {"page": p["page_no"], "label": p["label"], "summary": p["summary"], "page_type": p["page_type"], "lang": p["lang"]})
        else:
            ctx.emit("page_flagged", {"page": p["page_no"], "label": p["label"], "reason": meta.get("skipped") or "summary_failed"})
    todo = conn.execute("SELECT page_no, label, lang, text, is_scanned, flags FROM pages WHERE document_id = ? AND summary_meta IS NULL ORDER BY page_no", (doc["id"],)).fetchall()
    for p in todo:
        flags = json.loads(p["flags"])
        if p["is_scanned"] or not p["text"].strip():
            reason = "scanned_no_text_layer" if p["is_scanned"] else "no_text"
            with conn:
                conn.execute("UPDATE pages SET page_type = 'other', summary_meta = ? WHERE document_id = ? AND page_no = ?",
                             (json.dumps({"skipped": reason}), doc["id"], p["page_no"]))
            ctx.emit("page_flagged", {"page": p["page_no"], "label": p["label"], "reason": reason})
            continue
        try:
            s, meta = ask(U.page_summary_messages(p["text"], p["label"], p["lang"]), p["lang"] or "en", U.PageSummary, f"read:p{p['page_no']}", 300)
        except GatewayError as e:
            if _is_fatal(e):
                raise _fatal(e)
            flags = sorted(set(flags) | {"summary_failed"})
            with conn:
                conn.execute("UPDATE pages SET flags = ?, summary_meta = ? WHERE document_id = ? AND page_no = ?",
                             (json.dumps(flags), json.dumps({"error": e.category.value}), doc["id"], p["page_no"]))
            ctx.emit("page_flagged", {"page": p["page_no"], "label": p["label"], "reason": "summary_failed"})
            continue
        with conn:
            conn.execute("UPDATE pages SET summary = ?, page_type = ?, summary_meta = ? WHERE document_id = ? AND page_no = ?",
                         (s.summary, s.page_type, json.dumps(meta), doc["id"], p["page_no"]))
        ctx.emit("page_read", {"page": p["page_no"], "label": p["label"], "summary": s.summary, "page_type": s.page_type, "lang": p["lang"]})


def _identify(ctx, conn, doc, ask) -> None:
    done = conn.execute("SELECT * FROM documents WHERE id = ?", (doc["id"],)).fetchone()
    if done["identity_meta"]:
        ctx.emit("identified", {"title": done["title"], "title_alt": done["title_alt"], "subject_en": done["subject_en"], "subject_ar": done["subject_ar"],
                                "grade": done["grade"], "part": done["part"], "languages": json.loads(done["languages"] or "[]"),
                                "source": json.loads(done["identity_meta"]).get("source"), "skipped": True})
        return
    pages = conn.execute("SELECT page_no, text, lang FROM pages WHERE document_id = ? ORDER BY page_no", (doc["id"],)).fetchall()
    front = "\n\n".join(p["text"] for p in pages[:3])
    found_langs = sorted({p["lang"] for p in pages if p["lang"]})
    pdf_meta = json.loads(doc["pdf_meta"] or "{}")
    first_heading = conn.execute("SELECT text FROM blocks WHERE document_id = ? AND kind = 'heading' ORDER BY page_no, ord LIMIT 1", (doc["id"],)).fetchone()
    try:
        ident, meta = ask(U.identify_messages(front, pdf_meta), script_lang(front) or "en", U.BookIdentity, "identify", 400)
    except GatewayError as e:
        if _is_fatal(e):
            raise _fatal(e)
        ident, meta = U.heuristic_identity(front, pdf_meta, first_heading[0] if first_heading else None, found_langs), {"source": "heuristic", "llm_error": e.category.value}
    # Printed evidence beats the model: grade/part parsed from the front pages fill gaps and override conflicts.
    printed = U.heuristic_identity(front, pdf_meta, None, found_langs)
    for field in ("grade", "part"):
        value = getattr(printed, field)
        if value is not None and getattr(ident, field) != value:
            meta.setdefault("from_printed_text", []).append(field)
            setattr(ident, field, value)
    languages = sorted(set(ident.languages) | set(found_langs))  # what the pages actually contain wins
    with conn:
        conn.execute(
            "UPDATE documents SET title=?, title_alt=?, subject_en=?, subject_ar=?, grade=?, part=?, languages=?, identity_meta=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (ident.title, ident.title_alt, ident.subject_en, ident.subject_ar, ident.grade, ident.part, json.dumps(languages), json.dumps(meta), doc["id"]),
        )
    ctx.emit("identified", {**ident.model_dump(), "languages": languages, "source": meta["source"]})


def _headings(conn, document_id: str) -> list[U.Heading]:
    rows = conn.execute(
        "SELECT b.page_no, p.label, b.level, b.text FROM blocks b JOIN pages p ON p.document_id = b.document_id AND p.page_no = b.page_no "
        "WHERE b.document_id = ? AND b.kind = 'heading' AND b.level <= 2 ORDER BY b.page_no, b.ord", (document_id,)).fetchall()
    return [U.Heading(r[0], r[1], r[2], r[3]) for r in rows]


def _segment(ctx, conn, doc, ask) -> None:
    done = conn.execute("SELECT outline_meta FROM documents WHERE id = ?", (doc["id"],)).fetchone()[0]
    stored = conn.execute("SELECT * FROM units WHERE document_id = ? ORDER BY ord", (doc["id"],)).fetchall()
    if done and stored:
        lessons = conn.execute("SELECT * FROM lessons WHERE document_id = ? ORDER BY ord", (doc["id"],)).fetchall()
        units = [{"title": u["title"], "start_page": u["start_page"], "end_page": u["end_page"],
                  "lessons": [{"id": l["id"], "title": l["title"], "start_page": l["start_page"], "end_page": l["end_page"]} for l in lessons if l["unit_id"] == u["id"]]}
                 for u in stored]
        meta = json.loads(done)
        ctx.emit("segmented", {"units": units, "source": meta.get("source"), "rejected_reason": meta.get("rejected_reason"), "lessons": len(lessons), "skipped": True})
        return
    headings = _headings(conn, doc["id"])
    toc = conn.execute("SELECT text FROM pages WHERE document_id = ? AND (page_type = 'contents' OR text LIKE 'Contents%' OR text LIKE '%المحتويات%') ORDER BY page_no LIMIT 1", (doc["id"],)).fetchone()
    meta: dict = {}
    outline = None
    try:
        outline, meta = ask(U.outline_messages(headings, toc[0] if toc else "", doc["page_count"]), None, U.Outline, "segment", 1500)
        reason = U.ground_outline(outline, headings)
        if reason:
            meta, outline = {**meta, "rejected_reason": reason}, None
    except GatewayError as e:
        if _is_fatal(e):
            raise _fatal(e)
        meta = {"llm_error": e.category.value}
    if outline is None:
        outline = U.heuristic_outline(headings)
        meta = {**meta, "source": "heuristic"}
    if outline is None:  # no usable structure at all: one unit, one lesson, flagged for review
        outline = U.Outline(units=[U.OutlineUnit(title=doc["title"] or doc["filename"], start_page=1, lessons=[U.OutlineLesson(title=doc["title"] or doc["filename"], start_page=1)])])
        meta = {**meta, "source": "fallback_single_unit"}

    page_types = {r[0]: r[1] for r in conn.execute("SELECT page_no, page_type FROM pages WHERE document_id = ?", (doc["id"],)) if r[1]}
    units = U.resolve_ranges(U.promote_chapters(outline), headings, doc["page_count"], page_types)
    with conn:
        conn.execute("DELETE FROM units WHERE document_id = ?", (doc["id"],))  # lessons cascade
        for ui, u in enumerate(units):
            uid = str(uuid.uuid4())
            conn.execute("INSERT INTO units (id, document_id, tenant_id, ord, title, start_page, end_page) VALUES (?,?,?,?,?,?,?)",
                         (uid, doc["id"], doc["tenant_id"], ui, u["title"], u["start_page"], u["end_page"]))
            for li, l in enumerate(u["lessons"]):
                l["id"] = str(uuid.uuid4())
                conn.execute("INSERT INTO lessons (id, unit_id, document_id, tenant_id, ord, title, start_page, end_page) VALUES (?,?,?,?,?,?,?,?)",
                             (l["id"], uid, doc["id"], doc["tenant_id"], li, l["title"], l["start_page"], l["end_page"]))
        conn.execute("UPDATE documents SET outline_meta = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (json.dumps(meta, ensure_ascii=False), doc["id"]))
    ctx.emit("segmented", {"units": units, "source": meta["source"], "rejected_reason": meta.get("rejected_reason"),
                           "lessons": sum(len(u["lessons"]) for u in units)})


def _index(ctx, conn, doc, embed=None) -> None:
    """Chunks + FTS (once), then dense vectors for chunks that lack them (tutor retrieval)."""
    existing = conn.execute("SELECT COUNT(*) FROM chunks WHERE document_id = ?", (doc["id"],)).fetchone()[0]
    if existing:
        ctx.emit("indexed", {"chunks": existing, "skipped": True})
    else:
        _build_chunks(ctx, conn, doc)
    if embed is not None:
        _embed_chunks(ctx, conn, doc, embed)


def _embed_chunks(ctx, conn, doc, embed) -> None:
    from ..tutor.retrieval import doc_embed_model, to_blob

    todo = conn.execute("SELECT id, heading, text FROM chunks WHERE document_id = ? AND embedding IS NULL ORDER BY id", (doc["id"],)).fetchall()
    if not todo:
        return
    try:  # keep one model per book: queries must be embedded with the same model as the index
        res = embed([f"{r['heading']}\n{r['text']}".strip()[:4000] for r in todo], doc_embed_model(conn, doc["id"]))
    except GatewayError as e:  # vectors are an enhancement: keyword search still works without them
        ctx.emit("vectors_skipped", {"reason": e.category.value})
        return
    with conn:
        conn.executemany("UPDATE chunks SET embedding = ?, embed_model = ? WHERE id = ?", [(to_blob(v), res.model, r["id"]) for v, r in zip(res.vectors, todo)])
    ctx.emit("vectors_indexed", {"chunks": len(todo), "model": res.model, "dims": res.dims})


def _build_chunks(ctx, conn, doc) -> None:
    lessons = conn.execute("SELECT id, title, start_page, end_page FROM lessons WHERE document_id = ? ORDER BY start_page", (doc["id"],)).fetchall()
    lesson_of = lambda n: next((l for l in lessons if l["start_page"] <= n <= l["end_page"]), None)  # noqa: E731
    rows = conn.execute("SELECT page_no, kind, level, text, bbox, meta FROM blocks WHERE document_id = ? ORDER BY page_no, ord", (doc["id"],)).fetchall()
    chunks: list[tuple] = []
    buf: list[str] = []
    boxes: list[list[float]] = []
    heading, page_no, article = "", None, None

    def flush():
        if buf:
            lesson = lesson_of(page_no)
            text = "\n".join(buf)
            x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
            x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
            chunks.append((doc["id"], doc["tenant_id"], page_no, lesson["id"] if lesson else None, len(chunks), heading, text,
                           search_norm(f"{heading} {text}"), json.dumps([x0, y0, x1, y1]), article))
        buf.clear()
        boxes.clear()

    for r in rows:
        if r["page_no"] != page_no:
            flush()
            page_no = r["page_no"]
        text = r["text"]
        if r["kind"] == "figure":
            text = f"[Figure] {text}" if text else ""
        if not text:
            continue
        opens = article_heading(text)  # legal structure: "Article 5", "المادة (13)" (Recording 3)
        if r["kind"] == "heading":
            flush()
            heading = text if r["level"] <= 2 or not heading else f"{heading.split(' › ')[0]} › {text}"
            article = opens[1] if opens else None if r["level"] <= 2 else article
            continue
        if opens and opens[1] != article:  # an article that starts inside a paragraph run
            flush()
            article = opens[1]
        if sum(map(len, buf)) + len(text) > CHUNK_CHARS:
            flush()
        buf.append(text)
        boxes.append(json.loads(r["bbox"]))
    flush()
    with conn:
        conn.execute("DELETE FROM chunks WHERE document_id = ?", (doc["id"],))
        conn.executemany("INSERT INTO chunks (document_id, tenant_id, page_no, lesson_id, ord, heading, text, text_norm, bbox, article) VALUES (?,?,?,?,?,?,?,?,?,?)", chunks)
    ctx.emit("indexed", {"chunks": len(chunks)})


def articles(conn, document_id: str, start: int = 1, end: int = 10**6) -> list[dict]:
    """Legal articles in reading order ("Article 5", "المادة 13") with title, page and their own text (until the next article or chapter)."""
    out, seen, cur = [], set(), None
    for b in conn.execute("SELECT b.page_no, p.label, b.kind, b.level, b.text FROM blocks b JOIN pages p ON p.document_id = b.document_id AND p.page_no = b.page_no "
                          "WHERE b.document_id = ? AND b.page_no BETWEEN ? AND ? ORDER BY b.page_no, b.ord", (document_id, start, end)):
        found = article_heading(b["text"]) if b["kind"] in ("heading", "paragraph") else None
        if found and found[1] not in seen and (b["kind"] == "heading" or len(b["text"]) < 400):
            seen.add(found[1])
            cur = {"number": found[0], "label": found[1], "title": found[2][:120] if b["kind"] == "heading" else "", "page": b["page_no"],
                   "page_label": b["label"], "text": "" if b["kind"] == "heading" else b["text"]}
            out.append(cur)
        elif b["kind"] == "heading" and (b["level"] or 9) <= 2:
            cur = None  # a chapter heading ends the article
        elif cur is not None:
            cur["text"] = f"{cur['text']}\n{b['text']}".strip()
    return out


def search(conn, tenant_id: str, document_id: str, query: str, limit: int = 10) -> list[dict]:
    """Keyword search (FTS5, bm25) with Arabic/English normalisation. Results cite page and lesson."""
    terms = [t for t in search_norm(query).replace('"', " ").split() if t]
    if not terms:
        return []
    match = " OR ".join(f'"{t}"' for t in terms)
    rows = conn.execute(
        "SELECT c.id, c.page_no, p.label, c.heading, c.text, c.bbox, l.title AS lesson, bm25(chunks_fts) AS score "
        "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN pages p ON p.document_id = c.document_id AND p.page_no = c.page_no "
        "LEFT JOIN lessons l ON l.id = c.lesson_id "
        "WHERE chunks_fts MATCH ? AND c.tenant_id = ? AND c.document_id = ? ORDER BY score LIMIT ?",
        (match, tenant_id, document_id, limit),
    ).fetchall()
    return [{"chunk_id": r["id"], "page": r["page_no"], "label": r["label"], "lesson": r["lesson"], "heading": r["heading"],
             "text": r["text"][:400], "bbox": json.loads(r["bbox"]), "score": round(-r["score"], 3)} for r in rows]
