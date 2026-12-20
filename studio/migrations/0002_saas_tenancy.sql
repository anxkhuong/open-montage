-- SaaS accounts, workspaces (tenants), roles, invites, shared login-failure state.
-- Mirrors tenancy.SCHEMA_SQL (idempotent).
CREATE TABLE IF NOT EXISTS saas_users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    token_version INTEGER NOT NULL DEFAULT 1,
    disabled BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS saas_orgs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS saas_members (
    org_id TEXT NOT NULL REFERENCES saas_orgs(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES saas_users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
    PRIMARY KEY (org_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_saas_members_user ON saas_members (user_id);
CREATE TABLE IF NOT EXISTS saas_login_failures (
    email TEXT PRIMARY KEY,
    n INTEGER NOT NULL,
    first_ts DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_invites (
    token_hash TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES saas_orgs(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','member','viewer')),
    expires BIGINT NOT NULL,
    invited_by TEXT NOT NULL,
    used BOOLEAN NOT NULL DEFAULT FALSE
);
