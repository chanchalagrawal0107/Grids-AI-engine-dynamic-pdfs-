"""Ingest steps ④ cut and ⑤ create (Recording 1: "cuts each page", "each section becomes...")."""
import json
import uuid

import pymupdf

from ..gateway.schemas import GatewayError
from ..text import script_lang
from . import generate as G
from .cut import cut_page

CROP_ZOOM, CROP_PAD = 2.0, 6


def lesson_for(lessons, page_no):
    return next((l for l in lessons if l["start_page"] <= page_no <= l["end_page"]), None)


def section_view(row) -> dict:
    return {"id": row["id"], "page": row["page_no"], "kind": row["kind"], "reason": row["reason"], "title": row["title"],
            "bbox": json.loads(row["bbox"]), "lang": row["lang"], "status": row["status"],
            "content": json.loads(row["content"]) if row["content"] else None}


def cut(ctx, conn, doc, src, storage) -> None:
    existing = conn.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY page_no, ord", (doc["id"],)).fetchall()
    labels = {r[0]: r[1] for r in conn.execute("SELECT page_no, label FROM pages WHERE document_id = ?", (doc["id"],))}
    if not existing:
        units = conn.execute("SELECT start_page, end_page FROM units WHERE document_id = ? ORDER BY ord", (doc["id"],)).fetchall()
        lessons = conn.execute("SELECT id, start_page, end_page FROM lessons WHERE document_id = ?", (doc["id"],)).fetchall()
        scanned = {r[0] for r in conn.execute("SELECT page_no FROM pages WHERE document_id = ? AND is_scanned = 1", (doc["id"],))}
        pdf = pymupdf.open(str(src))
        try:
            rows = []
            for u in units:
                context: dict = {}
                for page_no in range(u["start_page"], u["end_page"] + 1):
                    if page_no in scanned:
                        continue
                    blocks = [{"id": b["id"], "kind": b["kind"], "level": b["level"], "text": b["text"], "bbox": json.loads(b["bbox"]), "meta": json.loads(b["meta"])}
                              for b in conn.execute("SELECT * FROM blocks WHERE document_id = ? AND page_no = ? ORDER BY ord", (doc["id"], page_no))]
                    lesson = lesson_for(lessons, page_no)
                    for ord_, d in enumerate(cut_page(page_no, blocks, context)):
                        sid = str(uuid.uuid4())
                        page = pdf[page_no - 1]
                        x0, y0, x1, y1 = d.bbox
                        clip = pymupdf.Rect(x0 - CROP_PAD, y0 - CROP_PAD, x1 + CROP_PAD, y1 + CROP_PAD) & page.rect
                        out = storage.section_image(doc["tenant_id"], doc["id"], sid)
                        out.parent.mkdir(parents=True, exist_ok=True)
                        page.get_pixmap(clip=clip, matrix=pymupdf.Matrix(CROP_ZOOM, CROP_ZOOM), alpha=False).save(str(out))
                        rows.append((sid, doc["id"], doc["tenant_id"], page_no, ord_, lesson["id"] if lesson else None, d.kind, d.reason, d.heading, d.title,
                                     script_lang(d.text) or script_lang(d.title), json.dumps(d.bbox), json.dumps([b["id"] for b in d.blocks]), d.text,
                                     json.dumps(d.source, ensure_ascii=False)))
        finally:
            pdf.close()
        with conn:
            conn.executemany("INSERT INTO sections (id, document_id, tenant_id, page_no, ord, lesson_id, kind, reason, heading, title, lang, bbox, block_ids, source_text, source) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        existing = conn.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY page_no, ord", (doc["id"],)).fetchall()
    else:
        ctx.emit("step_skipped", {"reason": "already cut"})
    by_page: dict[int, list] = {}
    for r in existing:
        by_page.setdefault(r["page_no"], []).append(section_view(r))
    for page_no, secs in by_page.items():
        ctx.emit("page_cut", {"page": page_no, "label": labels.get(page_no, str(page_no)),
                              "sections": [{k: s[k] for k in ("id", "kind", "reason", "title", "bbox")} for s in secs]})


def create(ctx, conn, doc, ask, is_fatal, fatal) -> None:
    rows = conn.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY page_no, ord", (doc["id"],)).fetchall()
    page_text = {r[0]: r[1] for r in conn.execute("SELECT page_no, text FROM pages WHERE document_id = ?", (doc["id"],))}
    labels = {r[0]: r[1] for r in conn.execute("SELECT page_no, label FROM pages WHERE document_id = ?", (doc["id"],))}
    for r in rows:
        if r["status"] != "ready":
            lang = r["lang"] or "en"
            source = json.loads(r["source"])

            def section_ask(messages, lang_, schema, max_tokens, sid=r["id"]):
                return ask(messages, lang_, schema, f"create:{sid}", max_tokens)

            try:
                kind, title, content, meta = G.create(r["kind"], r["title"], r["source_text"], source, page_text.get(r["page_no"], ""), lang, section_ask)
            except GatewayError as e:
                if is_fatal(e):
                    raise fatal(e)
                kind, content = G.fallback_content(r["kind"], r["title"], r["source_text"], source)
                title, meta = r["title"], {"generator": "fallback", "llm_error": e.category.value}
            meta.update(prompt_version=G.PROMPT_VERSION, original_kind=r["kind"])
            with conn:
                conn.execute("UPDATE sections SET kind = ?, title = ?, content = ?, status = 'ready', meta = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                             (kind, title, json.dumps(content, ensure_ascii=False), json.dumps(meta, ensure_ascii=False), r["id"]))
            r = conn.execute("SELECT * FROM sections WHERE id = ?", (r["id"],)).fetchone()
        v = section_view(r)
        ctx.emit("section_created", {**{k: v[k] for k in ("kind", "title", "content", "page", "reason")}, "section_id": v["id"],
                                     "label": labels.get(v["page"], str(v["page"])), "generator": json.loads(r["meta"]).get("generator")})
    counts: dict[str, int] = {}
    for kind, n in conn.execute("SELECT kind, COUNT(*) FROM sections WHERE document_id = ? GROUP BY kind", (doc["id"],)):
        counts[kind] = n
    ctx.emit("book_ready", {"counts": counts, "sections": sum(counts.values())})
