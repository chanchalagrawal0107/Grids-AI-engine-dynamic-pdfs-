-- Pilot readiness: per-tenant budgets (PDF-03/17) and signed webhooks (PDF-13).

-- Hard caps per calendar month (UTC). NULL = no cap. Tokens also cover local models, which have no price.
ALTER TABLE tenants ADD COLUMN monthly_budget_usd REAL;
ALTER TABLE tenants ADD COLUMN monthly_token_quota INTEGER;

-- Job notifications. The secret signs each delivery (X-Grids-Signature); it is shown once when set.
ALTER TABLE tenants ADD COLUMN webhook_url TEXT;
ALTER TABLE tenants ADD COLUMN webhook_secret TEXT;

CREATE TABLE webhook_deliveries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id       TEXT NOT NULL,
    event           TEXT NOT NULL,
    job_id          TEXT,
    status_code     INTEGER,           -- last HTTP status, NULL when no response
    attempts        INTEGER NOT NULL,
    error           TEXT,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX webhook_deliveries_tenant ON webhook_deliveries (tenant_id, id);
