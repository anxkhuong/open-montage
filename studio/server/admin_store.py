"""Persistence for the admin console: sign-in/activity log, admin audit trail,
per-workspace plan and the credit ledger.

``MemoryStore`` (tests / no database) and ``PgStore`` expose the same methods.  The
store that matches the tenancy store is picked by ``get()``.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
import uuid
from typing import Any

SCHEMA_SQL = """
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
"""

# --------------------------------------------------------------------------- request meta

COUNT_CAP = 10000  # totals above this are shown as "10000+" (a full COUNT(*) over a huge log would lag)

_meta: contextvars.ContextVar[tuple[str, str]] = contextvars.ContextVar("om_request_meta", default=("", ""))


def set_request_meta(ip: str, ua: str) -> None:
    _meta.set((str(ip or "")[:64], str(ua or "")[:300]))


def request_meta() -> tuple[str, str]:
    return _meta.get()


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _wallet_balance(org_id: str) -> int:
    import wallet

    return wallet.info(org_id)["balance"]


def _wallet_adjust(org_id: str, delta: int, reason: str, actor: str) -> int:
    import wallet

    try:
        return wallet.credit(org_id, delta, note=reason, actor=actor)
    except wallet.WalletError:
        raise ValueError("negative balance") from None


def _wallet_ledger(org_id: str, limit: int) -> list[dict[str, Any]]:
    import wallet

    return [{**t, "reason": t["note"] or t["kind"]} for t in wallet.store().list_tx(org_id, 0, limit)]


# --------------------------------------------------------------------------- memory


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.events: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []
        self.plans: dict[str, str] = {}
        self.ledger: list[dict[str, Any]] = []
        self._seq = 0

    # events
    def add_event(self, e: dict[str, Any]) -> None:
        with self._lock:
            self._seq += 1
            self.events.append({**e, "id": self._seq})

    def query_events(self, *, q: str = "", event: str = "", ok: bool | None = None, user_id: str = "",
                     since: int = 0, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        with self._lock:
            rows = [e for e in reversed(self.events)
                    if (not q or q.lower() in e["email"].lower() or q in e["ip"])
                    and (not event or e["event"] == event)
                    and (ok is None or e["ok"] == ok)
                    and (not user_id or e["user_id"] == user_id)
                    and e["ts"] >= since]
        return [dict(r) for r in rows[offset:offset + limit]], len(rows)

    def last_logins(self, uids: list[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        with self._lock:
            for e in self.events:
                if e["event"] == "login" and e["ok"] and e["user_id"] in uids:
                    out[e["user_id"]] = max(out.get(e["user_id"], 0), e["ts"])
        return out

    def event_days(self, since: int) -> list[dict[str, Any]]:
        with self._lock:
            return [{"ts": e["ts"], "event": e["event"], "ok": e["ok"], "user_id": e["user_id"]}
                    for e in self.events if e["ts"] >= since]

    def delete_events_for(self, uid: str) -> None:
        with self._lock:
            self.events = [e for e in self.events if e["user_id"] != uid]

    def login_aggregate(self, now: int, days: int = 30) -> dict[str, Any]:
        since = now - (days - 1) * 86400
        with self._lock:
            evs = [e for e in self.events if e["ts"] >= since and e["event"] == "login"]
        by_day: dict[str, dict[str, int]] = {}
        for e in evs:
            d = by_day.setdefault(time.strftime("%Y-%m-%d", time.gmtime(e["ts"])), {"logins": 0, "failed": 0})
            d["logins" if e["ok"] else "failed"] += 1
        return {"byDay": by_day,
                "active1": len({e["user_id"] for e in evs if e["ok"] and e["ts"] >= now - 86400}),
                "active7": len({e["user_id"] for e in evs if e["ok"] and e["ts"] >= now - 7 * 86400}),
                "failed24h": sum(1 for e in evs if not e["ok"] and e["ts"] >= now - 86400)}

    def prune_events(self, before: int) -> int:
        with self._lock:
            n = len(self.events)
            self.events = [e for e in self.events if e["ts"] >= before]
            return n - len(self.events)

    # audit
    def add_audit(self, e: dict[str, Any]) -> None:
        with self._lock:
            self.audit.append(dict(e))

    def query_audit(self, *, action: str = "", target: str = "", q: str = "", limit: int = 50, offset: int = 0):
        with self._lock:
            rows = [e for e in reversed(self.audit)
                    if (not action or e["action"] == action) and (not target or e["target"] == target)
                    and (not q or q.lower() in (e.get("actorEmail") or "").lower() or q.lower() in e["target"].lower())]
        return [dict(r) for r in rows[offset:offset + limit]], len(rows)

    # plans & credits
    def get_plan(self, org_id: str) -> str:
        return self.plans.get(org_id, "")

    def set_plan(self, org_id: str, plan: str) -> None:
        with self._lock:
            self.plans[org_id] = plan

    def plan_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        with self._lock:
            for p in self.plans.values():
                out[p] = out.get(p, 0) + 1
        return out

    def balance(self, org_id: str) -> int:
        return _wallet_balance(org_id)

    def add_ledger(self, org_id: str, delta: int, reason: str, actor: str) -> int:
        return _wallet_adjust(org_id, delta, reason, actor)

    def list_ledger(self, org_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return _wallet_ledger(org_id, limit)


class PgStore:
    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def _q(self, sql: str, args: tuple = (), fetch: str = "") -> Any:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            return cur.rowcount

    _EV = ["id", "ts", "user_id", "email", "event", "ok", "ip", "ua", "detail"]

    def add_event(self, e: dict[str, Any]) -> None:
        self._q("INSERT INTO saas_login_events (ts,user_id,email,event,ok,ip,ua,detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (e["ts"], e["user_id"], e["email"], e["event"], e["ok"], e["ip"], e["ua"], json.dumps(e.get("detail") or {})))

    @staticmethod
    def _ev(row: Any) -> dict[str, Any]:
        d = dict(zip(PgStore._EV, row))
        d["detail"] = json.loads(d["detail"] or "{}")
        return d

    def query_events(self, *, q: str = "", event: str = "", ok: bool | None = None, user_id: str = "",
                     since: int = 0, limit: int = 50, offset: int = 0):
        where, args = ["ts >= %s"], [since]
        if q:
            where.append("(email ILIKE %s ESCAPE '\\' OR ip ILIKE %s ESCAPE '\\')")
            args += [_like(q), _like(q)]
        if event:
            where.append("event = %s"); args.append(event)
        if ok is not None:
            where.append("ok = %s"); args.append(ok)
        if user_id:
            where.append("user_id = %s"); args.append(user_id)
        w = " AND ".join(where)
        total = self._q(f"SELECT COUNT(*) FROM (SELECT 1 FROM saas_login_events WHERE {w} LIMIT {COUNT_CAP + 1}) t", tuple(args), "one")[0]
        rows = self._q(f"SELECT {','.join(self._EV)} FROM saas_login_events WHERE {w} ORDER BY ts DESC, id DESC LIMIT %s OFFSET %s",
                       (*args, limit, offset), "all")
        return [self._ev(r) for r in rows], int(total)

    def last_logins(self, uids: list[str]) -> dict[str, int]:
        if not uids:
            return {}
        rows = self._q("SELECT user_id, MAX(ts) FROM saas_login_events WHERE event='login' AND ok AND user_id = ANY(%s) GROUP BY user_id",
                       (list(uids),), "all")
        return {r[0]: int(r[1]) for r in rows}

    def event_days(self, since: int) -> list[dict[str, Any]]:
        rows = self._q("SELECT ts,event,ok,user_id FROM saas_login_events WHERE ts >= %s", (since,), "all")
        return [{"ts": int(r[0]), "event": r[1], "ok": r[2], "user_id": r[3]} for r in rows]

    def delete_events_for(self, uid: str) -> None:
        self._q("DELETE FROM saas_login_events WHERE user_id=%s", (uid,))

    def login_aggregate(self, now: int, days: int = 30) -> dict[str, Any]:
        """All in SQL over the ts index: never ships raw rows to Python."""
        since = now - (days - 1) * 86400
        rows = self._q(
            "SELECT to_char(to_timestamp(ts) AT TIME ZONE 'UTC','YYYY-MM-DD'), ok, COUNT(*) FROM saas_login_events "
            "WHERE ts >= %s AND event='login' GROUP BY 1,2", (since,), "all")
        by_day: dict[str, dict[str, int]] = {}
        for day, ok, n in rows:
            by_day.setdefault(day, {"logins": 0, "failed": 0})["logins" if ok else "failed"] += int(n)
        a1 = self._q("SELECT COUNT(DISTINCT user_id) FROM saas_login_events WHERE ts >= %s AND event='login' AND ok", (now - 86400,), "one")[0]
        a7 = self._q("SELECT COUNT(DISTINCT user_id) FROM saas_login_events WHERE ts >= %s AND event='login' AND ok", (now - 7 * 86400,), "one")[0]
        f = self._q("SELECT COUNT(*) FROM saas_login_events WHERE ts >= %s AND event='login' AND NOT ok", (now - 86400,), "one")[0]
        return {"byDay": by_day, "active1": int(a1), "active7": int(a7), "failed24h": int(f)}

    def prune_events(self, before: int) -> int:
        total = 0
        while True:  # small batches: no long locks, no WAL spikes
            n = self._q("DELETE FROM saas_login_events WHERE id IN (SELECT id FROM saas_login_events WHERE ts < %s LIMIT 5000)", (before,))
            total += n
            if n < 5000:
                return total

    def add_audit(self, e: dict[str, Any]) -> None:
        self._q("INSERT INTO saas_admin_audit (id,ts,actor_id,actor_email,action,target,detail) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (e["id"], e["ts"], e.get("actorId") or "", e.get("actorEmail") or "", e["action"], e["target"],
                 json.dumps(e.get("detail") or {})))

    def query_audit(self, *, action: str = "", target: str = "", q: str = "", limit: int = 50, offset: int = 0):
        where, args = ["TRUE"], []
        if action:
            where.append("action = %s"); args.append(action)
        if target:
            where.append("target = %s"); args.append(target)
        if q:
            where.append("(actor_email ILIKE %s ESCAPE '\\' OR target ILIKE %s ESCAPE '\\')")
            args += [_like(q), _like(q)]
        w = " AND ".join(where)
        total = self._q(f"SELECT COUNT(*) FROM saas_admin_audit WHERE {w}", tuple(args), "one")[0]
        rows = self._q(f"SELECT id,ts,actor_id,actor_email,action,target,detail FROM saas_admin_audit WHERE {w} "
                       "ORDER BY ts DESC LIMIT %s OFFSET %s", (*args, limit, offset), "all")
        return [{"id": r[0], "ts": int(r[1]), "actorId": r[2], "actorEmail": r[3], "action": r[4], "target": r[5],
                 "detail": json.loads(r[6] or "{}")} for r in rows], int(total)

    def get_plan(self, org_id: str) -> str:
        row = self._q("SELECT plan FROM saas_org_plans WHERE org_id=%s", (org_id,), "one")
        return row[0] if row else ""

    def set_plan(self, org_id: str, plan: str) -> None:
        self._q("INSERT INTO saas_org_plans (org_id,plan,updated_at) VALUES (%s,%s,%s) "
                "ON CONFLICT (org_id) DO UPDATE SET plan=EXCLUDED.plan, updated_at=EXCLUDED.updated_at",
                (org_id, plan, int(time.time())))

    def plan_counts(self) -> dict[str, int]:
        return {r[0]: int(r[1]) for r in self._q("SELECT plan, COUNT(*) FROM saas_org_plans GROUP BY plan", (), "all")}

    def balance(self, org_id: str) -> int:
        return _wallet_balance(org_id)

    def add_ledger(self, org_id: str, delta: int, reason: str, actor: str) -> int:
        return _wallet_adjust(org_id, delta, reason, actor)

    def list_ledger(self, org_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return _wallet_ledger(org_id, limit)


# --------------------------------------------------------------------------- selection

_cached: tuple[Any, Any] | None = None


def get() -> Any:
    """Store matching the active tenancy store (Postgres when tenancy uses it)."""
    global _cached
    import tenancy

    ts = tenancy.get_store()
    if _cached is None or _cached[0] is not ts:
        _cached = (ts, PgStore() if isinstance(ts, tenancy.PgStore) else MemoryStore())
    return _cached[1]


# --------------------------------------------------------------------------- event logging


def log_event(event: str, *, user_id: str = "", email: str = "", ok: bool = True, detail: dict[str, Any] | None = None) -> None:
    """Never raises: logging must not break sign-in."""
    try:
        ip, ua = request_meta()
        get().add_event({"ts": int(time.time()), "user_id": user_id or "", "email": (email or "").lower(), "event": event,
                         "ok": bool(ok), "ip": ip, "ua": ua, "detail": detail or {}})
    except Exception:  # noqa: BLE001
        pass


def plan_for_tenant(tenant: str) -> str:
    """metering plan resolver: tenant is ``t:<orgId>`` (metering.current_tenant)."""
    try:
        import wallet

        return wallet.effective_plan(tenant[2:] if tenant.startswith("t:") else tenant)
    except Exception:  # noqa: BLE001
        return ""
