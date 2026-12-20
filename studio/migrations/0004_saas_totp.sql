-- TOTP second factor (mirrors tenancy.SCHEMA_SQL; idempotent).
CREATE TABLE IF NOT EXISTS saas_totp (
    user_id TEXT PRIMARY KEY REFERENCES saas_users(id) ON DELETE CASCADE,
    secret TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT FALSE
);
