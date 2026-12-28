-- E04 Learning Content & Games: page sections turned into activities, plus learner progress.

CREATE TABLE sections (
    id              TEXT PRIMARY KEY,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    page_no         INTEGER NOT NULL,
    ord             INTEGER NOT NULL,
    lesson_id       TEXT,
    kind            TEXT NOT NULL CHECK (kind IN ('dialogue', 'video', 'listen', 'game', 'quiz')),
    reason          TEXT NOT NULL,     -- rule that chose the kind (shown to users as the rationale)
    heading         TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL,
    lang            TEXT,
    bbox            TEXT NOT NULL,     -- JSON [x0, y0, x1, y1] in PDF points
    block_ids       TEXT NOT NULL,     -- JSON array of blocks.id the section was cut from
    source_text     TEXT NOT NULL,
    source          TEXT NOT NULL DEFAULT '{}',  -- JSON: structured source (table rows, figure labels, question items)
    content         TEXT,              -- JSON activity payload, NULL until created
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
    meta            TEXT NOT NULL DEFAULT '{}',  -- JSON provenance: generator (llm|rules|fallback), model, prompt_version, grounding
    updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX sections_page ON sections (document_id, page_no, ord);

CREATE TABLE progress (
    tenant_id       TEXT NOT NULL,
    learner_id      TEXT NOT NULL,     -- pseudonymous id chosen by the client (no personal data)
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    section_id      TEXT NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
    score           REAL,              -- 0..1 for quizzes/games, NULL for activities without a score
    completed_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id, learner_id, section_id)
);
CREATE INDEX progress_doc ON progress (tenant_id, learner_id, document_id);
