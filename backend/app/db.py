"""SQLite connection + numbered SQL migrations (backend/migrations/NNNN_name.sql).

ponytail: SQLite for single-instance pilot; SQL kept portable so PostgreSQL + pgvector can replace it.
"""
import sqlite3
from pathlib import Path

from fastapi import Request

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    # One connection per request/job, used by one thread at a time; FastAPI may create it in a worker thread
    # and use it from the event loop (async endpoints), hence check_same_thread=False.
    conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply pending migrations in filename order; returns the names applied."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
    applied = []
    for f in sorted(MIGRATIONS.glob("*.sql")):
        if f.name in done:
            continue
        # executescript auto-commits, so wrap script + bookkeeping in one explicit transaction.
        name = f.name.replace("'", "''")
        try:
            conn.executescript(f"BEGIN;\n{f.read_text(encoding='utf-8')}\n;INSERT INTO schema_migrations (name) VALUES ('{name}');\nCOMMIT;")
        except Exception:
            conn.rollback()
            raise
        applied.append(f.name)
    return applied


def get_db(request: Request):
    """FastAPI dependency: one connection per request."""
    conn = connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()
