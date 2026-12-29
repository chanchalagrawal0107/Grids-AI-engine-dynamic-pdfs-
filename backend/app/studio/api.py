"""E05 Studio endpoints: narration (TTS), lesson/book videos and two-voice dialogues. All tenant-scoped."""
import json
import re
import sqlite3
import uuid
from collections import Counter
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..auth import current_tenant
from ..db import get_db
from ..gateway.api import policy_of
from ..text import script_lang
from . import voice as V
from .pipeline import ASPECT_KEY, queue

router = APIRouter(tags=["studio"])
_FILE = re.compile(r"^(video-(16x9|9x16|1x1)\.mp4|captions\.(srt|vtt)|dialogue\.mp3)$")
_TYPES = {".mp4": "video/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".srt": "application/x-subrip", ".vtt": "text/vtt"}


class TtsIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    lang: Literal["ar", "en"] | None = None
    voice: Literal["hala", "zaid"] = "hala"


class MediaIn(BaseModel):
    kind: Literal["lesson_video", "book_video", "dialogue"]
    scope_id: str | None = None
    lang: Literal["ar", "en"] | None = None


class RenderIn(BaseModel):
    aspect: Literal["16:9", "9:16", "1:1"]


def _signed(request: Request, tenant_id: str, subject: str) -> str:
    t = request.app.state.storage.sign(tenant_id, subject)
    return f"exp={t['exp']}&sig={t['sig']}"


# ----------------------------------------------------------------------------- narration


@router.post("/v1/tts")
def tts(body: TtsIn, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Narration audio + word timings, generated on first play and cached (R1-15). Sync: FastAPI runs it in the threadpool."""
    lang = body.lang or script_lang(body.text) or "en"
    s = request.app.state
    asset = V.speak(s.gateway, s.storage, conn, policy_of(tenant), body.text, lang, body.voice, request.state.request_id)
    return {**asset, "url": f"/v1/audio/{asset['id']}?{_signed(request, tenant['id'], 'audio:' + asset['id'])}"}


@router.get("/v1/audio/{asset_id}")
def audio(asset_id: str, request: Request, exp: int, sig: str, conn: sqlite3.Connection = Depends(get_db)):
    # Signed like page images: <audio> cannot send the API key. Cached on the device after the first play.
    row = conn.execute("SELECT tenant_id, format FROM audio_assets WHERE id = ?", (asset_id,)).fetchone()
    storage = request.app.state.storage
    if row is None or not storage.verify(row["tenant_id"], "audio:" + asset_id, exp, sig):
        raise HTTPException(403, "Invalid or expired audio link")
    return FileResponse(storage.audio_file(row["tenant_id"], asset_id, row["format"]), media_type=_TYPES["." + row["format"]],
                        headers={"Cache-Control": "private, max-age=86400"})


# ----------------------------------------------------------------------------- videos and dialogues


def _doc(conn, document_id: str, tenant_id: str):
    d = conn.execute("SELECT * FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id)).fetchone()
    if d is None:
        raise HTTPException(404, "Document not found")
    return d


def _media(conn, media_id: str, tenant_id: str):
    m = conn.execute("SELECT * FROM media WHERE id = ? AND tenant_id = ?", (media_id, tenant_id)).fetchone()
    if m is None:
        raise HTTPException(404, "Media not found")
    return m


def _busy(conn, m) -> bool:
    return m["job_id"] is not None and conn.execute("SELECT 1 FROM jobs WHERE id = ? AND status IN ('queued', 'running')", (m["job_id"],)).fetchone() is not None


def _summary(m) -> dict:
    out = json.loads(m["outputs"])
    return {"id": m["id"], "document_id": m["document_id"], "kind": m["kind"], "scope_id": m["scope_id"], "lang": m["lang"], "title": m["title"],
            "status": m["status"], "job_id": m["job_id"], "aspects": json.loads(m["aspects"]), "duration_ms": out.get("duration_ms"),
            "score": json.loads(m["verify"])["score"] if m["verify"] else None, "updated_at": m["updated_at"]}


@router.get("/v1/documents/{document_id}/media")
def list_media(document_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    return {"media": [_summary(m) for m in conn.execute("SELECT * FROM media WHERE document_id = ? ORDER BY created_at", (document_id,))]}


@router.post("/v1/documents/{document_id}/media", status_code=202)
def create_media(document_id: str, body: MediaIn, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Make a lesson video, the book overview video, or a two-voice dialogue (whole book or one unit). Idempotent per scope and language."""
    d = _doc(conn, document_id, tenant["id"])
    if body.kind == "lesson_video":
        if not body.scope_id:
            raise HTTPException(422, "scope_id (a lesson id) is required for a lesson video")
        rng = conn.execute("SELECT start_page, end_page FROM lessons WHERE id = ? AND document_id = ?", (body.scope_id, document_id)).fetchone()
    elif body.scope_id:
        if body.kind == "book_video":
            raise HTTPException(422, "A book video covers the whole book: omit scope_id")
        rng = conn.execute("SELECT start_page, end_page FROM units WHERE id = ? AND document_id = ?", (body.scope_id, document_id)).fetchone()
    else:
        rng = (1, d["page_count"]) if d["outline_meta"] else None
    if rng is None:
        raise HTTPException(404 if body.scope_id else 409, "Lesson or unit not found" if body.scope_id else "The book has not been understood yet")
    langs = Counter(r[0] for r in conn.execute("SELECT lang FROM pages WHERE document_id = ? AND page_no BETWEEN ? AND ? AND lang IS NOT NULL", (document_id, *rng)))
    lang = body.lang or (langs.most_common(1)[0][0] if langs else "en")
    m = conn.execute("SELECT * FROM media WHERE document_id = ? AND kind = ? AND scope_id IS ? AND lang = ?", (document_id, body.kind, body.scope_id, lang)).fetchone()
    if m is not None and (m["status"] == "ready" or _busy(conn, m)):
        return _summary(m)
    if m is None:
        media_id = str(uuid.uuid4())
        with conn:
            conn.execute("INSERT INTO media (id, tenant_id, document_id, kind, scope_id, lang) VALUES (?,?,?,?,?,?)",
                         (media_id, tenant["id"], document_id, body.kind, body.scope_id, lang))
    else:
        media_id = m["id"]  # failed earlier: resume from the last finished step
    queue(request.app.state, conn, media_id, tenant["id"], document_id)
    return _summary(_media(conn, media_id, tenant["id"]))


@router.get("/v1/media/{media_id}")
def get_media(media_id: str, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Everything about one video or dialogue: script, verifier report, scenes with timings and provenance, signed file links (= project JSON)."""
    m = _media(conn, media_id, tenant["id"])
    q = _signed(request, tenant["id"], "media:" + media_id)
    outputs = json.loads(m["outputs"])
    files = {k: f"/v1/media/{media_id}/files/{name}?{q}" for k, name in
             [*((a, v["file"]) for a, v in outputs.get("videos", {}).items()), *outputs.get("captions", {}).items(),
              *([("audio", outputs["audio"]["file"])] if "audio" in outputs else [])]}
    timing = {t["n"]: t for t in outputs.get("turns") or outputs.get("scenes") or []}
    scenes = []
    for s in conn.execute("SELECT s.*, a.duration_ms, a.marks, a.marks_estimated FROM media_scenes s LEFT JOIN audio_assets a ON a.id = s.audio_id "
                          "WHERE s.media_id = ? ORDER BY s.n", (media_id,)):
        scenes.append({"n": s["n"], "kind": s["kind"], "speaker": s["speaker"], "narration": s["narration"], "data": json.loads(s["data"]),
                       "status": s["status"], "error": s["error"], "duration_ms": s["duration_ms"], "marks": json.loads(s["marks"]) if s["marks"] else [],
                       "marks_estimated": bool(s["marks_estimated"]), "start_ms": timing.get(s["n"], {}).get("start_ms"),
                       "audio_url": f"/v1/audio/{s['audio_id']}?{_signed(request, tenant['id'], 'audio:' + s['audio_id'])}" if s["audio_id"] else None})
    return {**_summary(m), "script": json.loads(m["script"] or "null"), "verify": json.loads(m["verify"] or "null"), "meta": json.loads(m["meta"]),
            "outputs": {k: v for k, v in outputs.items() if k not in ("turns", "scenes")}, "files": files, "scenes": scenes}


@router.post("/v1/media/{media_id}/scenes/{n}/retry", status_code=202)
def retry_scene(media_id: str, n: int, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Voice and render one scene again; finished scenes are reused, so nothing else is re-rendered (PDF-12)."""
    m = _media(conn, media_id, tenant["id"])
    if _busy(conn, m):
        raise HTTPException(409, "This video or dialogue is being made right now")
    if conn.execute("SELECT 1 FROM media_scenes WHERE media_id = ? AND n = ?", (media_id, n)).fetchone() is None:
        raise HTTPException(404, "Scene not found")
    out_dir = request.app.state.storage.media_dir(m["tenant_id"], m["document_id"], media_id)
    for key in ASPECT_KEY.values():
        (out_dir / key / f"scene-{n:02d}.mp4").unlink(missing_ok=True)
        (out_dir / f"video-{key}.mp4").unlink(missing_ok=True)
    (out_dir / "dialogue.mp3").unlink(missing_ok=True)
    with conn:
        conn.execute("UPDATE media_scenes SET status = 'pending', error = NULL, audio_id = NULL WHERE media_id = ? AND n = ?", (media_id, n))
    queue(request.app.state, conn, media_id, tenant["id"], m["document_id"])
    return _summary(_media(conn, media_id, tenant["id"]))


@router.post("/v1/media/{media_id}/render", status_code=202)
def render_aspect(media_id: str, body: RenderIn, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Add a 9:16 or 1:1 version of a video; only that aspect's scenes are rendered."""
    m = _media(conn, media_id, tenant["id"])
    if m["kind"] == "dialogue":
        raise HTTPException(422, "Dialogues are audio only")
    aspects = json.loads(m["aspects"])
    if body.aspect in aspects and (m["status"] != "failed"):
        return _summary(m)
    if _busy(conn, m):
        raise HTTPException(409, "This video is being made right now")
    with conn:
        conn.execute("UPDATE media SET aspects = ? WHERE id = ?", (json.dumps(sorted(set(aspects) | {body.aspect})), media_id))
    queue(request.app.state, conn, media_id, tenant["id"], m["document_id"])
    return _summary(_media(conn, media_id, tenant["id"]))


@router.get("/v1/media/{media_id}/files/{name}")
def media_file(media_id: str, name: str, request: Request, exp: int, sig: str, conn: sqlite3.Connection = Depends(get_db)):
    m = conn.execute("SELECT tenant_id, document_id FROM media WHERE id = ?", (media_id,)).fetchone()
    storage = request.app.state.storage
    if m is None or not storage.verify(m["tenant_id"], "media:" + media_id, exp, sig):
        raise HTTPException(403, "Invalid or expired link")
    path = storage.media_dir(m["tenant_id"], m["document_id"], media_id) / name
    if not _FILE.match(name) or not path.exists():  # allow-list: no path traversal, no intermediate files
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type=_TYPES[path.suffix], headers={"Cache-Control": "private, max-age=3600"})
