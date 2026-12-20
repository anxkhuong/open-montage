"""Double-entry credit ledger (SQLite, stdlib only).

Every transaction has >=2 postings whose amounts sum to exactly zero, so the
sum over ALL postings is always 0 (`verify_balanced`). Tenant accounts are
`tenant:<id>`; counter-accounts are `system:*`. Tenant accounts can never go
negative. `idempotency_key` makes retries (e.g. webhook replays) safe.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass

SYS_GRANT = "system:grant"        # plan/monthly/promo grants
SYS_PURCHASE = "system:purchase"  # paid top-ups
SYS_USAGE = "system:usage"        # consumed credits
SYS_REFUND = "system:refund"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger_txn(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT, idem TEXT UNIQUE,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS ledger_posting(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  txn_id TEXT NOT NULL REFERENCES ledger_txn(id),
  account TEXT NOT NULL, amount INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_posting_account ON ledger_posting(account);
"""


class InsufficientCredits(Exception):
    pass


@dataclass(frozen=True)
class Txn:
    id: str
    kind: str
    postings: tuple[tuple[str, int], ...]
    replayed: bool = False


def tenant_account(tenant_id: str) -> str:
    if not tenant_id or ":" in tenant_id:
        raise ValueError("invalid tenant id")
    return f"tenant:{tenant_id}"


class Ledger:
    def __init__(self, path: str = ":memory:"):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.executescript(_SCHEMA)
        self._lock = threading.Lock()

    def balance(self, account: str) -> int:
        row = self._db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM ledger_posting WHERE account=?", (account,)
        ).fetchone()
        return int(row[0])

    def tenant_balance(self, tenant_id: str) -> int:
        return self.balance(tenant_account(tenant_id))

    def post(self, kind: str, postings: list[tuple[str, int]], *, ref: str = "",
             idempotency_key: str | None = None) -> Txn:
        if len(postings) < 2 or any(a == 0 for _, a in postings):
            raise ValueError("need >=2 non-zero postings")
        if sum(a for _, a in postings) != 0:
            raise ValueError("unbalanced transaction")
        with self._lock:
            if idempotency_key:
                row = self._db.execute(
                    "SELECT id, kind FROM ledger_txn WHERE idem=?", (idempotency_key,)
                ).fetchone()
                if row:
                    ps = self._db.execute(
                        "SELECT account, amount FROM ledger_posting WHERE txn_id=? ORDER BY id",
                        (row[0],)).fetchall()
                    return Txn(row[0], row[1], tuple((a, int(b)) for a, b in ps), True)
            self._db.execute("BEGIN IMMEDIATE")
            try:
                # Tenant accounts must not go negative.
                net: dict[str, int] = {}
                for acct, amt in postings:
                    net[acct] = net.get(acct, 0) + amt
                for acct, delta in net.items():
                    if acct.startswith("tenant:") and self.balance(acct) + delta < 0:
                        raise InsufficientCredits(acct)
                tid = uuid.uuid4().hex
                self._db.execute(
                    "INSERT INTO ledger_txn(id,kind,ref,idem,created_at) VALUES(?,?,?,?,?)",
                    (tid, kind, ref, idempotency_key, time.time()))
                self._db.executemany(
                    "INSERT INTO ledger_posting(txn_id,account,amount) VALUES(?,?,?)",
                    [(tid, a, m) for a, m in postings])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            return Txn(tid, kind, tuple(postings))

    # --- convenience operations -------------------------------------------
    def grant(self, tenant_id: str, credits: int, *, reason: str = "grant",
              idempotency_key: str | None = None) -> Txn:
        t = tenant_account(tenant_id)
        return self.post("grant", [(SYS_GRANT, -credits), (t, credits)],
                         ref=reason, idempotency_key=idempotency_key)

    def purchase(self, tenant_id: str, credits: int, *, payment_ref: str,
                 idempotency_key: str | None = None) -> Txn:
        t = tenant_account(tenant_id)
        return self.post("purchase", [(SYS_PURCHASE, -credits), (t, credits)],
                         ref=payment_ref, idempotency_key=idempotency_key)

    def spend(self, tenant_id: str, credits: int, *, reason: str = "usage",
              idempotency_key: str | None = None) -> Txn:
        t = tenant_account(tenant_id)
        return self.post("usage", [(t, -credits), (SYS_USAGE, credits)],
                         ref=reason, idempotency_key=idempotency_key)

    def refund(self, tenant_id: str, credits: int, *, reason: str = "refund",
               idempotency_key: str | None = None) -> Txn:
        t = tenant_account(tenant_id)
        return self.post("refund", [(SYS_USAGE, -credits), (t, credits)],
                         ref=reason, idempotency_key=idempotency_key)

    def verify_balanced(self) -> bool:
        total = self._db.execute("SELECT COALESCE(SUM(amount),0) FROM ledger_posting").fetchone()[0]
        bad = self._db.execute(
            "SELECT COUNT(*) FROM (SELECT txn_id FROM ledger_posting GROUP BY txn_id "
            "HAVING SUM(amount)<>0)").fetchone()[0]
        return int(total) == 0 and int(bad) == 0
