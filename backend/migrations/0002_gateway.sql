-- Per-tenant AI policy: overrides are opt-in; provider allow-list (comma-separated, NULL = all).
ALTER TABLE tenants ADD COLUMN ai_allow_override INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tenants ADD COLUMN ai_providers TEXT;

-- One row per model attempt (fallbacks share request_id). attempt = 0 means rejected before any model call.
-- Token counts / cost are NULL when the provider did not report them or no pricing is configured.
-- No prompt or completion text is ever stored here.
CREATE TABLE usage_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id       TEXT NOT NULL REFERENCES tenants(id),
    request_id      TEXT NOT NULL,
    attempt         INTEGER NOT NULL,
    task            TEXT NOT NULL,
    language        TEXT,
    provider        TEXT,
    model           TEXT,
    status          TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error_category  TEXT,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    duration_ms     INTEGER NOT NULL,
    cost_usd        REAL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX usage_logs_tenant_time ON usage_logs (tenant_id, created_at);
CREATE INDEX usage_logs_request ON usage_logs (request_id);
