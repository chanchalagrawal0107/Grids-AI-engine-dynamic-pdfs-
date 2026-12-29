"""The knowledge job: summary -> explain -> map -> practice, chapter by chapter (a chapter = a unit of the outline).

Idempotent per (kind, chapter): a rerun only builds what is missing and re-emits events for what exists.
"""
import json
import uuid
from collections import Counter

from ..documents.pipeline import _fatal, _is_fatal
from ..auth import TENANT_COLUMNS
from ..gateway.api import policy_of
from ..gateway.schemas import GatewayError, GenerateRequest
from ..jobs import JobContext, JobFailed
from ..studio.script import check_questions, agreed_questions
from ..documents.pipeline import articles
from . import explainers as X, write as W

KNOWLEDGE_STEPS = ["summary", "explain", "map", "explainers", "practice"]


def _lang(pages, default="en") -> str:
    langs = Counter(p["lang"] for p in pages if p["lang"])
    return langs.most_common(1)[0][0] if langs else default


def chapters(conn, doc_id: str) -> list[dict]:
    """Units with their pages, language and topics (lesson title, first paragraph, first page) for fallbacks."""
    out = []
    for u in conn.execute("SELECT * FROM units WHERE document_id = ? ORDER BY ord", (doc_id,)).fetchall():
        rng = (doc_id, u["start_page"], u["end_page"])
        pages = conn.execute("SELECT page_no, label, lang, text, summary FROM pages WHERE document_id = ? AND page_no BETWEEN ? AND ? ORDER BY page_no", rng).fetchall()
        paras = conn.execute("SELECT page_no, source_text FROM sections WHERE document_id = ? AND page_no BETWEEN ? AND ? AND reason IN ('read_aloud', 'key_term') "
                             "ORDER BY page_no, ord", rng).fetchall()
        topics = []
        for l in conn.execute("SELECT title, start_page, end_page FROM lessons WHERE unit_id = ? ORDER BY ord", (u["id"],)):
            text = next((p["source_text"] for p in paras if l["start_page"] <= p["page_no"] <= l["end_page"]), "")
            topics.append((l["title"], text, l["start_page"]))
        out.append({"id": u["id"], "title": u["title"], "start_page": u["start_page"], "end_page": u["end_page"], "pages": pages, "lang": _lang(pages), "topics": topics})
    return out


def make_knowledge_handler(state):
    gateway = state.gateway

    def handler(ctx: JobContext) -> None:
        conn = ctx.conn()
        try:
            doc = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (ctx.document_id, ctx.tenant_id)).fetchone()
            tenant = conn.execute(f"SELECT {TENANT_COLUMNS} FROM tenants WHERE id = ?", (ctx.tenant_id,)).fetchone()
            if doc is None or tenant is None:
                raise JobFailed("Document no longer exists")
            policy = policy_of(tenant)
            units = chapters(conn, doc["id"])
            if not units:
                raise JobFailed("The book has no chapters yet")

            def ask_in(lang):
                def ask(messages, schema, max_tokens):
                    req = GenerateRequest(messages=messages, language=lang, temperature=0.3, max_tokens=max_tokens)
                    res = gateway.generate(req, policy, f"job:{ctx.id}:knowledge", schema_model=schema)
                    return res.data, {"generator": "llm", "model": res.model, "ai_generated": True, "prompt_version": W.PROMPT_VERSION}
                return ask

            audience = doc["audience"]
            all_pages = [p for u in units for p in u["pages"]]
            with ctx.step("summary"):
                lang = _lang(all_pages)
                _make(ctx, conn, doc, "summary", None, lang,
                      lambda: _checked(ask_in(lang)(W.summary_messages(doc["title"] or doc["filename"], all_pages, lang, audience), W.SummaryOut, 700),
                                       lambda out: W.verify_summary(out, "\n".join(p["text"] for p in all_pages))),
                      lambda: W.fallback_summary(all_pages))
            with ctx.step("explain"):
                for u in units:
                    _make(ctx, conn, doc, "article", u, u["lang"],
                          lambda u=u: _checked(ask_in(u["lang"])(W.article_messages(u["title"], u["pages"], u["lang"], audience), W.ArticleOut, 1800),
                                               lambda out, u=u: W.verify_article(out, u["pages"], u["lang"])),
                          lambda u=u: W.fallback_article(u["title"], u["topics"], u["pages"], u["lang"]))
            with ctx.step("map"):
                for u in units:
                    _make(ctx, conn, doc, "mindmap", u, u["lang"],
                          lambda u=u: _checked(ask_in(u["lang"])(W.map_messages(u["title"], u["pages"], u["lang"]), W.MapOut, 1200),
                                               lambda out, u=u: W.verify_map(out, u["pages"])),
                          lambda u=u: W.fallback_map(u["topics"]))
            with ctx.step("explainers"):
                for u in units:
                    _explainers(ctx, conn, doc, u, ask_in(u["lang"]))
            with ctx.step("practice"):
                for u in units:
                    _practice(ctx, conn, doc, u, ask_in(u["lang"]), audience)
            counts = {k: n for k, n in conn.execute("SELECT kind, COUNT(*) FROM knowledge WHERE document_id = ? GROUP BY kind", (doc["id"],))}
            counts["questions"] = conn.execute("SELECT COUNT(*) FROM practice_questions WHERE document_id = ?", (doc["id"],)).fetchone()[0]
            counts["explainers"] = conn.execute("SELECT COUNT(*) FROM explainers WHERE document_id = ?", (doc["id"],)).fetchone()[0]
            ctx.emit("knowledge_ready", counts, step="practice")
        finally:
            conn.close()

    return handler


def _checked(asked, verify):
    out, meta = asked
    content, report = verify(out)
    return content, {**meta, "report": report}


def _make(ctx, conn, doc, kind, unit, lang, generate, fallback) -> None:
    unit_id = unit["id"] if unit else None
    row = conn.execute("SELECT * FROM knowledge WHERE document_id = ? AND kind = ? AND unit_id IS ?", (doc["id"], kind, unit_id)).fetchone()
    if row is None:
        try:
            content, meta = generate()
        except GatewayError as e:
            if _is_fatal(e):
                raise _fatal(e)
            content, meta = None, {"llm_error": e.category.value}
        if content is None:  # failed verification or no usable model output: the book's own text instead
            content, meta = fallback(), {**meta, "generator": "fallback", "ai_generated": False}
        with conn:
            conn.execute("INSERT INTO knowledge (id, tenant_id, document_id, kind, unit_id, lang, content, meta) VALUES (?,?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), doc["tenant_id"], doc["id"], kind, unit_id, lang, json.dumps(content, ensure_ascii=False), json.dumps(meta, ensure_ascii=False)))
        row = conn.execute("SELECT * FROM knowledge WHERE document_id = ? AND kind = ? AND unit_id IS ?", (doc["id"], kind, unit_id)).fetchone()
    content, meta = json.loads(row["content"]), json.loads(row["meta"])
    brief = {"summary": lambda c: {"summary": c["summary"]}, "article": lambda c: {"title": c["title"], "sections": len(c["sections"])},
             "mindmap": lambda c: {"ideas": len(c["ideas"]), "relations": len(c["relations"])}}[kind](content)
    ctx.emit(f"{kind}_ready", {"unit_id": unit_id, "unit": unit["title"] if unit else None, "generator": meta.get("generator"), **brief})


def _explainers(ctx, conn, doc, unit, ask) -> None:
    """Interactive explainers for one chapter; the chapter's article row records that the step ran (zero explainers is a valid result)."""
    row = conn.execute("SELECT id, meta FROM knowledge WHERE document_id = ? AND kind = 'article' AND unit_id = ?", (doc["id"], unit["id"])).fetchone()
    meta = json.loads(row["meta"]) if row else {}
    if row is not None and "explainers" not in meta:
        arts = articles(conn, doc["id"], unit["start_page"], unit["end_page"])
        report = {"proposed": 0, "kept": 0, "rejected": []}
        try:
            messages = X.explainer_messages(unit["title"], unit["pages"], unit["lang"], [a["label"] for a in arts])
            out, info = ask(messages, X.ExplainersOut, 1800)
            rows = []
            for ex in out["explainers"]:
                spec, why = X.verify(ex, arts, unit["pages"])
                if spec is None and why.startswith("bad expression"):  # one repair round, then the same verification
                    try:
                        fixed, _ = ask(X.repair_messages(messages, ex, why), X.Explainer, 900)
                        spec, why = X.verify(fixed, arts, unit["pages"])
                        report["repaired"] = report.get("repaired", 0) + (spec is not None)
                    except GatewayError as e:
                        if _is_fatal(e):
                            raise _fatal(e)
                report["proposed"] += 1
                if spec is None:
                    report["rejected"].append({"title": ex["title"], "reason": why})
                    continue
                rows.append((str(uuid.uuid4()), doc["tenant_id"], doc["id"], unit["id"], spec["kind"], unit["lang"], json.dumps(spec, ensure_ascii=False),
                             json.dumps([spec["citation"]], ensure_ascii=False), json.dumps({"ai_generated": True, "model": info.get("model")})))
            report["kept"] = len(rows)
        except GatewayError as e:
            if _is_fatal(e):
                raise _fatal(e)
            rows, report = [], {**report, "llm_error": e.category.value}
        with conn:
            conn.executemany("INSERT INTO explainers (id, tenant_id, document_id, unit_id, kind, lang, spec, citations, meta) VALUES (?,?,?,?,?,?,?,?,?)", rows)
            conn.execute("UPDATE knowledge SET meta = ? WHERE id = ?", (json.dumps({**meta, "explainers": report}, ensure_ascii=False), row["id"]))
    kinds = [r[0] for r in conn.execute("SELECT kind FROM explainers WHERE document_id = ? AND unit_id = ?", (doc["id"], unit["id"]))]
    ctx.emit("explainers_ready", {"unit_id": unit["id"], "unit": unit["title"], "kinds": kinds})


def _practice(ctx, conn, doc, unit, ask, audience) -> None:
    # the book's own exercises (Phase 4 quizzes on the chapter's pages), once
    have = {r[0] for r in conn.execute("SELECT DISTINCT section_id FROM practice_questions WHERE document_id = ? AND origin = 'book'", (doc["id"],))}
    rows = []
    for s in conn.execute("SELECT id, page_no, lang, content, meta FROM sections WHERE document_id = ? AND kind = 'quiz' AND page_no BETWEEN ? AND ? ORDER BY page_no, ord",
                          (doc["id"], unit["start_page"], unit["end_page"])):
        if s["id"] in have or not s["content"]:
            continue
        for q in json.loads(s["content"]).get("questions", []):
            rows.append((str(uuid.uuid4()), doc["tenant_id"], doc["id"], unit["id"], "book", s["id"], s["lang"] or unit["lang"], q["question"],
                         json.dumps(q["options"], ensure_ascii=False), q["answer"], q.get("explanation", ""), json.dumps([s["page_no"]]),
                         json.dumps({"ai_generated": bool(json.loads(s["meta"]).get("ai_generated"))})))
    # generated questions: verified against the chapter, then answered independently
    done = conn.execute("SELECT 1 FROM knowledge WHERE document_id = ? AND kind = 'practice' AND unit_id = ?", (doc["id"], unit["id"])).fetchone()
    report = None
    if not done:
        evidence = "\n".join(p["text"] for p in unit["pages"])
        meta = {"generator": "llm", "prompt_version": W.PROMPT_VERSION}
        try:
            out, meta = ask(W.practice_messages(unit["title"], unit["pages"], unit["lang"], audience), W.PracticeOut, 2000)
            checked = check_questions(out["questions"], evidence)
            agreed = agreed_questions(ask, checked, unit["pages"]) if checked else []
            report = {"written": len(out["questions"]), "supported": len(checked), "agreed": len(agreed)}
        except GatewayError as e:
            if _is_fatal(e):
                raise _fatal(e)
            agreed, report, meta = [], {"llm_error": e.category.value}, {**meta, "generator": "fallback"}
        rows += [(str(uuid.uuid4()), doc["tenant_id"], doc["id"], unit["id"], "generated", None, unit["lang"], q["question"], json.dumps(q["options"], ensure_ascii=False),
                  q["answer"], q["explanation"], json.dumps(W.cite(q["question"] + " " + q["options"][q["answer"]], unit["pages"], 1)),
                  json.dumps({"ai_generated": True, "model": meta.get("model")})) for q in agreed]
    with conn:  # questions and the "done" marker in one transaction: a crash never duplicates questions
        conn.executemany("INSERT INTO practice_questions (id, tenant_id, document_id, unit_id, origin, section_id, lang, question, options, answer, explanation, pages, meta) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        if not done:
            conn.execute("INSERT INTO knowledge (id, tenant_id, document_id, kind, unit_id, lang, content, meta) VALUES (?,?,?,?,?,?,?,?)",
                         (str(uuid.uuid4()), doc["tenant_id"], doc["id"], "practice", unit["id"], unit["lang"], json.dumps(report or {}), json.dumps({**meta, "report": report}, ensure_ascii=False)))
    counts = dict(conn.execute("SELECT origin, COUNT(*) FROM practice_questions WHERE document_id = ? AND unit_id = ? GROUP BY origin", (doc["id"], unit["id"])).fetchall())
    ctx.emit("practice_ready", {"unit_id": unit["id"], "unit": unit["title"], "book": counts.get("book", 0), "generated": counts.get("generated", 0)})
