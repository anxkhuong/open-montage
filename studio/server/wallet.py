"""Money wallet per workspace: prepaid balance, postpaid credit line, pay-per-use and plan fees.

* Amounts are integers in the billing currency's smallest unit (VND has no decimals).
* ``spendable = balance + credit_limit`` (credit_limit only counts in ``postpaid`` mode).
  A negative balance is the customer's debt; paying it back is just another top-up.
* Every change is one atomic balance update plus one ledger row - no ``SUM()`` over history, so
  cost stays flat however long the history gets.
* Top-ups are *requests* (bank transfer + reference code) that an administrator approves.  A
  payment gateway can later call ``decide_topup`` from its webhook.

Tunables: ``platform.yaml -> wallet`` (editable in Admin -> Settings).
"""

from __future__ import annotations

import math
import os
import re
import secrets
import threading
import time
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS saas_wallets (
    org_id TEXT PRIMARY KEY,
    balance BIGINT NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'prepaid',
    credit_limit BIGINT NOT NULL DEFAULT 0,
    plan_until BIGINT NOT NULL DEFAULT 0,
    updated_at BIGINT NOT NULL DEFAULT 0
);
ALTER TABLE saas_wallets ADD COLUMN IF NOT EXISTS storage_mb BIGINT NOT NULL DEFAULT -1;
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
"""

PERIOD_SECONDS = 30 * 86400
MODES = ("prepaid", "postpaid")


class WalletError(ValueError):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def _cfg() -> dict[str, Any]:
    try:
        from platform_config import load_platform_config

        return dict(load_platform_config().get("wallet") or {})
    except Exception:  # noqa: BLE001
        return {}


def enabled() -> bool:
    env = os.environ.get("STUDIO_WALLET", "").strip()
    if env:
        return env != "0"
    return bool(_cfg().get("enabled"))


def overage_allowed() -> bool:
    return bool(_cfg().get("overage", True))


def min_topup() -> int:
    return int(_cfg().get("minTopup") or 1)


def unit_price(metric: str) -> int:
    key = {"tokens": "priceTokens1k", "images": "priceImage", "video_seconds": "priceVideoSecond"}[metric]
    return max(0, int(_cfg().get(key) or 0))


def cost(metric: str, amount: int) -> int:
    if amount <= 0:
        return 0
    if metric == "tokens":
        return math.ceil(amount * unit_price(metric) / 1000)
    return amount * unit_price(metric)


def _billing() -> dict[str, Any]:
    from platform_config import load_platform_config

    return load_platform_config().get("billing") or {}


def plan_entry(plan_id: str) -> dict[str, Any]:
    return next((p for p in _billing().get("plans") or [] if str(p.get("id")) == plan_id), {})


def is_payg(plan_id: str) -> bool:
    return bool(plan_entry(plan_id).get("payg"))


def default_plan() -> str:
    b = _billing()
    return str(b.get("defaultPlan") or "free")


# --------------------------------------------------------------------------- stores

_EMPTY = {"balance": 0, "mode": "prepaid", "credit_limit": 0, "plan_until": 0, "storage_mb": -1}


def _floor(w: dict[str, Any]) -> int:
    return -int(w["credit_limit"]) if w["mode"] == "postpaid" else 0


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.wallets: dict[str, dict[str, Any]] = {}
        self.tx: list[dict[str, Any]] = []
        self.topups: list[dict[str, Any]] = []

    def init(self) -> None: ...

    def get(self, org: str) -> dict[str, Any]:
        return dict(self.wallets.get(org) or _EMPTY)

    def apply(self, org: str, delta: int, kind: str, note: str, actor: str, force: bool) -> int:
        with self._lock:
            w = self.wallets.setdefault(org, dict(_EMPTY))
            bal = w["balance"] + delta
            if delta < 0 and not force and bal < _floor(w):
                raise WalletError("insufficient_balance")
            w["balance"] = bal
            self.tx.append({"id": len(self.tx) + 1, "org_id": org, "ts": int(time.time()), "delta": delta,
                            "balance": bal, "kind": kind, "note": note, "actor": actor})
            return bal

    def set_fields(self, org: str, **fields: Any) -> None:
        with self._lock:
            self.wallets.setdefault(org, dict(_EMPTY)).update(fields)

    def claim_renewal(self, org: str, expired: int, new_until: int) -> bool:
        with self._lock:
            w = self.wallets.get(org)
            if not w or w["plan_until"] != expired:
                return False
            w["plan_until"] = new_until
            return True

    def list_tx(self, org: str, before: int, limit: int) -> list[dict[str, Any]]:
        rows = [t for t in reversed(self.tx) if t["org_id"] == org and (not before or t["id"] < before)]
        return [dict(t) for t in rows[:limit]]

    def has_code(self, code: str) -> bool:
        return any(t["ref_code"] == code for t in self.topups)

    def add_topup(self, row: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            row = {**row, "id": len(self.topups) + 1, "status": "pending", "decided_at": 0, "decided_by": ""}
            self.topups.append(row)
            return dict(row)

    def list_topups(self, *, org: str = "", status: str = "", before: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        rows = [t for t in reversed(self.topups) if (not org or t["org_id"] == org) and (not status or t["status"] == status)
                and (not before or t["id"] < before)]
        return [dict(t) for t in rows[:limit]]

    def close_topup(self, tid: int, status: str, by: str, org: str = "", amount: int = 0) -> dict[str, Any] | None:
        with self._lock:
            for t in self.topups:
                if t["id"] == tid and t["status"] == "pending" and (not org or t["org_id"] == org):
                    t.update(status=status, decided_at=int(time.time()), decided_by=by, amount=amount or t["amount"])
                    return dict(t)
        return None

    def debtors(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = [{"org_id": k, **v} for k, v in self.wallets.items() if v["balance"] < 0]
        return sorted(rows, key=lambda r: r["balance"])[:limit]


class PgStore:
    _W = ["balance", "mode", "credit_limit", "plan_until", "storage_mb"]
    _T = ["id", "org_id", "ts", "delta", "balance", "kind", "note", "actor"]
    _U = ["id", "org_id", "user_id", "email", "amount", "ref_code", "status", "created_at", "decided_at", "decided_by"]

    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend

    def init(self) -> None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def _rows(self, sql: str, args: tuple, cols: list[str]) -> list[dict[str, Any]]:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def get(self, org: str) -> dict[str, Any]:
        r = self._rows("SELECT balance,mode,credit_limit,plan_until,storage_mb FROM saas_wallets WHERE org_id=%s", (org,), self._W)
        return r[0] if r else dict(_EMPTY)

    def apply(self, org: str, delta: int, kind: str, note: str, actor: str, force: bool) -> int:
        with self._pg.connection() as conn, conn.cursor() as cur:
            return self.apply_cur(cur, org, delta, kind, note, actor, force)

    def apply_cur(self, cur: Any, org: str, delta: int, kind: str, note: str, actor: str, force: bool) -> int:
        now = int(time.time())
        cur.execute("INSERT INTO saas_wallets (org_id,updated_at) VALUES (%s,%s) ON CONFLICT (org_id) DO NOTHING", (org, now))
        # One conditional UPDATE: the row lock makes concurrent charges safe.
        cur.execute(
            "UPDATE saas_wallets SET balance=balance+%s, updated_at=%s WHERE org_id=%s AND "
            "(%s OR balance+%s >= CASE WHEN mode='postpaid' THEN -credit_limit ELSE 0 END) RETURNING balance",
            (delta, now, org, force or delta >= 0, delta))
        row = cur.fetchone()
        if not row:
            raise WalletError("insufficient_balance")
        cur.execute("INSERT INTO saas_wallet_tx (org_id,ts,delta,balance,kind,note,actor) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (org, now, delta, row[0], kind, note, actor))
        return int(row[0])

    def set_fields(self, org: str, **fields: Any) -> None:
        cols = [c for c in ("mode", "credit_limit", "plan_until", "storage_mb") if c in fields]
        sets = ",".join(f"{c}=EXCLUDED.{c}" for c in cols)
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(f"INSERT INTO saas_wallets (org_id,{','.join(cols)}) VALUES (%s,{','.join(['%s'] * len(cols))}) "
                        f"ON CONFLICT (org_id) DO UPDATE SET {sets}", (org, *[fields[c] for c in cols]))

    def claim_renewal(self, org: str, expired: int, new_until: int) -> bool:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE saas_wallets SET plan_until=%s WHERE org_id=%s AND plan_until=%s", (new_until, org, expired))
            return cur.rowcount == 1

    def list_tx(self, org: str, before: int, limit: int) -> list[dict[str, Any]]:
        return self._rows(f"SELECT {','.join(self._T)} FROM saas_wallet_tx WHERE org_id=%s AND (%s=0 OR id<%s) ORDER BY id DESC LIMIT %s",
                          (org, before, before, limit), self._T)

    def has_code(self, code: str) -> bool:
        return bool(self._rows("SELECT 1 FROM saas_topups WHERE ref_code=%s", (code,), ["x"]))

    def add_topup(self, row: dict[str, Any]) -> dict[str, Any]:
        r = self._rows(f"INSERT INTO saas_topups (org_id,user_id,email,amount,ref_code,created_at) VALUES (%s,%s,%s,%s,%s,%s) "
                       f"RETURNING {','.join(self._U)}",
                       (row["org_id"], row["user_id"], row["email"], row["amount"], row["ref_code"], row["created_at"]), self._U)
        return r[0]

    def list_topups(self, *, org: str = "", status: str = "", before: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        w, a = ["TRUE"], []
        for col, val in (("org_id", org), ("status", status)):
            if val:
                w.append(f"{col}=%s")
                a.append(val)
        if before:
            w.append("id<%s")
            a.append(before)
        return self._rows(f"SELECT {','.join(self._U)} FROM saas_topups WHERE {' AND '.join(w)} ORDER BY id DESC LIMIT %s",
                          (*a, limit), self._U)

    def close_topup(self, tid: int, status: str, by: str, org: str = "", amount: int = 0) -> dict[str, Any] | None:
        r = self._rows(f"UPDATE saas_topups SET status=%s, decided_at=%s, decided_by=%s, amount=COALESCE(NULLIF(%s,0),amount) "
                       f"WHERE id=%s AND status='pending' "
                       f"AND (%s='' OR org_id=%s) RETURNING {','.join(self._U)}",
                       (status, int(time.time()), by, amount, tid, org, org), self._U)
        return r[0] if r else None

    def debtors(self, limit: int = 100) -> list[dict[str, Any]]:
        cols = ["org_id", *self._W]
        return self._rows(f"SELECT {','.join(cols)} FROM saas_wallets WHERE balance < 0 ORDER BY balance LIMIT %s", (limit,), cols)


_store: Any = None
_store_for: Any = None
_store_lock = threading.Lock()
_subscribe_lock = threading.Lock()


def store() -> Any:
    global _store, _store_for
    import tenancy

    ts = tenancy.get_store()
    with _store_lock:
        if _store is None or _store_for is not ts:
            _store = PgStore() if isinstance(ts, tenancy.PgStore) else MemoryStore()
            _store_for = ts
            _store.init()
        return _store


# --------------------------------------------------------------------------- operations


def info(org: str) -> dict[str, Any]:
    w = store().get(org)
    spendable = w["balance"] - _floor(w)
    return {"balance": int(w["balance"]), "mode": w["mode"], "creditLimit": int(w["credit_limit"]),
            "planUntil": int(w["plan_until"]), "spendable": max(0, int(spendable)), "debt": max(0, -int(w["balance"]))}


def can_spend(org: str, amount: int = 1) -> bool:
    return info(org)["spendable"] >= amount


def charge(org: str, amount: int, *, kind: str = "usage", note: str = "", actor: str = "system", force: bool = False) -> int:
    """Take ``amount``.  ``force`` is for usage already consumed (token counts known afterwards)."""
    if amount <= 0:
        return store().get(org)["balance"]
    return store().apply(org, -int(amount), kind, note[:200], actor, force)


def credit(org: str, amount: int, *, kind: str = "adjust", note: str = "", actor: str = "") -> int:
    """Signed adjustment; a negative one may not push the wallet past its floor."""
    return store().apply(org, int(amount), kind, note[:200], actor, False)


def set_terms(org: str, mode: str, credit_limit: int) -> None:
    if mode not in MODES:
        raise WalletError("wallet_bad_mode")
    if credit_limit < 0 or credit_limit > 10**12:
        raise WalletError("wallet_bad_limit")
    store().set_fields(org, mode=mode, credit_limit=int(credit_limit))


def ref_prefix() -> str:
    """Letters that start this website's order codes; the payment Worker routes by them."""
    raw = "".join(c for c in str(_cfg().get("refPrefix") or "").upper() if "A" <= c <= "Z")
    return raw[:4] or "TT"


# Payers type this by hand: no 0/O or 1/I/L. The Worker's findOrder() matches the same shape.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 6


def new_code() -> str:
    """An unused order code such as XP7K3M9Q.  At least one digit, so it cannot read as a word."""
    while True:
        body = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        code = ref_prefix() + body
        if any(c.isdigit() for c in body) and not store().has_code(code):
            return code


def find_codes(text: str) -> list[str]:
    """Order codes written anywhere in a line of text (banks often drop the spaces around them)."""
    pattern = f"{ref_prefix()}(?=[A-Z]{{0,{CODE_LENGTH - 1}}}[2-9])[{CODE_ALPHABET}]{{{CODE_LENGTH}}}"
    return list(dict.fromkeys(re.findall(pattern, text.upper())))


def request_topup(org: str, amount: int, user_id: str, email: str) -> dict[str, Any]:
    if amount < min_topup() or amount > 10**10:
        raise WalletError("topup_amount")
    pending = store().list_topups(org=org, status="pending", limit=6)
    if len(pending) >= 5:
        raise WalletError("topup_too_many")
    return store().add_topup({"org_id": org, "user_id": user_id, "email": email, "amount": int(amount),
                              "ref_code": new_code(), "created_at": int(time.time())})


def decide_topup(tid: int, approve: bool, actor: str, amount: int = 0) -> dict[str, Any]:
    """Idempotent: only a pending request can be decided, so money is credited once."""
    if amount < 0 or amount > 10**10:
        raise WalletError("topup_amount")
    # ``amount`` overrides the requested figure when the customer transferred a different sum.
    row = store().close_topup(tid, "approved" if approve else "rejected", actor, amount=amount if approve else 0)
    if not row:
        raise WalletError("topup_not_pending")
    if approve:
        store().apply(row["org_id"], int(row["amount"]), "topup", row["ref_code"], actor, False)
    return row


def cancel_topup(org: str, tid: int, actor: str) -> None:
    if not store().close_topup(tid, "cancelled", actor, org=org):
        raise WalletError("topup_not_pending")


def subscribe(org: str, plan_id: str, actor: str) -> None:
    """Pay the monthly fee from the wallet and switch the workspace to ``plan_id``."""
    import admin_store

    if not enabled():
        raise WalletError("wallet_disabled")
    p = plan_entry(plan_id)
    if not p:
        raise WalletError("plan_unknown")
    st = store()
    with _subscribe_lock:  # a double click must not pay the monthly fee twice
        cur = admin_store.get().get_plan(org) or default_plan()
        if cur == plan_id and st.get(org)["plan_until"] > time.time():
            raise WalletError("plan_already_active")
        price = int(round(float(p.get("priceMonthly") or 0)))
        if price > 0:
            charge(org, price, kind="subscription", note=plan_id, actor=actor)
        admin_store.get().set_plan(org, plan_id)
        st.set_fields(org, plan_until=int(time.time()) + PERIOD_SECONDS if price > 0 else 0)


def effective_plan(org: str) -> str:
    """The plan in force now; renews (or downgrades) a paid plan whose 30 days ran out."""
    import admin_store

    plan = admin_store.get().get_plan(org) or default_plan()
    if not enabled():
        return plan
    st = store()
    until = int(st.get(org)["plan_until"])
    if not until or until > time.time():
        return plan
    price = int(round(float(plan_entry(plan).get("priceMonthly") or 0)))
    # Only the request that moves plan_until charges, so parallel requests cannot bill twice.
    if not st.claim_renewal(org, until, int(time.time()) + PERIOD_SECONDS):
        return plan
    try:
        if price > 0:
            charge(org, price, kind="subscription", note=f"renew:{plan}")
        return plan
    except WalletError:
        admin_store.get().set_plan(org, default_plan())
        st.set_fields(org, plan_until=0)
        return default_plan()
