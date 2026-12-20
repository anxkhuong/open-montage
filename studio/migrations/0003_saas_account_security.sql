-- Password-reset / email-verification tokens and verified flag (mirrors tenancy.SCHEMA_SQL; idempotent).
CREATE TABLE IF NOT EXISTS saas_login_failures (
    email TEXT PRIMARY KEY,
    n INTEGER NOT NULL,
    first_ts DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_account_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES saas_users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('reset','verify')),
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_verified_emails (
    user_id TEXT PRIMARY KEY REFERENCES saas_users(id) ON DELETE CASCADE
);
