-- Baseline: mirrors pg_backend.SCHEMA_SQL (idempotent).
CREATE TABLE IF NOT EXISTS studio_projects (
    id          TEXT PRIMARY KEY,
    owner_id    TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    state       JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_studio_projects_owner
    ON studio_projects (owner_id);
CREATE INDEX IF NOT EXISTS idx_studio_projects_updated
    ON studio_projects (updated_at DESC);

CREATE TABLE IF NOT EXISTS studio_kv (
    key         TEXT PRIMARY KEY,
    value       JSONB NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS studio_media (
    project_id    TEXT NOT NULL,
    rel_path      TEXT NOT NULL,
    content_type  TEXT NOT NULL DEFAULT 'application/octet-stream',
    byte_size     BIGINT NOT NULL DEFAULT 0,
    data          BYTEA,
    object_key    TEXT NOT NULL DEFAULT '',
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (project_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_studio_media_project
    ON studio_media (project_id);

CREATE TABLE IF NOT EXISTS studio_inspire (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    prompt        TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    category      TEXT NOT NULL DEFAULT 'style',
    media_type    TEXT NOT NULL DEFAULT 'image',
    content_type  TEXT NOT NULL DEFAULT 'image/jpeg',
    origin_hash   TEXT NOT NULL DEFAULT '',
    byte_size     BIGINT NOT NULL DEFAULT 0,
    data          BYTEA,
    object_key    TEXT NOT NULL DEFAULT '',
    meta          JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_studio_inspire_category
    ON studio_inspire (category);
CREATE INDEX IF NOT EXISTS idx_studio_inspire_origin
    ON studio_inspire (origin_hash);
CREATE INDEX IF NOT EXISTS idx_studio_inspire_updated
    ON studio_inspire (updated_at DESC);

ALTER TABLE studio_media ALTER COLUMN data DROP NOT NULL;
ALTER TABLE studio_media ADD COLUMN IF NOT EXISTS object_key TEXT NOT NULL DEFAULT '';
ALTER TABLE studio_inspire ALTER COLUMN data DROP NOT NULL;
ALTER TABLE studio_inspire ADD COLUMN IF NOT EXISTS object_key TEXT NOT NULL DEFAULT '';
