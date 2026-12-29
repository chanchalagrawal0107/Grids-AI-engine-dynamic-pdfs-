"""Usage metering. Every query is scoped by tenant_id."""
import sqlite3
from typing import Any

COLUMNS = ("tenant_id", "request_id", "attempt", "task", "language", "provider", "model", "status", "error_category", "input_tokens", "output_tokens", "duration_ms", "cost_usd", "characters", "media_seconds")


def record(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    with conn:
        conn.executemany(
            f"INSERT INTO usage_logs ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
            [tuple(r.get(c) for c in COLUMNS) for r in rows],
        )


def summary(conn: sqlite3.Connection, tenant_id: str, since: str | None = None, limit: int = 50) -> dict[str, Any]:
    where, args = "tenant_id = ?", [tenant_id]
    if since:
        where += " AND created_at >= ?"
        args.append(since)
    # SUM over all-NULL yields NULL: unknown stays unknown rather than becoming 0.
    totals = conn.execute(
        f"""SELECT COUNT(DISTINCT request_id) AS requests, COUNT(*) AS attempts,
                   SUM(status = 'ok') AS ok_attempts, SUM(status = 'error') AS error_attempts,
                   SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                   SUM(cost_usd) AS cost_usd, SUM(duration_ms) AS duration_ms,
                   SUM(characters) AS characters, SUM(media_seconds) AS media_seconds
            FROM usage_logs WHERE {where}""",
        args,
    ).fetchone()
    by_model = conn.execute(
        f"""SELECT provider, model, COUNT(*) AS attempts, SUM(status = 'ok') AS ok_attempts,
                   SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                   SUM(cost_usd) AS cost_usd, CAST(AVG(duration_ms) AS INTEGER) AS avg_duration_ms
            FROM usage_logs WHERE {where} AND model IS NOT NULL GROUP BY provider, model ORDER BY attempts DESC""",
        args,
    ).fetchall()
    recent = conn.execute(
        f"SELECT {', '.join(COLUMNS[1:])}, created_at FROM usage_logs WHERE {where} ORDER BY id DESC LIMIT ?",
        [*args, limit],
    ).fetchall()
    return {"totals": dict(totals), "by_model": [dict(r) for r in by_model], "recent": [dict(r) for r in recent]}
