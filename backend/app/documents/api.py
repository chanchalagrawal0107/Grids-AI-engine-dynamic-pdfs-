"""/v1/documents and /v1/jobs — E03 Document Intelligence endpoints (tenant-scoped)."""
import hashlib
import json
import sqlite3
import uuid

import pymupdf
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from ..auth import current_tenant
from ..db import get_db
from ..jobs import job_view
from .pipeline import INGEST_STEPS, search

router = APIRouter(tags=["documents"])


def _doc_or_404(conn, document_id: str, tenant_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Document not found")
    return row


def _image_url(doc_id: str, page_no: int, size: str, token: dict) -> str:
    return f"/v1/documents/{doc_id}/pages/{page_no}/image?size={size}&exp={token['exp']}&sig={token['sig']}"


def _summary(conn, request: Request, d: sqlite3.Row) -> dict:
    token = request.app.state.storage.sign(d["tenant_id"], d["id"])
    job = conn.execute("SELECT id, status FROM jobs WHERE document_id = ? AND kind = 'ingest_document' ORDER BY created_at DESC LIMIT 1", (d["id"],)).fetchone()
    counts = conn.execute(
        "SELECT (SELECT COUNT(*) FROM units WHERE document_id = ?), (SELECT COUNT(*) FROM lessons WHERE document_id = ?), "
        "(SELECT COUNT(*) FROM pages WHERE document_id = ? AND flags != '[]')", (d["id"],) * 3).fetchone()
    return {
        "id": d["id"], "filename": d["filename"], "status": d["status"], "page_count": d["page_count"],
        "title": d["title"], "title_alt": d["title_alt"], "subject_en": d["subject_en"], "subject_ar": d["subject_ar"],
        "grade": d["grade"], "part": d["part"], "languages": json.loads(d["languages"] or "[]"),
        "units": counts[0], "lessons": counts[1], "flagged_pages": counts[2],
        "cover_url": _image_url(d["id"], 1, "thumb", token),
        "job": {"id": job["id"], "status": job["status"]} if job else None,
        "created_at": d["created_at"],
    }


@router.post("/v1/documents", status_code=202)
async def upload(request: Request, file: UploadFile, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    s = request.app.state.settings
    data = await file.read(s.max_upload_bytes + 1)
    if len(data) > s.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {s.max_upload_bytes // (1024 * 1024)} MB")
    if not data.startswith(b"%PDF-"):  # content sniffing; the client's filename and content-type are not trusted
        raise HTTPException(415, "Only PDF files are supported")
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        raise HTTPException(422, "The PDF could not be opened (damaged file?)")
    try:
        if pdf.needs_pass:
            raise HTTPException(422, "Password-protected PDFs are not supported")
        if not 1 <= pdf.page_count <= s.max_pages:
            raise HTTPException(422, f"PDF must have between 1 and {s.max_pages} pages")
        page_count, pdf_meta = pdf.page_count, {k: v for k, v in (pdf.metadata or {}).items() if v}
    finally:
        pdf.close()

    digest = hashlib.sha256(data).hexdigest()
    existing = conn.execute("SELECT * FROM documents WHERE tenant_id = ? AND sha256 = ?", (tenant["id"], digest)).fetchone()
    if existing:  # idempotent: same file, same document
        return JSONResponse({"duplicate": True, "document": _summary(conn, request, existing)}, status_code=200)

    doc_id = str(uuid.uuid4())
    storage = request.app.state.storage
    path = storage.source_pdf(tenant["id"], doc_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    filename = (file.filename or "document.pdf").replace("\\", "/").rsplit("/", 1)[-1][:200]
    with conn:
        conn.execute("INSERT INTO documents (id, tenant_id, filename, sha256, size_bytes, page_count, pdf_meta) VALUES (?,?,?,?,?,?,?)",
                     (doc_id, tenant["id"], filename, digest, len(data), page_count, json.dumps(pdf_meta, ensure_ascii=False)))
    jobs = request.app.state.jobs
    job_id = jobs.create(conn, tenant["id"], "ingest_document", doc_id)
    jobs.submit(job_id)
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return {"duplicate": False, "document": _summary(conn, request, row)}


@router.get("/v1/documents")
def list_documents(request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    rows = conn.execute("SELECT * FROM documents WHERE tenant_id = ? ORDER BY created_at DESC", (tenant["id"],)).fetchall()
    return {"documents": [_summary(conn, request, r) for r in rows]}


@router.get("/v1/documents/{document_id}")
def get_document(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    d = _doc_or_404(conn, document_id, tenant["id"])
    token = request.app.state.storage.sign(d["tenant_id"], d["id"])
    pages = [{
        "page": p["page_no"], "label": p["label"], "lang": p["lang"], "page_type": p["page_type"], "summary": p["summary"],
        "flags": json.loads(p["flags"]), "is_scanned": bool(p["is_scanned"]), "quality": p["quality"], "width": p["width"], "height": p["height"],
        "thumb_url": _image_url(d["id"], p["page_no"], "thumb", token), "image_url": _image_url(d["id"], p["page_no"], "page", token),
        "text": p["text"],
    } for p in conn.execute("SELECT * FROM pages WHERE document_id = ? ORDER BY page_no", (d["id"],))]
    lessons = conn.execute("SELECT * FROM lessons WHERE document_id = ? ORDER BY ord", (d["id"],)).fetchall()
    units = [{
        "id": u["id"], "ord": u["ord"], "title": u["title"], "start_page": u["start_page"], "end_page": u["end_page"],
        "lessons": [{"id": l["id"], "ord": l["ord"], "title": l["title"], "start_page": l["start_page"], "end_page": l["end_page"]} for l in lessons if l["unit_id"] == u["id"]],
    } for u in conn.execute("SELECT * FROM units WHERE document_id = ? ORDER BY ord", (d["id"],))]
    return {**_summary(conn, request, d), "image_token": token, "identity_meta": json.loads(d["identity_meta"] or "{}"),
            "outline_meta": json.loads(d["outline_meta"] or "{}"), "pages": pages, "outline": units}


@router.get("/v1/documents/{document_id}/pages/{page_no}")
def get_page(document_id: str, page_no: int, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc_or_404(conn, document_id, tenant["id"])
    p = conn.execute("SELECT * FROM pages WHERE document_id = ? AND page_no = ?", (document_id, page_no)).fetchone()
    if p is None:
        raise HTTPException(404, "Page not found")
    blocks = [{"id": b["id"], "kind": b["kind"], "level": b["level"], "lang": b["lang"], "text": b["text"], "bbox": json.loads(b["bbox"]), "meta": json.loads(b["meta"])}
              for b in conn.execute("SELECT * FROM blocks WHERE document_id = ? AND page_no = ? ORDER BY ord", (document_id, page_no))]
    return {"page": p["page_no"], "label": p["label"], "width": p["width"], "height": p["height"], "lang": p["lang"], "summary": p["summary"],
            "page_type": p["page_type"], "flags": json.loads(p["flags"]), "summary_meta": json.loads(p["summary_meta"] or "{}"), "blocks": blocks}


@router.get("/v1/documents/{document_id}/pages/{page_no}/image")
def page_image(document_id: str, page_no: int, request: Request, exp: int, sig: str, size: str = Query("thumb", pattern="^(thumb|page)$"),
               conn: sqlite3.Connection = Depends(get_db)):
    # Authorised by the signed URL (an <img> cannot send the API key); the signature binds tenant + document + expiry.
    d = conn.execute("SELECT tenant_id FROM documents WHERE id = ?", (document_id,)).fetchone()
    storage = request.app.state.storage
    if d is None or not storage.verify(d["tenant_id"], document_id, exp, sig):
        raise HTTPException(403, "Invalid or expired image link")
    path = storage.page_image(d["tenant_id"], document_id, page_no, size)
    if not path.exists():
        raise HTTPException(404, "Image not rendered yet")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/v1/documents/{document_id}/search")
def search_document(document_id: str, q: str = Query(..., min_length=1, max_length=200), limit: int = Query(10, ge=1, le=50),
                    tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc_or_404(conn, document_id, tenant["id"])
    return {"query": q, "results": search(conn, tenant["id"], document_id, q, limit)}


@router.delete("/v1/documents/{document_id}", status_code=204)
def delete_document(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc_or_404(conn, document_id, tenant["id"])
    running = conn.execute("SELECT 1 FROM jobs WHERE document_id = ? AND status IN ('queued', 'running')", (document_id,)).fetchone()
    if running:
        raise HTTPException(409, "Document is still being processed")
    with conn:
        conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))  # explicit so the FTS delete trigger runs
        conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    request.app.state.storage.delete_document(tenant["id"], document_id)


@router.get("/v1/jobs/{job_id}")
def get_job(job_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    from ..knowledge.pipeline import KNOWLEDGE_STEPS
    from ..studio.pipeline import STUDIO_STEPS

    kind = conn.execute("SELECT kind FROM jobs WHERE id = ? AND tenant_id = ?", (job_id, tenant["id"])).fetchone()
    view = kind and job_view(conn, job_id, tenant["id"], {"studio": STUDIO_STEPS, "knowledge": KNOWLEDGE_STEPS}.get(kind[0], INGEST_STEPS))
    if view is None:
        raise HTTPException(404, "Job not found")
    return view


@router.get("/v1/jobs/{job_id}/events")
def get_job_events(job_id: str, after: int = Query(0, ge=0), tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    if conn.execute("SELECT 1 FROM jobs WHERE id = ? AND tenant_id = ?", (job_id, tenant["id"])).fetchone() is None:
        raise HTTPException(404, "Job not found")
    rows = conn.execute("SELECT id, ts, step, kind, data FROM job_events WHERE job_id = ? AND id > ? ORDER BY id LIMIT 1000", (job_id, after)).fetchall()
    return {"events": [{"id": r["id"], "ts": r["ts"], "step": r["step"], "kind": r["kind"], "data": json.loads(r["data"])} for r in rows]}


@router.post("/v1/jobs/{job_id}/retry", status_code=202)
def retry_job(job_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT status FROM jobs WHERE id = ? AND tenant_id = ?", (job_id, tenant["id"])).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found")
    if row["status"] != "failed":
        raise HTTPException(409, f"Only failed jobs can be retried (status: {row['status']})")
    request.app.state.jobs.retry(conn, job_id)
    return {"id": job_id, "status": "queued"}
