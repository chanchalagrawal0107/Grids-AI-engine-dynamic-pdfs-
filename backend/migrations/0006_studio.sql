-- E05 Studio: cached narration with word timings, lesson/book videos and two-voice dialogues.

-- Speech is metered in characters and audio seconds, not tokens (PDF-03 "media seconds").
ALTER TABLE usage_logs ADD COLUMN characters INTEGER;
ALTER TABLE usage_logs ADD COLUMN media_seconds REAL;

-- One file per (text, voice, language, model): generated on first play, reused afterwards (R1-15, PDF-17).
CREATE TABLE audio_assets (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    text_hash       TEXT NOT NULL,     -- sha256 of the normalised text (the text itself is not stored)
    voice           TEXT NOT NULL,     -- role: hala | zaid
    lang            TEXT NOT NULL,
    model           TEXT NOT NULL,     -- registry id that produced it
    format          TEXT NOT NULL,     -- wav | mp3
    duration_ms     INTEGER NOT NULL,
    marks           TEXT NOT NULL,     -- JSON [{start_ms, end_ms, char_start, char_end}] per word
    marks_estimated INTEGER NOT NULL DEFAULT 0,
    chars           INTEGER NOT NULL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant_id, text_hash, voice, lang, model)
);

-- A lesson video, a book overview video or a two-voice dialogue. Scenes are the unit of voice, render and retry.
CREATE TABLE media (
    id              TEXT PRIMARY KEY,
    tenant_id       TEXT NOT NULL,
    document_id     TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('lesson_video', 'book_video', 'dialogue')),
    scope_id        TEXT,              -- lesson id (lesson_video), unit id (dialogue), NULL = whole book
    lang            TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'ready', 'failed')),
    job_id          TEXT,              -- latest job
    script          TEXT,              -- JSON: what the engine wrote (after verification)
    verify          TEXT,              -- JSON: verifier score and per-item support
    aspects         TEXT NOT NULL DEFAULT '["16:9"]',
    outputs         TEXT NOT NULL DEFAULT '{}',  -- JSON: rendered files per aspect, captions, audio, peaks
    meta            TEXT NOT NULL DEFAULT '{}',  -- JSON provenance: generator, model, prompt_version, audience
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX media_doc ON media (document_id, kind);

CREATE TABLE media_scenes (
    media_id        TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    n               INTEGER NOT NULL,
    tenant_id       TEXT NOT NULL,
    kind            TEXT NOT NULL,     -- start | image | word | question | end | turn
    speaker         TEXT NOT NULL DEFAULT 'hala',
    narration       TEXT NOT NULL,
    data            TEXT NOT NULL DEFAULT '{}',  -- JSON: on-screen content and image provenance
    audio_id        TEXT,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
    error           TEXT,
    PRIMARY KEY (media_id, n)
);
