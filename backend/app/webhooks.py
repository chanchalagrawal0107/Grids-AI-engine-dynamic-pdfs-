"""Signed job webhooks (PDF-13): when a job finishes, POST a JSON event to the tenant's URL.

Signature: X-Grids-Signature: t=<unix time>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>. Receivers recompute it and
reject old timestamps. Private, loopback and link-local addresses are refused (SSRF), at setup and before every
attempt (DNS can change), unless WEBHOOK_ALLOW_PRIVATE=1 (local development only).
"""
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import sqlite3
import threading
import time
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import current_tenant
from .db import connect, get_db

log = logging.getLogger("grids.webhooks")
router = APIRouter(tags=["webhooks"])
ATTEMPTS, BACKOFF_S, TIMEOUT_S = 3, (0.5, 2.0), 5


def url_problem(url: str) -> str | None:
    """None if the URL may receive webhooks, else why not."""
    u = urlparse(url)
    if u.scheme not in ("https", "http") or not u.hostname:
        return "the URL must be http(s)://host/…"
    if os.environ.get("WEBHOOK_ALLOW_PRIVATE") == "1":
        return None
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        return "the host does not resolve"
    for a in addrs:
        ip = ipaddress.ip_address(a.split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return "the host resolves to a private or local address"
    return None


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


def deliver(db_path, tenant_id: str, url: str, secret: str, event: dict, client: httpx.Client | None = None) -> None:
    body = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
    status, error, attempts = None, None, 0
    for attempts in range(1, ATTEMPTS + 1):
        problem = url_problem(url)
        if problem:
            error = problem
            break
        ts = int(time.time())
        try:
            r = (client or httpx).post(url, content=body, timeout=TIMEOUT_S, headers={
                "Content-Type": "application/json", "User-Agent": "grids-webhooks/1", "X-Grids-Event": event["event"], "X-Grids-Signature": sign(secret, ts, body)})
            status, error = r.status_code, None if r.status_code < 300 else f"HTTP {r.status_code}"
            if r.status_code < 500 and r.status_code != 429:  # done, or a client error a retry won't fix
                break
        except httpx.HTTPError as e:
            error = type(e).__name__
        if attempts < ATTEMPTS:
            time.sleep(BACKOFF_S[attempts - 1])
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("INSERT INTO webhook_deliveries (tenant_id, event, job_id, status_code, attempts, error) VALUES (?,?,?,?,?,?)",
                         (tenant_id, event["event"], event["job"]["id"], status, attempts, error))
    finally:
        conn.close()
    if error:
        log.warning("webhook tenant=%s event=%s failed after %s attempts: %s", tenant_id, event["event"], attempts, error)


def notify(db_path, job: dict, status: str, error: str | None) -> threading.Thread | None:
    """JobRunner listener: queue a delivery if the tenant has a webhook. Delivery runs on its own thread (never blocks jobs)."""
    conn = connect(db_path)
    try:
        t = conn.execute("SELECT webhook_url, webhook_secret FROM tenants WHERE id = ?", (job["tenant_id"],)).fetchone()
    finally:
        conn.close()
    if not t or not t["webhook_url"]:
        return None
    event = {"event": f"job.{status}", "created_at": int(time.time()), "document_id": job["document_id"],
             "job": {"id": job["id"], "kind": job["kind"], "status": status, "error": error}}
    th = threading.Thread(target=deliver, args=(db_path, job["tenant_id"], t["webhook_url"], t["webhook_secret"], event), daemon=True)
    th.start()
    return th


class WebhookIn(BaseModel):
    url: str = Field(min_length=8, max_length=500)


@router.put("/v1/me/webhook")
def set_webhook(body: WebhookIn, tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    """Set the URL that receives job.succeeded / job.failed events. Returns a new signing secret, shown only now."""
    problem = url_problem(body.url)
    if problem:
        raise HTTPException(422, f"Webhook URL refused: {problem}")
    secret = "whsec_" + secrets.token_urlsafe(32)
    with conn:
        conn.execute("UPDATE tenants SET webhook_url = ?, webhook_secret = ? WHERE id = ?", (body.url, secret, tenant["id"]))
    return {"url": body.url, "secret": secret}


@router.get("/v1/me/webhook")
def get_webhook(tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    url = conn.execute("SELECT webhook_url FROM tenants WHERE id = ?", (tenant["id"],)).fetchone()[0]
    rows = conn.execute("SELECT event, job_id, status_code, attempts, error, created_at FROM webhook_deliveries WHERE tenant_id = ? ORDER BY id DESC LIMIT 20",
                        (tenant["id"],)).fetchall()
    return {"url": url, "deliveries": [dict(r) for r in rows]}


@router.delete("/v1/me/webhook", status_code=204)
def delete_webhook(tenant=Depends(current_tenant), conn: sqlite3.Connection = Depends(get_db)):
    with conn:
        conn.execute("UPDATE tenants SET webhook_url = NULL, webhook_secret = NULL WHERE id = ?", (tenant["id"],))
