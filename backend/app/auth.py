"""Bearer API key -> tenant. Every tenant-scoped query filters by the returned tenant id."""
import hashlib
import secrets
import sqlite3
import uuid

from fastapi import Depends, HTTPException, Request

from .db import get_db


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_tenant(conn: sqlite3.Connection, name: str) -> tuple[str, str]:
    """Returns (tenant_id, plaintext_key). The key is shown once and never stored."""
    tenant_id, key = str(uuid.uuid4()), "gk_" + secrets.token_urlsafe(32)
    with conn:
        conn.execute("INSERT INTO tenants (id, name, api_key_hash) VALUES (?, ?, ?)", (tenant_id, name, hash_key(key)))
    return tenant_id, key


TENANT_COLUMNS = "id, name, ai_allow_override, ai_providers, monthly_budget_usd, monthly_token_quota"


def current_tenant(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> sqlite3.Row:
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not key:
        raise HTTPException(401, "Missing bearer API key", headers={"WWW-Authenticate": "Bearer"})
    row = conn.execute(f"SELECT {TENANT_COLUMNS} FROM tenants WHERE api_key_hash = ?", (hash_key(key.strip()),)).fetchone()
    if row is None:
        raise HTTPException(401, "Invalid API key", headers={"WWW-Authenticate": "Bearer"})
    return row
