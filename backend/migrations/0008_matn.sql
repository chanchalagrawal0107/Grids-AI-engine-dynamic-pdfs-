-- Matn mode (Recording 3): article-level citations and the outputs chosen at upload.

-- The article ("Article 5", "المادة 13") a chunk belongs to, for citations like "Article 5 · page 4".
ALTER TABLE chunks ADD COLUMN article TEXT;

-- Chosen at upload, after seeing the estimate: {"outputs": [...]}; the finished ingest queues them.
ALTER TABLE documents ADD COLUMN options TEXT NOT NULL DEFAULT '{}';

-- Interactive explainers (calculator, rule checker, comparison, decision flow) are knowledge items too.
-- Own table: SQLite cannot widen the CHECK constraint on knowledge.kind in place.
CREATE TABLE explainers (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    unit_id         TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('calculator', 'rule_check', 'comparison', 'decision')),
    lang            TEXT NOT NULL,
    spec            TEXT NOT NULL,     -- JSON, validated: formulas as expression trees, every number cited
    citations       TEXT NOT NULL,     -- JSON [{article, page, label}]
    review          TEXT NOT NULL DEFAULT 'unreviewed' CHECK (review IN ('unreviewed', 'approved', 'rejected')),
    review_note     TEXT,
    meta            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX explainers_doc ON explainers (document_id, unit_id);
