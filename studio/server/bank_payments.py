"""Bank transfers reported by an external payment sender -> wallet credits.

The contract the sender must follow is in ``docs/bank-webhook.md``.

The Worker proves the e-mail came from the bank and signs what it read; this module decides
whether money is credited.  Rules:

* one bank transaction (``event_id``) is stored once, and storing it and crediting the wallet
  happen in one database transaction;
* nothing is credited automatically unless ``wallet.autoApprove`` is on, the amount and daily totals are under their limits and the order code is known (``wallet.requireBalanceOk`` also demands that the sender
  checked the balance chain);
* everything else waits in the admin console ("held" / "unmatched");
* an administrator can reverse a wrong credit (even if already spent: it becomes debt), reopen it,
  and stop automatic approval for one workspace.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import threading
import time
import urllib.request
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import quote, urlencode

import wallet

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS saas_bank_tx (
    event_id TEXT PRIMARY KEY,
    received_at BIGINT NOT NULL,
    occurred_at BIGINT NOT NULL,
    amount BIGINT NOT NULL,
    bank_balance BIGINT NOT NULL,
    balance_ok BOOLEAN NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    code TEXT NOT NULL DEFAULT '',
    org_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    decided_at BIGINT NOT NULL DEFAULT 0,
    decided_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_bank_tx_code ON saas_bank_tx (code);
CREATE INDEX IF NOT EXISTS idx_bank_tx_status ON saas_bank_tx (status, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_bank_tx_auto ON saas_bank_tx (decided_at) WHERE status = 'credited';
CREATE TABLE IF NOT EXISTS saas_bank_blocks (
    org_id TEXT PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    ts BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_bank_events (
    id BIGSERIAL PRIMARY KEY,
    event_id TEXT NOT NULL,
    ts BIGINT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_bank_events ON saas_bank_events (event_id, id);
CREATE TABLE IF NOT EXISTS saas_bank_hooks (
    id BIGSERIAL PRIMARY KEY,
    ts BIGINT NOT NULL,
    ip TEXT NOT NULL DEFAULT '',
    signed BOOLEAN NOT NULL,
    outcome TEXT NOT NULL,
    event_id TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT ''
);
"""

COLUMNS = ["event_id", "received_at", "occurred_at", "amount", "bank_balance", "balance_ok", "memo", "code",
           "org_id", "status", "reason", "decided_at", "decided_by"]
OPEN = ("held", "unmatched")
# "deleted" is hidden, not erased: the row is what stops the same transfer being credited again.
VISIBLE = (*OPEN, "credited", "manual", "reversed", "dismissed")
EVENT_COLUMNS = ["ts", "action", "actor", "note"]
HOOK_COLUMNS = ["id", "ts", "ip", "signed", "outcome", "event_id", "body"]
# Anyone can call the webhook, so unsigned calls have their own, smaller allowance.
HOOK_KEEP = {True: 500, False: 100}
SIGNATURE_WINDOW = 300


# --------------------------------------------------------------------------- settings


def _cfg() -> dict[str, Any]:
    return wallet._cfg()  # noqa: SLF001


def _num(key: str, default: int) -> int:
    try:
        return int(_cfg().get(key, default))
    except (TypeError, ValueError):
        return default


def site_id() -> str:
    return str(_cfg().get("bankSiteId") or "").strip()


def public_key() -> str:
    return (os.environ.get("BANK_WEBHOOK_PUBLIC_KEY") or "").strip()


def qr_url(amount: int, code: str) -> str:
    """VietQR image with amount and content filled in; empty until the account is configured."""
    bank, account = str(_cfg().get("bankBin") or "").strip(), str(_cfg().get("bankAccount") or "").strip()
    if not bank or not account:
        return ""
    query = {"amount": int(amount), "addInfo": code}
    name = str(_cfg().get("bankAccountName") or "").strip()
    if name:
        query["accountName"] = name
    return f"https://img.vietqr.io/image/{quote(bank)}-{quote(account)}-compact2.png?{urlencode(query)}"


def signature_problem(body: bytes, timestamp: str, signature: str, now: float | None = None) -> str:
    """"" when the Ed25519 signature over ``<timestamp>.<site>.<body>`` is good, else what is wrong.

    The site name stops replay across websites.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    key, site = public_key(), site_id()
    if not key or not site:
        return "not_configured"
    try:
        loaded = load_der_public_key(base64.b64decode(key))
    except (ValueError, TypeError, binascii.Error):
        return "bad_key"
    try:
        if abs((now or time.time()) - int(timestamp)) > SIGNATURE_WINDOW:
            return "bad_time"
        loaded.verify(base64.b64decode(signature), f"{timestamp}.{site}.".encode() + body)
        return ""
    except (InvalidSignature, ValueError, TypeError, binascii.Error):
        return "bad_signature"


def verify_signature(body: bytes, timestamp: str, signature: str, now: float | None = None) -> bool:
    return not signature_problem(body, timestamp, signature, now)


# --------------------------------------------------------------------------- stores


class _MemoryTx:
    def __init__(self, rows: dict[str, dict[str, Any]], blocks: set[str], ws: Any) -> None:
        self.rows, self.blocks, self.ws = rows, blocks, ws

    def log(self, event_id: str, ts: int, action: str, actor: str, note: str) -> None:
        self.ws.bank_events.append({"event_id": event_id, "ts": ts, "action": action, "actor": actor, "note": note})

    def history(self, event_id: str) -> list[dict[str, Any]]:
        return [{k: e[k] for k in EVENT_COLUMNS} for e in self.ws.bank_events if e["event_id"] == event_id]

    def add_hook(self, row: dict[str, Any]) -> None:
        self.ws.bank_hook_id += 1
        self.ws.bank_hooks.append({**row, "id": self.ws.bank_hook_id})
        same = [h for h in self.ws.bank_hooks if h["signed"] == row["signed"]]
        for old in same[:-HOOK_KEEP[row["signed"]]]:
            self.ws.bank_hooks.remove(old)

    def hooks(self, before: int, limit: int) -> list[dict[str, Any]]:
        return [dict(h) for h in reversed(self.ws.bank_hooks) if not before or h["id"] < before][:limit]

    def drop_hook(self, hook_id: int) -> bool:
        found = [h for h in self.ws.bank_hooks if h["id"] == hook_id]
        for h in found:
            self.ws.bank_hooks.remove(h)
        return bool(found)

    def blocked(self, org: str) -> bool:
        return org in self.blocks

    def set_blocked(self, org: str, on: bool, actor: str, note: str) -> None:
        (self.blocks.add if on else self.blocks.discard)(org)

    def all_rows(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values()]

    def search(self, statuses: tuple[str, ...], q: str, before: int, limit: int) -> list[dict[str, Any]]:
        def hit(r: dict[str, Any]) -> bool:
            order = self.topup(r["code"]) if r["code"] else None
            text = f"{r['event_id']} {r['code']} {r['memo']} {(order or {}).get('email', '')}".lower()
            return (not statuses or r["status"] in statuses) and (not before or r["received_at"] < before) and q.lower() in text

        rows = sorted(self.all_rows(), key=lambda r: r["received_at"], reverse=True)
        return [r for r in rows if hit(r)][:limit]

    def count(self, statuses: tuple[str, ...]) -> int:
        return sum(1 for r in self.rows.values() if r["status"] in statuses)

    def by_codes(self, codes: list[str]) -> list[dict[str, Any]]:
        return [r for r in self.all_rows() if r["code"] in codes]

    def between(self, start: int, end: int) -> list[dict[str, Any]]:
        return [r for r in self.all_rows() if start <= r["occurred_at"] <= end]

    def debit(self, org: str, amount: int, note: str, actor: str) -> None:
        self.ws.apply(org, -amount, "adjust", note, actor, True)

    def insert(self, row: dict[str, Any]) -> bool:
        if row["event_id"] in self.rows:
            return False
        self.rows[row["event_id"]] = dict(row)
        return True

    def get(self, event_id: str) -> dict[str, Any] | None:
        row = self.rows.get(event_id)
        return dict(row) if row else None

    def update(self, event_id: str, **fields: Any) -> None:
        self.rows[event_id].update(fields)

    def auto_total(self, since: int, org: str = "") -> int:
        return sum(r["amount"] for r in self.rows.values()
                   if r["status"] == "credited" and r["decided_at"] >= since and (not org or r["org_id"] == org))

    def topup(self, code: str) -> dict[str, Any] | None:
        return next((dict(t) for t in self.ws.topups if t["ref_code"] == code), None)

    def close_topup(self, tid: int, by: str, amount: int) -> bool:
        return bool(self.ws.close_topup(tid, "approved", by, amount=amount))

    def credit(self, org: str, amount: int, note: str, actor: str) -> None:
        self.ws.apply(org, amount, "topup", note, actor, True)


class _PgTx:
    def __init__(self, cur: Any, ws: Any) -> None:
        self.cur, self.ws = cur, ws

    def log(self, event_id: str, ts: int, action: str, actor: str, note: str) -> None:
        self.cur.execute("INSERT INTO saas_bank_events (event_id,ts,action,actor,note) VALUES (%s,%s,%s,%s,%s)",
                         (event_id, ts, action, actor, note))

    def history(self, event_id: str) -> list[dict[str, Any]]:
        self.cur.execute("SELECT ts,action,actor,note FROM saas_bank_events WHERE event_id=%s ORDER BY id", (event_id,))
        return [dict(zip(EVENT_COLUMNS, r)) for r in self.cur.fetchall()]

    def add_hook(self, row: dict[str, Any]) -> None:
        cols = HOOK_COLUMNS[1:]
        self.cur.execute(f"INSERT INTO saas_bank_hooks ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})",
                         tuple(row[c] for c in cols))
        self.cur.execute("DELETE FROM saas_bank_hooks WHERE signed=%s AND id <= (SELECT id FROM saas_bank_hooks "
                         "WHERE signed=%s ORDER BY id DESC OFFSET %s LIMIT 1)",
                         (row["signed"], row["signed"], HOOK_KEEP[row["signed"]]))

    def hooks(self, before: int, limit: int) -> list[dict[str, Any]]:
        self.cur.execute(f"SELECT {','.join(HOOK_COLUMNS)} FROM saas_bank_hooks WHERE (%s=0 OR id<%s) "
                         "ORDER BY id DESC LIMIT %s", (before, before, limit))
        return [dict(zip(HOOK_COLUMNS, r)) for r in self.cur.fetchall()]

    def drop_hook(self, hook_id: int) -> bool:
        self.cur.execute("DELETE FROM saas_bank_hooks WHERE id=%s", (hook_id,))
        return self.cur.rowcount == 1

    def blocked(self, org: str) -> bool:
        self.cur.execute("SELECT 1 FROM saas_bank_blocks WHERE org_id=%s", (org,))
        return self.cur.fetchone() is not None

    def set_blocked(self, org: str, on: bool, actor: str, note: str) -> None:
        if on:
            self.cur.execute("INSERT INTO saas_bank_blocks (org_id,note,actor,ts) VALUES (%s,%s,%s,%s) "
                             "ON CONFLICT (org_id) DO NOTHING", (org, note, actor, int(time.time())))
        else:
            self.cur.execute("DELETE FROM saas_bank_blocks WHERE org_id=%s", (org,))

    def _many(self, where: str, args: tuple, limit: int = 1000) -> list[dict[str, Any]]:
        self.cur.execute(f"SELECT {','.join('b.' + c for c in COLUMNS)} FROM saas_bank_tx b "
                         f"LEFT JOIN saas_topups t ON b.code <> '' AND t.ref_code = b.code WHERE {where} "
                         "ORDER BY b.received_at DESC LIMIT %s", (*args, limit))
        return [dict(zip(COLUMNS, r)) for r in self.cur.fetchall()]

    def search(self, statuses: tuple[str, ...], q: str, before: int, limit: int) -> list[dict[str, Any]]:
        where, args = ["TRUE"], []
        if statuses:
            where.append("b.status = ANY(%s)")
            args.append(list(statuses))
        if before:
            where.append("b.received_at < %s")
            args.append(before)
        if q:
            where.append("position(lower(%s) in lower(concat_ws(' ', b.event_id, b.code, b.memo, t.email))) > 0")
            args.append(q)
        return self._many(" AND ".join(where), tuple(args), limit)

    def count(self, statuses: tuple[str, ...]) -> int:
        self.cur.execute("SELECT count(*) FROM saas_bank_tx WHERE status = ANY(%s)", (list(statuses),))
        return int(self.cur.fetchone()[0])

    def by_codes(self, codes: list[str]) -> list[dict[str, Any]]:
        return self._many("b.code = ANY(%s)", (codes,), 5000)

    def between(self, start: int, end: int) -> list[dict[str, Any]]:
        return self._many("b.occurred_at BETWEEN %s AND %s", (start, end), 5000)

    def debit(self, org: str, amount: int, note: str, actor: str) -> None:
        self.ws.apply_cur(self.cur, org, -amount, "adjust", note, actor, True)

    def insert(self, row: dict[str, Any]) -> bool:
        self.cur.execute(f"INSERT INTO saas_bank_tx ({','.join(COLUMNS)}) VALUES ({','.join(['%s'] * len(COLUMNS))}) "
                         "ON CONFLICT (event_id) DO NOTHING", tuple(row[c] for c in COLUMNS))
        return self.cur.rowcount == 1

    def _one(self, sql: str, args: tuple, cols: list[str]) -> dict[str, Any] | None:
        self.cur.execute(sql, args)
        r = self.cur.fetchone()
        return dict(zip(cols, r)) if r else None

    def get(self, event_id: str) -> dict[str, Any] | None:
        return self._one(f"SELECT {','.join(COLUMNS)} FROM saas_bank_tx WHERE event_id=%s FOR UPDATE", (event_id,), COLUMNS)

    def update(self, event_id: str, **fields: Any) -> None:
        cols = [c for c in COLUMNS if c in fields]
        self.cur.execute(f"UPDATE saas_bank_tx SET {','.join(f'{c}=%s' for c in cols)} WHERE event_id=%s",
                         (*[fields[c] for c in cols], event_id))

    def auto_total(self, since: int, org: str = "") -> int:
        self.cur.execute("SELECT COALESCE(SUM(amount),0) FROM saas_bank_tx WHERE status='credited' AND decided_at>=%s "
                         "AND (%s='' OR org_id=%s)", (since, org, org))
        return int(self.cur.fetchone()[0])

    def topup(self, code: str) -> dict[str, Any] | None:
        return self._one(f"SELECT {','.join(self.ws._U)} FROM saas_topups WHERE ref_code=%s FOR UPDATE", (code,), self.ws._U)  # noqa: SLF001

    def close_topup(self, tid: int, by: str, amount: int) -> bool:
        self.cur.execute("UPDATE saas_topups SET status='approved', decided_at=%s, decided_by=%s, amount=%s "
                         "WHERE id=%s AND status='pending'", (int(time.time()), by, amount, tid))
        return self.cur.rowcount == 1

    def credit(self, org: str, amount: int, note: str, actor: str) -> None:
        self.ws.apply_cur(self.cur, org, amount, "topup", note, actor, True)


_lock = threading.RLock()


@contextmanager
def transaction() -> Iterator[Any]:
    """One atomic unit: bank row, top-up request and wallet change together or not at all."""
    ws = wallet.store()
    if isinstance(ws, wallet.PgStore):
        with ws._pg.connection() as conn, conn.cursor() as cur:  # noqa: SLF001
            if not getattr(ws, "bank_schema_ready", False):
                cur.execute(SCHEMA_SQL)
            # Serialise decisions so two transfers cannot both slip under a daily cap.
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('saas_bank_tx'))")
            yield _PgTx(cur, ws)
        ws.bank_schema_ready = True  # only after the commit that created the table
    else:
        with _lock:
            if not hasattr(ws, "bank_rows"):
                ws.bank_rows, ws.bank_blocks = {}, set()
                ws.bank_events, ws.bank_hooks, ws.bank_hook_id = [], [], 0
            yield _MemoryTx(ws.bank_rows, ws.bank_blocks, ws)


def payment_states(code: str) -> list[str]:
    """Statuses of the transfers carrying this order code.

    Waiting customers ask every few seconds, so this reads without the decision lock.
    """
    ws = wallet.store()
    if isinstance(ws, wallet.PgStore) and getattr(ws, "bank_schema_ready", False):
        with ws._pg.connection() as conn, conn.cursor() as cur:  # noqa: SLF001
            cur.execute("SELECT status FROM saas_bank_tx WHERE code=%s", (code,))
            return [r[0] for r in cur.fetchall() if r[0] != "deleted"]
    with transaction() as tx:
        return [r["status"] for r in tx.by_codes([code]) if r["status"] != "deleted"]


def _with_orders(tx: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for row in rows:
        order = tx.topup(row["code"]) if row["code"] else None
        row["order"] = {"status": order["status"], "amount": order["amount"], "email": order["email"]} if order else None
    return rows


def list_rows(status: str = "", limit: int = 50, q: str = "", before: int = 0) -> list[dict[str, Any]]:
    """``status``: "open" (waiting for a person), one status, or "" for everything not deleted."""
    wanted = OPEN if status == "open" else (status,) if status else VISIBLE
    with transaction() as tx:
        return _with_orders(tx, tx.search(wanted, q.strip(), before, limit))


def summary(now: int | None = None) -> dict[str, Any]:
    now = now or int(time.time())
    with transaction() as tx:
        return {"open": tx.count(OPEN), "autoToday": tx.auto_total(_day_start(now)),
                "autoDailyCap": _num("autoDailyCap", 0), "autoApprove": bool(_cfg().get("autoApprove"))}


def is_blocked(org: str) -> bool:
    with transaction() as tx:
        return tx.blocked(org)


def set_blocked(org: str, on: bool, actor: str, note: str = "") -> None:
    with transaction() as tx:
        tx.set_blocked(org, on, actor, note[:200])


def reconcile(statement: str) -> dict[str, Any]:
    """Compare a pasted statement (money in only, one transfer per line) with what was recorded.

    Lines are matched by this website's own order code, never by the bank's reference.  Amounts
    are not compared: statement layouts differ.
    """
    lines = [x.strip() for x in statement.splitlines() if x.strip()]
    if len(lines) > 2000:
        raise wallet.WalletError("bank_statement_too_long")
    listed: dict[str, int] = {}  # code -> number of statement lines carrying it
    no_code: list[str] = []
    for line in lines:
        codes = wallet.find_codes(line)
        for code in codes:
            listed[code] = listed.get(code, 0) + 1
        if not codes:
            no_code.append(line[:200])
    if not listed:
        raise wallet.WalletError("bank_statement_empty")
    matched = 0
    missing: list[dict[str, Any]] = []
    extra: list[dict[str, Any]] = []
    with transaction() as tx:
        rows = tx.by_codes(list(listed))
        for code, times in listed.items():
            found = sorted((r for r in rows if r["code"] == code), key=lambda r: r["occurred_at"])
            order = tx.topup(code)
            # A request an administrator approved by hand has no bank record, but the money is in.
            recorded = len(found) or int(bool(order) and order["status"] == "approved")
            matched += min(times, recorded)
            if times > recorded:
                missing.append({"code": code, "times": times - recorded, "email": (order or {}).get("email", ""),
                                "status": (order or {}).get("status", "")})
            extra += found[times:]  # recorded more often than the bank lists it
        if rows:  # recorded inside the statement's period, yet the statement does not list it
            seen = [r["occurred_at"] for r in rows]
            extra += [r for r in tx.between(min(seen), max(seen))
                      if r["code"] and r["code"] not in listed and r["status"] not in ("manual", "deleted")]
        extra = _with_orders(tx, extra)
    return {"checked": sum(listed.values()), "matched": matched, "missing": missing, "extra": extra, "noCode": no_code[:50]}


def alert(text: str) -> None:
    """Optional chat notification (Slack / Discord incoming webhook); never blocks or fails a payment."""
    url = (os.environ.get("BANK_ALERT_WEBHOOK") or "").strip()
    if not url.startswith("https://"):
        return

    def send() -> None:
        body = json.dumps({"text": text, "content": text}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(url, data=body, headers={"content-type": "application/json"}), timeout=10)
        except Exception as exc:  # noqa: BLE001
            print(f"[bank] alert failed: {type(exc).__name__}", flush=True)

    threading.Thread(target=send, daemon=True).start()


def worker_call(path: str, method: str = "GET") -> dict[str, Any]:
    """Status / retry on the payment Worker (quarantined mails and failed deliveries live there)."""
    base = (os.environ.get("BANK_WORKER_URL") or "").strip().rstrip("/")
    token = (os.environ.get("BANK_WORKER_TOKEN") or "").strip()
    if not base or not token:
        return {"configured": False}
    req = urllib.request.Request(base + path, method=method,
                                 headers={"authorization": f"Bearer {token}", "user-agent": "studio-admin"})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:  # noqa: S310 - operator-configured https URL
            return {"configured": True, "ok": True, **json.load(res)}
    except Exception as exc:  # noqa: BLE001
        return {"configured": True, "ok": False, "error": type(exc).__name__}


# --------------------------------------------------------------------------- decisions


def _day_start(now: int) -> int:
    offset = _num("bankUtcOffsetHours", 7) * 3600
    return (now + offset) // 86400 * 86400 - offset


def _hold_reason(tx: Any, event: dict[str, Any], order: dict[str, Any], now: int) -> str:
    amount = event["amount"]
    if not _cfg().get("autoApprove"):
        return "auto_off"
    if _cfg().get("requireBalanceOk") and not event["balanceOk"]:
        return "balance_unverified"
    if now - event["occurredAt"] > _num("autoMaxAgeHours", 24) * 3600:
        return "stale"
    if tx.blocked(order["org_id"]):
        return "workspace_blocked"
    if order["status"] == "rejected":
        return "order_rejected"
    if amount > _num("autoMax", 0):
        return "over_limit"
    since = _day_start(now)
    if tx.auto_total(since) + amount > _num("autoDailyCap", 0):
        return "daily_cap"
    if tx.auto_total(since, order["org_id"]) + amount > _num("autoOrgDailyCap", 0):
        return "org_daily_cap"
    return ""


def parse_event(data: Any) -> dict[str, Any] | None:
    """Accept only well-formed *incoming* transfers."""
    if not isinstance(data, dict) or data.get("direction") != "in":
        return None
    ints = [data.get(k) for k in ("amount", "balance", "occurredAt")]
    if any(type(v) is not int or abs(v) > 10**12 for v in ints) or ints[0] <= 0:
        return None
    event_id = data.get("id")
    if not isinstance(event_id, str) or not 8 <= len(event_id) <= 80:
        return None
    return {"id": event_id, "amount": ints[0], "balance": ints[1], "occurredAt": ints[2],
            "memo": str(data.get("memo") or "")[:300], "code": str(data.get("code") or "")[:32],
            "balanceOk": data.get("balanceOk") is True}


def receive(event: dict[str, Any], now: int | None = None) -> str:
    """Store one transfer and credit it if every rule passes.  Returns its status or "duplicate"."""
    status = _receive(event, now)
    if status in OPEN:
        alert(f"Bank transfer of {event['amount']:,} is waiting for review ({status}).")
    return status


def detail(event_id: str) -> dict[str, Any] | None:
    """One transfer with its order and everything that happened to it, oldest first."""
    with transaction() as tx:
        row = tx.get(event_id)
        if not row:
            return None
        row = _with_orders(tx, [row])[0]
        events = tx.history(event_id)
    # Transfers recorded before the history existed still show when they arrived.
    if not any(e["action"] == "received" for e in events):
        events.insert(0, {"ts": row["received_at"], "action": "received", "actor": "bank", "note": ""})
    return {**row, "history": events}


def log_hook(outcome: str, ip: str, *, signed: bool, event_id: str = "", body: str = "") -> None:
    """Remember one call to the webhook.  Never allowed to break the payment itself."""
    try:
        with transaction() as tx:
            tx.add_hook({"ts": int(time.time()), "ip": ip[:64], "signed": signed, "outcome": outcome,
                         "event_id": event_id[:80], "body": body[:4000]})
    except Exception as exc:  # noqa: BLE001
        print(f"[bank] webhook log failed: {type(exc).__name__}", flush=True)


def hook_page(before: int = 0, limit: int = 30) -> list[dict[str, Any]]:
    with transaction() as tx:
        return tx.hooks(before, limit)


def delete_hook(hook_id: int) -> bool:
    with transaction() as tx:
        return tx.drop_hook(hook_id)


def delete(event_id: str, actor: str) -> dict[str, Any]:
    """Hide a transfer that moved no money (a test, a mistake).  Reopening brings it back."""
    with transaction() as tx:
        row = tx.get(event_id)
        if not row or row["status"] not in (*OPEN, "dismissed"):
            raise wallet.WalletError("bank_tx_not_deletable")
        now = int(time.time())
        tx.update(event_id, status="deleted", decided_at=now, decided_by=actor)
        tx.log(event_id, now, "delete", actor, "")
        return {**row, "status": "deleted"}


def _receive(event: dict[str, Any], now: int | None = None) -> str:
    now = now or int(time.time())
    row = {"event_id": event["id"], "received_at": now, "occurred_at": event["occurredAt"], "amount": event["amount"],
           "bank_balance": event["balance"], "balance_ok": event["balanceOk"], "memo": event["memo"],
           "code": event["code"], "org_id": "", "status": "unmatched", "reason": "no_code", "decided_at": 0,
           "decided_by": ""}
    with transaction() as tx:
        if not tx.insert(row):
            tx.log(event["id"], now, "duplicate", "bank", "")
            return "duplicate"
        tx.log(event["id"], now, "received", "bank", "")
        order = tx.topup(event["code"]) if event["code"] else None
        if not order:
            if event["code"]:
                tx.update(event["id"], reason="unknown_code")
            tx.log(event["id"], now, "unmatched", "bank", "unknown_code" if event["code"] else "no_code")
            return "unmatched"
        reason = _hold_reason(tx, event, order, now)
        if reason:
            tx.update(event["id"], status="held", reason=reason, org_id=order["org_id"])
            tx.log(event["id"], now, "held", "bank", reason)
            return "held"
        # A request already settled (second transfer, or cancelled) still belongs to that workspace.
        if order["status"] == "pending":
            tx.close_topup(order["id"], "bank", event["amount"])
        tx.credit(order["org_id"], event["amount"], order["ref_code"], "bank")
        tx.update(event["id"], status="credited", reason="", org_id=order["org_id"], decided_at=now, decided_by="bank")
        tx.log(event["id"], now, "credited", "bank", order["ref_code"])
        return "credited"


def reverse(event_id: str, actor: str, note: str = "") -> dict[str, Any]:
    """Take back a credit, once.  Money already spent turns into debt."""
    with transaction() as tx:
        row = tx.get(event_id)
        if not row or row["status"] not in ("credited", "manual"):
            raise wallet.WalletError("bank_tx_not_credited")
        tx.debit(row["org_id"], row["amount"], f"reverse {event_id}", actor)
        tx.update(event_id, status="reversed", decided_at=int(time.time()), decided_by=actor)
        tx.log(event_id, int(time.time()), "reverse", actor, note)
        return {**row, "status": "reversed"}


def reopen(event_id: str, actor: str) -> dict[str, Any]:
    """Put a dismissed or reversed transfer back in the waiting list."""
    with transaction() as tx:
        row = tx.get(event_id)
        if not row or row["status"] not in ("dismissed", "reversed", "deleted"):
            raise wallet.WalletError("bank_tx_not_closed")
        tx.update(event_id, status="held", reason="reopened", decided_at=int(time.time()), decided_by=actor)
        tx.log(event_id, int(time.time()), "reopen", actor, "")
        return {**row, "status": "held"}


def resolve(event_id: str, actor: str, *, ref: str = "", confirm_extra: bool = False, dismiss: bool = False) -> dict[str, Any]:
    """An administrator credits (to the order ``ref``) or dismisses a waiting transfer, once."""
    with transaction() as tx:
        row = tx.get(event_id)
        if not row or row["status"] not in OPEN:
            raise wallet.WalletError("bank_tx_not_open")
        done = {"reason": "", "decided_at": int(time.time()), "decided_by": actor}
        if dismiss:
            tx.update(event_id, status="dismissed", **done)
            tx.log(event_id, done["decided_at"], "dismiss", actor, "")
            return {**row, "status": "dismissed"}
        order = tx.topup((ref or row["code"]).strip().upper())
        if not order:
            raise wallet.WalletError("bank_tx_unknown_ref")
        if order["status"] == "pending":
            tx.close_topup(order["id"], actor, row["amount"])
        elif not confirm_extra:
            # Already settled (maybe approved by hand for this very transfer): ask before adding again.
            raise wallet.WalletError("bank_tx_order_settled")
        tx.credit(order["org_id"], row["amount"], order["ref_code"], actor)
        tx.update(event_id, status="manual", org_id=order["org_id"], code=order["ref_code"], **done)
        tx.log(event_id, done["decided_at"], "credit", actor, order["ref_code"])
        return {**row, "status": "manual", "org_id": order["org_id"], "code": order["ref_code"]}
