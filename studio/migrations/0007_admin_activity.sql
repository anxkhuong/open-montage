-- Admin console v3: partitioned activity log (+ daily rollup), project index, runtime settings.
-- Monthly partitions saas_activity_YYYYMM are created/dropped by activity.PgStore.maintain().
CREATE SEQUENCE IF NOT EXISTS saas_activity_seq;
CREATE TABLE IF NOT EXISTS saas_activity (
    id BIGINT NOT NULL DEFAULT nextval('saas_activity_seq'),
    ts BIGINT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    tenant_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'other',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    ok BOOLEAN NOT NULL DEFAULT TRUE,
    status INTEGER NOT NULL DEFAULT 0,
    ip TEXT NOT NULL DEFAULT '',
    imp TEXT NOT NULL DEFAULT '',
    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (ts, id)
) PARTITION BY RANGE (ts);
CREATE TABLE IF NOT EXISTS saas_activity_default PARTITION OF saas_activity DEFAULT;
CREATE INDEX IF NOT EXISTS idx_activity_user ON saas_activity (user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_activity_tenant ON saas_activity (tenant_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_activity_cat ON saas_activity (category, ts DESC);
CREATE INDEX IF NOT EXISTS idx_activity_target ON saas_activity (target, ts DESC);
CREATE TABLE IF NOT EXISTS saas_activity_daily (
    day INTEGER NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    n BIGINT NOT NULL DEFAULT 0,
    fails BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (day, tenant_id, action)
);
CREATE TABLE IF NOT EXISTS saas_project_index (
    project_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT '',
    tenant_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    created_at BIGINT NOT NULL DEFAULT 0,
    updated_at BIGINT NOT NULL DEFAULT 0,
    is_public BOOLEAN NOT NULL DEFAULT FALSE,
    deleted BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_pindex_updated ON saas_project_index (updated_at DESC, project_id);
CREATE INDEX IF NOT EXISTS idx_pindex_owner ON saas_project_index (owner_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pindex_tenant ON saas_project_index (tenant_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS saas_settings (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at BIGINT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_saas_users_created ON saas_users (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_saas_members_user ON saas_members (user_id);
