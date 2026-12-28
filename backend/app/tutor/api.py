"""Tutor endpoints: sessions, streamed answers (SSE) and history. Plus the document audience setting."""
import json
import sqlite3
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import current_tenant
from ..db import connect, get_db
from ..gateway.api import sse
from .chat import answer

router = APIRouter(tags=["tutor"])


class SessionIn(BaseModel):
    learner: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{8,64}$")


class AskIn(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    page: int | None = Field(None, ge=1)
    stream: bool = True


class AudienceIn(BaseModel):
    audience: Literal["child", "student", "general", "professional"]


def _session(conn, session_id: str, tenant_id: str):
    s = conn.execute("SELECT * FROM tutor_sessions WHERE id = ? AND tenant_id = ?", (session_id, tenant_id)).fetchone()
    if s is None:
        raise HTTPException(404, "Session not found")
    return s


def _doc(conn, document_id: str, tenant_id: str):
    if conn.execute("SELECT 1 FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id)).fetchone() is None:
        raise HTTPException(404, "Document not found")


@router.post("/v1/documents/{document_id}/tutor/sessions", status_code=201)
def create_session(document_id: str, body: SessionIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    sid = str(uuid.uuid4())
    with conn:
        conn.execute("INSERT INTO tutor_sessions (id, tenant_id, document_id, learner_id) VALUES (?,?,?,?)", (sid, tenant["id"], document_id, body.learner))
    return {"id": sid, "document_id": document_id}


@router.get("/v1/tutor/sessions/{session_id}")
def get_session(session_id: str, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    s = _session(conn, session_id, tenant["id"])
    msgs = [{"id": m["id"], "role": m["role"], "content": m["content"], "citations": json.loads(m["citations"]), "meta": json.loads(m["meta"]),
             "created_at": m["created_at"]} for m in conn.execute("SELECT * FROM tutor_messages WHERE session_id = ? ORDER BY id", (session_id,))]
    return {"id": s["id"], "document_id": s["document_id"], "messages": msgs}


@router.post("/v1/tutor/sessions/{session_id}/messages")
def ask(session_id: str, body: AskIn, request: Request, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Streams `sources`, `delta`… and `done` events (text/event-stream); `stream: false` returns the final message as JSON."""
    s = _session(conn, session_id, tenant["id"])

    def events():  # own connection: the request-scoped one may be closed before a streamed body finishes
        own = connect(request.app.state.settings.db_path)
        try:
            yield from answer(request.app.state.gateway, own, tenant, s, body.content.strip(), body.page, request.state.request_id)
        finally:
            own.close()

    events = events()
    if body.stream:
        return sse(events)
    final = None
    for e in events:
        if e["type"] == "error":
            raise HTTPException(502, e["message"])
        if e["type"] == "done":
            final = e["message"]
    return final


@router.patch("/v1/documents/{document_id}")
def set_audience(document_id: str, body: AudienceIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    _doc(conn, document_id, tenant["id"])
    with conn:
        conn.execute("UPDATE documents SET audience = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (body.audience, document_id))
    return {"id": document_id, "audience": body.audience}
