-- Money wallet, top-up requests (mirrors server/wallet.py)
CREATE TABLE IF NOT EXISTS saas_wallets (
    org_id TEXT PRIMARY KEY,
    balance BIGINT NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'prepaid',
    credit_limit BIGINT NOT NULL DEFAULT 0,
    plan_until BIGINT NOT NULL DEFAULT 0,
    updated_at BIGINT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_wallets_debt ON saas_wallets (balance) WHERE balance < 0;
CREATE TABLE IF NOT EXISTS saas_wallet_tx (
    id BIGSERIAL PRIMARY KEY,
    org_id TEXT NOT NULL,
    ts BIGINT NOT NULL,
    delta BIGINT NOT NULL,
    balance BIGINT NOT NULL,
    kind TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wallet_tx_org ON saas_wallet_tx (org_id, id DESC);
CREATE TABLE IF NOT EXISTS saas_topups (
    id BIGSERIAL PRIMARY KEY,
    org_id TEXT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    amount BIGINT NOT NULL,
    ref_code TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at BIGINT NOT NULL,
    decided_at BIGINT NOT NULL DEFAULT 0,
    decided_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_topups_status ON saas_topups (status, id DESC);
CREATE INDEX IF NOT EXISTS idx_topups_org ON saas_topups (org_id, id DESC);
