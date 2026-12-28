-- E02 Tutor ("Talk to Teacher Hala" / "Ask the book").

-- Who the book is for: sets the tutor's tone (and later the dialogue register). Recording 1: students; Recording 3: general.
ALTER TABLE documents ADD COLUMN audience TEXT NOT NULL DEFAULT 'student' CHECK (audience IN ('child', 'student', 'general', 'professional'));

-- Dense vectors for hybrid retrieval. The model is stored per chunk: queries must use the same model.
ALTER TABLE chunks ADD COLUMN embedding BLOB;          -- float32 little-endian, L2-normalised
ALTER TABLE chunks ADD COLUMN embed_model TEXT;

CREATE TABLE tutor_sessions (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    learner_id      TEXT,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE tutor_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
    tenant_id       TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT NOT NULL,
    citations       TEXT NOT NULL DEFAULT '[]',   -- JSON: [{n, chunk_id, page, label, lesson}]
    meta            TEXT NOT NULL DEFAULT '{}',   -- JSON: page context, refused, grounded score, model, usage
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX tutor_messages_session ON tutor_messages (session_id, id);
