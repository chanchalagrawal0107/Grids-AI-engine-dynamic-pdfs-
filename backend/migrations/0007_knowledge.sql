-- E04 knowledge outputs (Recording 3): book summary, chapter explanation articles, mind maps, practice bank + mastery.

CREATE TABLE knowledge (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('summary', 'article', 'mindmap', 'practice')),
    unit_id         TEXT,              -- the chapter; NULL for the book summary
    lang            TEXT NOT NULL,
    content         TEXT NOT NULL,     -- JSON, after verification
    meta            TEXT NOT NULL DEFAULT '{}',  -- JSON provenance: generator, model, prompt_version, scores, dropped items
    review          TEXT NOT NULL DEFAULT 'unreviewed' CHECK (review IN ('unreviewed', 'approved', 'rejected')),
    review_note     TEXT,
    updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX knowledge_doc ON knowledge (document_id, kind);

-- The book's own exercises (from Phase 4 quizzes) plus generated questions that passed verification and the answer check.
CREATE TABLE practice_questions (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    unit_id         TEXT NOT NULL,
    origin          TEXT NOT NULL CHECK (origin IN ('book', 'generated')),
    section_id      TEXT,              -- origin = book: the quiz it came from
    lang            TEXT NOT NULL,
    question        TEXT NOT NULL,
    options         TEXT NOT NULL,     -- JSON array
    answer          INTEGER NOT NULL,
    explanation     TEXT NOT NULL DEFAULT '',
    pages           TEXT NOT NULL DEFAULT '[]',  -- JSON page numbers that support the answer
    review          TEXT NOT NULL DEFAULT 'unreviewed' CHECK (review IN ('unreviewed', 'approved', 'rejected')),
    review_note     TEXT,
    meta            TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX practice_questions_unit ON practice_questions (document_id, unit_id);

CREATE TABLE practice_answers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id       TEXT NOT NULL,
    learner_id      TEXT NOT NULL,     -- pseudonymous device id, as for progress
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    question_id     TEXT NOT NULL REFERENCES practice_questions(id) ON DELETE CASCADE,
    correct         INTEGER NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX practice_answers_learner ON practice_answers (tenant_id, learner_id, document_id, question_id, id);
