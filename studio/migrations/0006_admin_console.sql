-- Admin console: sign-in log, admin audit trail, per-workspace plan, credit ledger.
CREATE TABLE IF NOT EXISTS saas_login_events (
    id BIGSERIAL PRIMARY KEY,
    ts BIGINT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL,
    ok BOOLEAN NOT NULL DEFAULT TRUE,
    ip TEXT NOT NULL DEFAULT '',
    ua TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_login_events_ts ON saas_login_events (ts DESC);
CREATE INDEX IF NOT EXISTS idx_login_events_user ON saas_login_events (user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_login_events_email ON saas_login_events (email);
CREATE TABLE IF NOT EXISTS saas_admin_audit (
    id TEXT PRIMARY KEY,
    ts BIGINT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT '',
    actor_email TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_admin_audit_ts ON saas_admin_audit (ts DESC);
CREATE TABLE IF NOT EXISTS saas_org_plans (
    org_id TEXT PRIMARY KEY,
    plan TEXT NOT NULL,
    updated_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_credit_ledger (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    ts BIGINT NOT NULL,
    delta BIGINT NOT NULL,
    balance BIGINT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_credit_ledger_org ON saas_credit_ledger (org_id, ts DESC);
