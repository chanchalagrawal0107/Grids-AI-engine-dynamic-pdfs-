"""/v1/documents/{id}/sections, progress and (re)processing — E04 Learning Content & Games."""
import json
import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..auth import current_tenant
from ..db import get_db
from ..gateway.api import policy_of
from ..gateway.schemas import GenerateRequest
from . import generate as G
from .steps import section_view

router = APIRouter(tags=["learning"])
_LEARNER = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def _doc(conn, document_id: str, tenant_id: str):
    d = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id)).fetchone()
    if d is None:
        raise HTTPException(404, "Document not found")
    return d


def _section(conn, document_id: str, section_id: str, tenant_id: str):
    r = conn.execute("SELECT * FROM sections WHERE id = ? AND document_id = ? AND tenant_id = ?", (section_id, document_id, tenant_id)).fetchone()
    if r is None:
        raise HTTPException(404, "Section not found")
    return r


def _public(row, token: dict) -> dict:
    v = section_view(row)
    meta = json.loads(row["meta"])
    return {**v, "lesson_id": row["lesson_id"], "heading": row["heading"],
            "generator": meta.get("generator"), "ai_generated": bool(meta.get("ai_generated")), "review": meta.get("review"),
            "crop_url": f"/v1/documents/{row['document_id']}/sections/{row['id']}/image?exp={token['exp']}&sig={token['sig']}"}


@router.get("/v1/documents/{document_id}/sections")
def list_sections(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    d = _doc(conn, document_id, tenant["id"])
    token = request.app.state.storage.sign(d["tenant_id"], d["id"])
    rows = conn.execute("SELECT * FROM sections WHERE document_id = ? ORDER BY page_no, ord", (document_id,)).fetchall()
    return {"sections": [_public(r, token) for r in rows]}


@router.get("/v1/documents/{document_id}/sections/{section_id}/image")
def section_image(document_id: str, section_id: str, request: Request, exp: int, sig: str, conn: sqlite3.Connection = Depends(get_db)):
    d = conn.execute("SELECT tenant_id FROM documents WHERE id = ?", (document_id,)).fetchone()
    storage = request.app.state.storage
    if d is None or not storage.verify(d["tenant_id"], document_id, exp, sig):
        raise HTTPException(403, "Invalid or expired image link")
    path = storage.section_image(d["tenant_id"], document_id, section_id)
    if not path.exists():
        raise HTTPException(404, "Image not found")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def _ask_factory(request: Request, tenant, tag: str):
    gateway = request.app.state.gateway

    def ask(messages, lang, schema, max_tokens):
        req = GenerateRequest(messages=messages, language=lang, temperature=0.3, max_tokens=max_tokens)
        res = gateway.generate(req, policy_of(tenant), f"{request.state.request_id}:{tag}", schema_model=schema)
        return schema.model_validate(res.data), {"model": res.model, "request_id": res.request_id}

    return ask


@router.post("/v1/documents/{document_id}/sections/{section_id}/regenerate")
def regenerate(document_id: str, section_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Rebuild one activity from its original source; other sections are untouched (PDF-10)."""
    d = _doc(conn, document_id, tenant["id"])
    r = _section(conn, document_id, section_id, tenant["id"])
    original_kind = json.loads(r["meta"]).get("original_kind", r["kind"])
    page_text = conn.execute("SELECT text FROM pages WHERE document_id = ? AND page_no = ?", (document_id, r["page_no"])).fetchone()[0]
    kind, title, content, meta = G.create(original_kind, r["title"], r["source_text"], json.loads(r["source"]), page_text, r["lang"] or "en",
                                          _ask_factory(request, tenant, f"regen:{section_id}"))
    meta.update(prompt_version=G.PROMPT_VERSION, original_kind=original_kind)
    with conn:
        conn.execute("UPDATE sections SET kind = ?, title = ?, content = ?, status = 'ready', meta = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                     (kind, title, json.dumps(content, ensure_ascii=False), json.dumps(meta, ensure_ascii=False), section_id))
    row = conn.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
    return _public(row, request.app.state.storage.sign(d["tenant_id"], d["id"]))


@router.post("/v1/documents/{document_id}/sections/{section_id}/explain")
def explain(document_id: str, section_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """'I didn't understand' (ما فهمت): a simpler re-explanation grounded in the section's own text."""
    _doc(conn, document_id, tenant["id"])
    r = _section(conn, document_id, section_id, tenant["id"])
    lang = r["lang"] or "en"
    out, meta = _ask_factory(request, tenant, f"explain:{section_id}")(G.explain_messages(r["title"], r["source_text"], lang), lang, G.ExplainOut, 400)
    return {"section_id": section_id, "lang": lang, "explanation": out.explanation, "support": round(G.support(out.explanation, r["source_text"]), 2),
            "ai_generated": True, "model": meta["model"]}


class ProgressIn(BaseModel):
    learner: str = Field(min_length=8, max_length=64)
    section_id: str
    score: float | None = Field(None, ge=0, le=1)


def _progress(conn, tenant_id: str, document_id: str, learner: str) -> dict:
    done = {r["section_id"]: r["score"] for r in conn.execute(
        "SELECT section_id, score FROM progress WHERE tenant_id = ? AND learner_id = ? AND document_id = ?", (tenant_id, learner, document_id))}
    lessons: dict[str, dict] = {}
    for sid, lesson_id in conn.execute("SELECT id, lesson_id FROM sections WHERE document_id = ? AND lesson_id IS NOT NULL", (document_id,)):
        l = lessons.setdefault(lesson_id, {"done": 0, "total": 0})
        l["total"] += 1
        l["done"] += sid in done
    for l in lessons.values():  # three stars, filled in proportion to completed activities (Recording 1: 0 -> 2 -> 3)
        l["stars"] = round(3 * l["done"] / l["total"]) if l["total"] else 0
    return {"learner": learner, "completed": done, "lessons": lessons}


@router.get("/v1/documents/{document_id}/progress")
def get_progress(document_id: str, learner: str = Query(..., pattern=_LEARNER.pattern), tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    return _progress(conn, tenant["id"], document_id, learner)


@router.put("/v1/documents/{document_id}/progress")
def put_progress(document_id: str, body: ProgressIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    if not _LEARNER.match(body.learner):
        raise HTTPException(422, "learner must be 8-64 characters of letters, digits, '-' or '_'")
    _doc(conn, document_id, tenant["id"])
    _section(conn, document_id, body.section_id, tenant["id"])
    with conn:  # completing again keeps the best score
        conn.execute(
            "INSERT INTO progress (tenant_id, learner_id, document_id, section_id, score) VALUES (?,?,?,?,?) "
            "ON CONFLICT (tenant_id, learner_id, section_id) DO UPDATE SET score = MAX(COALESCE(progress.score, 0), COALESCE(excluded.score, 0)), completed_at = CURRENT_TIMESTAMP",
            (tenant["id"], body.learner, document_id, body.section_id, body.score))
    return _progress(conn, tenant["id"], document_id, body.learner)


@router.post("/v1/documents/{document_id}/process", status_code=202)
def process(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Run the pipeline again: finished steps are skipped, missing ones (e.g. activities) are built."""
    _doc(conn, document_id, tenant["id"])
    if conn.execute("SELECT 1 FROM jobs WHERE document_id = ? AND kind = 'ingest_document' AND status IN ('queued', 'running')", (document_id,)).fetchone():
        raise HTTPException(409, "Document is already being processed")
    jobs = request.app.state.jobs
    with conn:
        conn.execute("UPDATE documents SET status = 'processing' WHERE id = ?", (document_id,))
    job_id = jobs.create(conn, tenant["id"], "ingest_document", document_id)
    jobs.submit(job_id)
    return {"job": {"id": job_id, "status": "queued"}}
