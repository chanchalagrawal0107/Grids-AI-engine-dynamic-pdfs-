"""E04 knowledge endpoints: book home overview, chapter articles, mind map, practice bank + mastery, and the review queue."""
import json
import random
import re
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..auth import current_tenant
from ..db import get_db
from .write import cross_links

router = APIRouter(tags=["knowledge"])
_LEARNER = r"^[A-Za-z0-9_-]{8,64}$"
Review = Literal["unreviewed", "approved", "rejected"]


class AnswerIn(BaseModel):
    learner: str = Field(pattern=_LEARNER)
    question_id: str
    choice: int = Field(ge=0, le=9)


class ReviewIn(BaseModel):
    type: Literal["section", "media", "knowledge", "question", "explainer"]
    id: str
    decision: Review
    note: str | None = Field(None, max_length=500)


def _doc(conn, document_id: str, tenant_id: str):
    d = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id)).fetchone()
    if d is None:
        raise HTTPException(404, "Document not found")
    return d


def _items(conn, document_id: str, kind: str) -> dict:
    return {r["unit_id"]: r for r in conn.execute("SELECT * FROM knowledge WHERE document_id = ? AND kind = ?", (document_id, kind))}


# ----------------------------------------------------------------------------- build + book home


@router.post("/v1/documents/{document_id}/knowledge", status_code=202)
def build(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Build the summary, chapter articles, mind maps and practice bank (only what is missing)."""
    d = _doc(conn, document_id, tenant["id"])
    if not d["outline_meta"]:
        raise HTTPException(409, "The book has not been understood yet")
    running = conn.execute("SELECT id FROM jobs WHERE document_id = ? AND kind = 'knowledge' AND status IN ('queued', 'running')", (document_id,)).fetchone()
    if running:
        return {"job": {"id": running["id"], "status": "running"}}
    jobs = request.app.state.jobs
    job_id = jobs.create(conn, tenant["id"], "knowledge", document_id)
    jobs.submit(job_id)
    return {"job": {"id": job_id, "status": "queued"}}


def _review_counts(conn, document_id: str) -> dict:
    return {"unreviewed": sum(1 for i in review_items(conn, document_id) if i["review"] == "unreviewed")}


@router.get("/v1/documents/{document_id}/knowledge")
def overview(document_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Book home (Recording 3): summary, and every output with its counts."""
    _doc(conn, document_id, tenant["id"])
    summary = _items(conn, document_id, "summary").get(None)
    articles, maps = _items(conn, document_id, "article"), _items(conn, document_id, "mindmap")
    questions = _question_counts(conn, document_id)
    units = []
    for u in conn.execute("SELECT id, title, start_page, end_page FROM units WHERE document_id = ? ORDER BY ord", (document_id,)):
        a, m = articles.get(u["id"]), maps.get(u["id"])
        ac, mc = json.loads(a["content"]) if a else None, json.loads(m["content"]) if m else None
        units.append({"unit_id": u["id"], "title": u["title"], "start_page": u["start_page"], "end_page": u["end_page"],
                      "article": {"title": ac["title"], "sections": len(ac["sections"]), "reading_minutes": ac["reading_minutes"], "tags": ac["tags"],
                                  "review": a["review"], "lang": a["lang"]} if ac else None,
                      "mindmap": {"ideas": len(mc["ideas"]), "relations": len(mc["relations"])} if mc else None,
                      "questions": questions.get(u["id"], 0)})
    job = conn.execute("SELECT id, status, step FROM jobs WHERE document_id = ? AND kind = 'knowledge' ORDER BY created_at DESC LIMIT 1", (document_id,)).fetchone()
    media = conn.execute("SELECT kind, COUNT(*) AS n, SUM(json_extract(outputs, '$.duration_ms')) AS ms FROM media WHERE document_id = ? AND status = 'ready' GROUP BY kind",
                         (document_id,)).fetchall()
    return {
        "summary": {**json.loads(summary["content"]), "review": summary["review"], "lang": summary["lang"],
                    "generator": json.loads(summary["meta"]).get("generator")} if summary else None,
        "units": units,
        "counts": {"chapters": sum(1 for u in units if u["article"]), "sections": sum(u["article"]["sections"] for u in units if u["article"]),
                   "ideas": sum(u["mindmap"]["ideas"] for u in units if u["mindmap"]), "relations": sum(u["mindmap"]["relations"] for u in units if u["mindmap"]),
                   "questions": sum(questions.values()),
                   "explainers": conn.execute("SELECT COUNT(*) FROM explainers WHERE document_id = ? AND review != 'rejected'", (document_id,)).fetchone()[0]},
        "media": {r["kind"]: {"count": r["n"], "duration_ms": r["ms"]} for r in media},
        "review": _review_counts(conn, document_id),
        "job": dict(job) if job else None,
    }


def _question_counts(conn, document_id: str) -> dict:
    return dict(conn.execute("SELECT unit_id, COUNT(*) FROM practice_questions WHERE document_id = ? AND review != 'rejected' GROUP BY unit_id", (document_id,)).fetchall())


@router.get("/v1/documents/{document_id}/knowledge/articles/{unit_id}")
def article(document_id: str, unit_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    a = _items(conn, document_id, "article").get(unit_id)
    if a is None:
        raise HTTPException(404, "No explanation for this chapter yet")
    u = conn.execute("SELECT title, start_page, end_page FROM units WHERE id = ?", (unit_id,)).fetchone()
    labels = {r[0]: r[1] for r in conn.execute("SELECT page_no, label FROM pages WHERE document_id = ? AND page_no BETWEEN ? AND ?", (document_id, u["start_page"], u["end_page"]))}
    content = json.loads(a["content"])
    for s in content["sections"]:
        s["pages"] = [{"page": p, "label": labels.get(p, str(p))} for p in s["pages"]]
    dialogue = conn.execute("SELECT id, status FROM media WHERE document_id = ? AND kind = 'dialogue' AND scope_id = ? ORDER BY status = 'ready' DESC LIMIT 1",
                            (document_id, unit_id)).fetchone()
    return {"unit_id": unit_id, "unit": u["title"], "start_page": u["start_page"], "end_page": u["end_page"], "lang": a["lang"], **content,
            "review": a["review"], "generator": json.loads(a["meta"]).get("generator"), "dialogue": dict(dialogue) if dialogue else None}


@router.get("/v1/documents/{document_id}/knowledge/mindmap")
def mindmap(document_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Ideas and relations per chapter (Recording 3), plus links between chapters that share a term."""
    _doc(conn, document_id, tenant["id"])
    maps = _items(conn, document_id, "mindmap")
    units = [{"unit_id": u["id"], "title": u["title"], "review": maps[u["id"]]["review"], **json.loads(maps[u["id"]]["content"])}
             for u in conn.execute("SELECT id, title FROM units WHERE document_id = ? ORDER BY ord", (document_id,)) if u["id"] in maps]
    return {"units": units, "links": cross_links([(u["unit_id"], u) for u in units if u["review"] != "rejected"])}


# ----------------------------------------------------------------------------- practice


def _latest(conn, tenant_id: str, learner: str, document_id: str) -> dict:
    """question id -> latest attempt correct (0/1)."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT question_id, correct FROM practice_answers WHERE id IN (SELECT MAX(id) FROM practice_answers WHERE tenant_id = ? AND learner_id = ? "
        "AND document_id = ? GROUP BY question_id)", (tenant_id, learner, document_id))}


def _mastery(conn, tenant_id: str, learner: str, document_id: str) -> dict:
    """Per chapter: share of its questions whose latest answer was right."""
    latest = _latest(conn, tenant_id, learner, document_id)
    out: dict[str, dict] = {}
    for q in conn.execute("SELECT id, unit_id FROM practice_questions WHERE document_id = ? AND review != 'rejected'", (document_id,)):
        u = out.setdefault(q["unit_id"], {"total": 0, "answered": 0, "mastered": 0})
        u["total"] += 1
        u["answered"] += q["id"] in latest
        u["mastered"] += latest.get(q["id"], 0)
    for u in out.values():
        u["mastery"] = round(100 * u["mastered"] / u["total"]) if u["total"] else 0
    return out


@router.get("/v1/documents/{document_id}/practice")
def practice(document_id: str, learner: str = Query(..., pattern=_LEARNER), tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    m = _mastery(conn, tenant["id"], learner, document_id)
    units = [{"unit_id": u["id"], "title": u["title"], **m.get(u["id"], {"total": 0, "answered": 0, "mastered": 0, "mastery": 0})}
             for u in conn.execute("SELECT id, title FROM units WHERE document_id = ? ORDER BY ord", (document_id,))]
    total = sum(u["total"] for u in units)
    return {"learner": learner, "units": units, "total": total, "mastery": round(100 * sum(u["mastered"] for u in units) / total) if total else 0}


@router.get("/v1/documents/{document_id}/practice/round")
def practice_round(document_id: str, learner: str = Query(..., pattern=_LEARNER), unit: str | None = None, n: int = Query(10, ge=1, le=20),
                   tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """A round of questions: never answered first, then the ones answered wrong, then the rest. Answers are not sent."""
    _doc(conn, document_id, tenant["id"])
    latest = _latest(conn, tenant["id"], learner, document_id)
    rows = conn.execute("SELECT * FROM practice_questions WHERE document_id = ? AND review != 'rejected'" + (" AND unit_id = ?" if unit else ""),
                        (document_id, unit) if unit else (document_id,)).fetchall()
    rnd = random.Random()
    picked = sorted(rows, key=lambda q: (0 if q["id"] not in latest else 1 if not latest[q["id"]] else 2, rnd.random()))[:n]
    return {"questions": [{"id": q["id"], "unit_id": q["unit_id"], "origin": q["origin"], "lang": q["lang"], "question": q["question"],
                           "options": json.loads(q["options"]), "pages": json.loads(q["pages"])} for q in picked]}


@router.post("/v1/documents/{document_id}/practice/answers")
def answer(document_id: str, body: AnswerIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    q = conn.execute("SELECT * FROM practice_questions WHERE id = ? AND document_id = ?", (body.question_id, document_id)).fetchone()
    if q is None:
        raise HTTPException(404, "Question not found")
    correct = body.choice == q["answer"]
    with conn:
        conn.execute("INSERT INTO practice_answers (tenant_id, learner_id, document_id, question_id, correct) VALUES (?,?,?,?,?)",
                     (tenant["id"], body.learner, document_id, q["id"], int(correct)))
    return {"correct": correct, "answer": q["answer"], "explanation": q["explanation"], "pages": json.loads(q["pages"]),
            "unit": _mastery(conn, tenant["id"], body.learner, document_id).get(q["unit_id"])}


# ----------------------------------------------------------------------------- educator review


def _preview(content: dict) -> str:
    if "questions" in content:
        return " · ".join(q["question"] for q in content["questions"][:3])
    if "slides" in content:
        return " · ".join(s["narration"] for s in content["slides"][:3])
    return content.get("text", "")[:200]


def review_items(conn, document_id: str) -> list[dict]:
    """Every AI-written item of the book, for teachers to approve or reject."""
    items = []
    for s in conn.execute("SELECT id, page_no, kind, title, content, meta FROM sections WHERE document_id = ? ORDER BY page_no, ord", (document_id,)):
        meta = json.loads(s["meta"])
        if meta.get("ai_generated"):
            content = json.loads(s["content"] or "{}")
            unsup = sorted({w for sl in content.get("slides", []) for w in sl.get("unsupported", [])})
            items.append({"type": "section", "id": s["id"], "kind": s["kind"], "title": s["title"], "page": s["page_no"], "preview": _preview(content),
                          "score": content.get("grounding"), "unsupported": unsup, "review": meta.get("review", "unreviewed"), "note": meta.get("review_note")})
    for m in conn.execute("SELECT * FROM media WHERE document_id = ? AND status = 'ready'", (document_id,)):
        meta, verify = json.loads(m["meta"]), json.loads(m["verify"] or "{}")
        script = json.loads(m["script"] or "{}")
        preview = " · ".join(script.get("key_points", [t["text"] for t in script.get("turns", [])])[:3])
        items.append({"type": "media", "id": m["id"], "kind": m["kind"], "title": m["title"], "page": None, "preview": preview,
                      "score": verify.get("score"), "unsupported": [], "review": meta.get("review", "unreviewed"), "note": meta.get("review_note")})
    for k in conn.execute("SELECT * FROM knowledge WHERE document_id = ? AND kind != 'practice'", (document_id,)):
        meta, c = json.loads(k["meta"]), json.loads(k["content"])
        if not meta.get("ai_generated"):
            continue
        title = c.get("title") or k["kind"]
        preview = c.get("summary") or " · ".join(s["heading"] for s in c.get("sections", [])) or " · ".join(i["label"] for i in c.get("ideas", []))
        report = meta.get("report", {})
        items.append({"type": "knowledge", "id": k["id"], "kind": k["kind"], "title": title, "page": None, "preview": preview[:300], "score": report.get("score"),
                      "unsupported": report.get("unsupported", []), "review": k["review"], "note": k["review_note"]})
    for q in conn.execute("SELECT * FROM practice_questions WHERE document_id = ?", (document_id,)):
        if not json.loads(q["meta"]).get("ai_generated"):
            continue
        opts = json.loads(q["options"])
        items.append({"type": "question", "id": q["id"], "kind": q["origin"], "title": q["question"], "page": (json.loads(q["pages"]) or [None])[0],
                      "preview": f"→ {opts[q['answer']]}" + (f" · {q['explanation']}" if q["explanation"] else ""), "score": None, "unsupported": [],
                      "review": q["review"], "note": q["review_note"]})
    for x in conn.execute("SELECT * FROM explainers WHERE document_id = ?", (document_id,)):
        spec = json.loads(x["spec"])
        c = spec["citation"]
        detail = spec.get("formula") or " · ".join(r["when"] + " → " + r["message"] for r in spec.get("rules", [])) or " · ".join(spec.get("columns", [])) \
            or " · ".join(n["question"] or n["outcome"] for n in spec.get("nodes", []))
        items.append({"type": "explainer", "id": x["id"], "kind": x["kind"], "title": spec["title"], "page": c["page"],
                      "preview": (f"{c['article']} · " if c["article"] else "") + detail[:280], "score": None, "unsupported": [], "review": x["review"], "note": x["review_note"]})
    return items


@router.get("/v1/documents/{document_id}/knowledge/explainers")
def explainers(document_id: str, unit: str | None = None, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Interactive explainers (calculator, rule checker, comparison, decision flow), each citing its article and page."""
    _doc(conn, document_id, tenant["id"])
    rows = conn.execute("SELECT * FROM explainers WHERE document_id = ? AND review != 'rejected'" + (" AND unit_id = ?" if unit else ""),
                        (document_id, unit) if unit else (document_id,)).fetchall()
    return {"explainers": [{"id": r["id"], "unit_id": r["unit_id"], "lang": r["lang"], "review": r["review"], **json.loads(r["spec"])} for r in rows]}


@router.get("/v1/documents/{document_id}/review")
def review_queue(document_id: str, status: Literal["unreviewed", "approved", "rejected", "all"] = "unreviewed",
                 tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    items = review_items(conn, document_id)
    return {"items": [i for i in items if status == "all" or i["review"] == status],
            "counts": {s: sum(i["review"] == s for i in items) for s in ("unreviewed", "approved", "rejected")}}


@router.post("/v1/documents/{document_id}/review")
def decide(document_id: str, body: ReviewIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Approve or reject one AI-written item. Rejected questions leave the practice bank; rejected activities leave the reader."""
    _doc(conn, document_id, tenant["id"])
    table = {"section": "sections", "media": "media", "knowledge": "knowledge", "question": "practice_questions", "explainer": "explainers"}[body.type]
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ? AND document_id = ?", (body.id, document_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Item not found")
    note = re.sub(r"\s+", " ", body.note).strip() if body.note else None
    with conn:
        if body.type in ("section", "media"):  # these keep review state in their provenance JSON
            meta = {**json.loads(row["meta"]), "review": body.decision, "review_note": note}
            conn.execute(f"UPDATE {table} SET meta = ? WHERE id = ?", (json.dumps(meta, ensure_ascii=False), body.id))
        else:
            conn.execute(f"UPDATE {table} SET review = ?, review_note = ? WHERE id = ?", (body.decision, note, body.id))
    return next(i for i in review_items(conn, document_id) if i["id"] == body.id)
