"""/v1/documents and /v1/jobs — E03 Document Intelligence endpoints (tenant-scoped)."""
import hashlib
import json
import os
import re
import sqlite3
import uuid

import pymupdf
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from ..auth import current_tenant
from ..db import get_db
from ..jobs import job_view
from ..gateway.api import policy_of
from ..text import script_lang
from .estimate import OUTPUTS, estimate
from .exports import EXPORTS, build as build_export, slug
from .pipeline import INGEST_STEPS, articles, search

router = APIRouter(tags=["documents"])
MAX_PAGE_PT = 14400  # the PDF format's own page-size limit (200 in)
_ACTIVE = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFile|RichMedia|SubmitForm|ImportData)\b")


# Attachments and scripts are common in ordinary PDFs (PDF/A-3 archives, e-invoices, forms): they are removed on upload.
# Actions that launch programs, submit or import data, or play rich media have no place in a book: such files are refused.
STRIPPED, REFUSED = {"JavaScript", "JS", "EmbeddedFile"}, {"Launch", "RichMedia", "SubmitForm", "ImportData"}


def active_content(pdf) -> set[str]:
    """The kinds of active content found in the PDF's objects."""
    found = set()
    for xref in range(1, pdf.xref_length()):
        try:
            found |= {m.decode() for m in _ACTIVE.findall(pdf.xref_object(xref, compressed=True).encode("latin-1", "replace"))}
        except Exception:  # unreadable object: not active content by itself
            continue
    return found
AUDIENCES = ("child", "student", "general", "professional")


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
        "audience": d["audience"], "outputs": json.loads(d["options"]).get("outputs", ["activities"]),
        "created_at": d["created_at"],
    }


async def _read_pdf(request: Request, file: UploadFile) -> tuple[bytes, int, dict, int, str, str]:
    """Validated upload: (bytes to store, page count, PDF metadata, characters of text, main language, sha256 of the original file)."""
    s = request.app.state.settings
    data = await file.read(s.max_upload_bytes + 1)
    if len(data) > s.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {s.max_upload_bytes // (1024 * 1024)} MB")
    if not data.startswith(b"%PDF-"):  # content sniffing; the client's filename and content-type are not trusted
        raise HTTPException(415, "Only PDF files are supported")
    original = hashlib.sha256(data).hexdigest()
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
        if any(max(p.rect.width, p.rect.height) > MAX_PAGE_PT for p in pdf):  # absurd page sizes make rendering explode
            raise HTTPException(422, "A page of this PDF is too large")
        active = active_content(pdf)
        if active & REFUSED:  # quarantine policy (PDF-08)
            raise HTTPException(422, f"PDFs that can launch programs or send data are not accepted ({', '.join(sorted(active & REFUSED))})")
        if active & STRIPPED:  # keep the document, drop what could run or ride along with it; only the cleaned copy is stored
            pdf.scrub(attached_files=True, embedded_files=True, javascript=True, clean_pages=False, hidden_text=False, metadata=False, redactions=False,
                      remove_links=False, reset_fields=False, reset_responses=False, thumbnails=False, xml_metadata=False)
            data = pdf.tobytes(garbage=3, deflate=True)
            pdf.close()
            pdf = pymupdf.open(stream=data, filetype="pdf")
            if active_content(pdf) & (STRIPPED | REFUSED):
                raise HTTPException(422, "Active content could not be removed from this PDF")
            pdf_meta["removed_on_upload"] = sorted({"JavaScript" if k == "JS" else k for k in active & STRIPPED})
        text = "".join(page.get_text() for page in pdf)
    finally:
        pdf.close()
    return data, page_count, pdf_meta, len(text), script_lang(text) or "en", original


@router.post("/v1/documents/estimate")
async def estimate_document(request: Request, file: UploadFile, tenant=Depends(current_tenant)):
    """What processing would cost and how long it would take, per output, before anything is stored (Recording 3)."""
    _, pages, _, chars, lang, _ = await _read_pdf(request, file)
    return estimate(request.app.state.gateway, policy_of(tenant), pages, chars, lang)


@router.post("/v1/documents", status_code=202)
async def upload(request: Request, file: UploadFile, audience: str = Form("student"), outputs: str = Form("activities"),
                 tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Upload a PDF. `audience` sets the tone; `outputs` (comma-separated: activities, knowledge, lesson_videos, book_video, dialogues)
    are made after the document is understood."""
    chosen = [o.strip() for o in outputs.split(",") if o.strip() and o.strip() != "none"]  # "none": understand the document only
    if audience not in AUDIENCES or any(o not in OUTPUTS for o in chosen):
        raise HTTPException(422, f"audience must be one of {AUDIENCES}; outputs must be among {OUTPUTS}")
    active = conn.execute("SELECT COUNT(*) FROM documents WHERE tenant_id = ? AND status = 'processing'", (tenant["id"],)).fetchone()[0]
    if active >= int(os.environ.get("MAX_ACTIVE_DOCUMENTS", "3")):  # one GPU, one worker: keep the queue fair between tenants
        raise HTTPException(429, "Too many documents are being processed for this account; try again when one finishes")
    data, page_count, pdf_meta, _, _, digest = await _read_pdf(request, file)  # the original's hash: the same file is the same document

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
        conn.execute("INSERT INTO documents (id, tenant_id, filename, sha256, size_bytes, page_count, pdf_meta, audience, options) VALUES (?,?,?,?,?,?,?,?,?)",
                     (doc_id, tenant["id"], filename, digest, len(data), page_count, json.dumps(pdf_meta, ensure_ascii=False), audience, json.dumps({"outputs": chosen})))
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


@router.get("/v1/documents/{document_id}/articles")
def list_articles(document_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """The document's legal articles in order ("Article 5", "المادة 13"), each with its title and page: the index of Recording 3."""
    _doc_or_404(conn, document_id, tenant["id"])
    return {"articles": [{k: a[k] for k in ("number", "label", "title", "page", "page_label")} for a in articles(conn, document_id)]}


@router.get("/v1/documents/{document_id}/exports")
def list_exports(document_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Files to download (Recording 3, "Files"): the document exports, plus each ready video (MP4) and dialogue (MP3)."""
    d = _doc_or_404(conn, document_id, tenant["id"])
    storage = request.app.state.storage
    t = storage.sign(d["tenant_id"], f"exports:{document_id}")
    files = [{"name": n, "label": label, "url": f"/v1/documents/{document_id}/exports/{n}?exp={t['exp']}&sig={t['sig']}"} for n, label in EXPORTS.items()]
    for m in conn.execute("SELECT id, kind, title, outputs FROM media WHERE document_id = ? AND status = 'ready'", (document_id,)):
        mt = storage.sign(d["tenant_id"], "media:" + m["id"])
        outputs = json.loads(m["outputs"])
        for f in [v["file"] for v in outputs.get("videos", {}).values()] + ([outputs["audio"]["file"]] if "audio" in outputs else []):
            files.append({"name": f, "label": f"{m['title']} ({f.rsplit('.', 1)[1].upper()})", "url": f"/v1/media/{m['id']}/files/{f}?exp={mt['exp']}&sig={mt['sig']}",
                          "media_id": m["id"], "kind": m["kind"]})
    return {"files": files}


@router.get("/v1/documents/{document_id}/exports/{name}")
def get_export(document_id: str, name: str, request: Request, exp: int, sig: str, conn: sqlite3.Connection = Depends(get_db)):
    d = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    storage = request.app.state.storage
    if d is None or not storage.verify(d["tenant_id"], f"exports:{document_id}", exp, sig):
        raise HTTPException(403, "Invalid or expired link")
    if name not in EXPORTS:  # allow-list: no path traversal
        raise HTTPException(404, "Unknown export")
    path = build_export(conn, storage, dict(d), name)
    ext = name.rsplit(".", 1)[1]
    media = {"zip": "application/zip", "md": "text/markdown; charset=utf-8", "json": "application/json", "pdf": "application/pdf"}[ext]
    stem = slug(d["title"] or d["filename"].rsplit(".", 1)[0])
    return FileResponse(path, media_type=media, filename=f"{stem}-{name}")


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
