-- Social accounts (many per user), OAuth state, publish queue and notifications. Idempotent.
CREATE TABLE IF NOT EXISTS social_accounts (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account_name TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT '',
    access_enc TEXT NOT NULL,
    refresh_enc TEXT NOT NULL DEFAULT '',
    expires_at BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'connected',
    connected_at BIGINT NOT NULL,
    auto_publish BOOLEAN NOT NULL DEFAULT FALSE,
    defaults TEXT NOT NULL DEFAULT '{}',
    UNIQUE (tenant_id, user_id, provider, account_id)
);
CREATE INDEX IF NOT EXISTS social_accounts_user ON social_accounts (tenant_id, user_id);
CREATE TABLE IF NOT EXISTS social_oauth_states (
    state_hash TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS social_publish_jobs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    conn_id TEXT NOT NULL,
    status TEXT NOT NULL,
    next_run_at DOUBLE PRECISION NOT NULL DEFAULT 0,
    lease_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    created_at BIGINT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS social_publish_jobs_user ON social_publish_jobs (tenant_id, user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS social_publish_jobs_due ON social_publish_jobs (status, next_run_at);
CREATE TABLE IF NOT EXISTS social_notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    read BOOLEAN NOT NULL DEFAULT FALSE,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS social_notifications_user ON social_notifications (user_id, created_at DESC);
