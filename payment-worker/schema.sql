CREATE TABLE IF NOT EXISTS mails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  received_at INTEGER NOT NULL,
  status TEXT NOT NULL,            -- recorded | duplicate | quarantined
  reason TEXT NOT NULL DEFAULT '',
  raw TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS txns (
  event_id TEXT PRIMARY KEY,       -- one bank transaction, however many times it is mailed
  direction TEXT NOT NULL,         -- in | out
  amount INTEGER NOT NULL,
  balance INTEGER NOT NULL,
  occurred_at INTEGER NOT NULL,
  memo TEXT NOT NULL,
  code TEXT NOT NULL DEFAULT '',
  site TEXT NOT NULL DEFAULT '',   -- empty = nothing to deliver
  balance_ok INTEGER,              -- NULL until it can be checked
  delivery TEXT NOT NULL,          -- none | pending | sent | failed
  attempts INTEGER NOT NULL DEFAULT 0,
  next_at INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txns_delivery ON txns (delivery, next_at);
CREATE INDEX IF NOT EXISTS idx_txns_balance ON txns (balance);
