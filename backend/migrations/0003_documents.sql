-- E03 Document Intelligence. Every row carries tenant_id; queries always filter by it.

CREATE TABLE documents (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL REFERENCES tenants(id),
    filename        TEXT NOT NULL,
    sha256          TEXT NOT NULL,
    size_bytes      INTEGER NOT NULL,
    page_count      INTEGER NOT NULL,
    status          TEXT NOT NULL DEFAULT 'processing' CHECK (status IN ('processing', 'ready', 'needs_review', 'failed')),
    title           TEXT,
    title_alt       TEXT,
    subject_en      TEXT,
    subject_ar      TEXT,
    grade           INTEGER,
    part            INTEGER,
    languages       TEXT,              -- JSON array, e.g. ["en","ar"]
    identity_meta   TEXT,              -- JSON: source (llm|heuristic), model, prompt_version, request_id
    outline_meta    TEXT,              -- JSON: source (llm|heuristic), model, prompt_version, rejected_reason
    pdf_meta        TEXT,              -- JSON: PDF metadata dictionary
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant_id, sha256)         -- re-uploading the same file is idempotent
);

CREATE TABLE pages (
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_no         INTEGER NOT NULL,  -- 1-based physical page
    tenant_id       TEXT NOT NULL,
    label           TEXT NOT NULL,     -- printed page label (i, ii, 1, 2 ...)
    width           REAL NOT NULL,
    height          REAL NOT NULL,
    lang            TEXT,
    is_scanned      INTEGER NOT NULL DEFAULT 0,
    quality         REAL NOT NULL,
    flags           TEXT NOT NULL DEFAULT '[]',  -- JSON array: scanned_no_text_layer, low_text_quality, summary_failed
    text            TEXT NOT NULL DEFAULT '',
    summary         TEXT,
    page_type       TEXT,
    summary_meta    TEXT,              -- JSON provenance of the summary
    PRIMARY KEY (document_id, page_no)
);

CREATE TABLE blocks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    page_no         INTEGER NOT NULL,
    ord             INTEGER NOT NULL,
    kind            TEXT NOT NULL,
    level           INTEGER,
    lang            TEXT,
    text            TEXT NOT NULL,
    bbox            TEXT NOT NULL,     -- JSON [x0, y0, x1, y1] in PDF points
    meta            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX blocks_page ON blocks (document_id, page_no, ord);

CREATE TABLE units (
    id              TEXT PRIMARY KEY,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    ord             INTEGER NOT NULL,
    title           TEXT NOT NULL,
    start_page      INTEGER NOT NULL,
    end_page        INTEGER NOT NULL
);

CREATE TABLE lessons (
    id              TEXT PRIMARY KEY,
    unit_id         TEXT NOT NULL REFERENCES units(id) ON DELETE CASCADE,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    ord             INTEGER NOT NULL,
    title           TEXT NOT NULL,
    start_page      INTEGER NOT NULL,
    end_page        INTEGER NOT NULL
);

CREATE TABLE chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    page_no         INTEGER NOT NULL,
    lesson_id       TEXT,
    ord             INTEGER NOT NULL,
    heading         TEXT NOT NULL DEFAULT '',
    text            TEXT NOT NULL,
    text_norm       TEXT NOT NULL,     -- app.text.search_norm(heading + text): diacritics/alef/ta-marbuta normalised
    bbox            TEXT NOT NULL
);
CREATE INDEX chunks_doc ON chunks (document_id, page_no);

CREATE VIRTUAL TABLE chunks_fts USING fts5(text_norm, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts (rowid, text_norm) VALUES (new.id, new.text_norm);
END;
CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts (chunks_fts, rowid, text_norm) VALUES ('delete', old.id, old.text_norm);
END;

CREATE TABLE jobs (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL REFERENCES tenants(id),
    document_id     TEXT REFERENCES documents(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    step            TEXT,
    error           TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,     -- epoch seconds (sub-second precision for replay timing)
    started_at      REAL,
    finished_at     REAL
);
CREATE INDEX jobs_document ON jobs (document_id, created_at);

CREATE TABLE job_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    ts              REAL NOT NULL,
    step            TEXT,
    kind            TEXT NOT NULL,
    data            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX job_events_job ON job_events (job_id, id);
