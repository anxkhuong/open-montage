"""Activity log + project index for the admin console.

Design goals (large installs must not lag or block the database):

* **Never on the request path.** ``record()`` only puts a dict on a bounded in-memory queue; a
  single daemon thread flushes batches (one multi-row INSERT per ~200 events / second).  When the
  queue is full events are dropped (and counted) instead of blocking users.
* **Partitioned by month** (``saas_activity_YYYYMM``).  Retention drops whole partitions (O(1), no
  vacuum bloat).  Every read carries a time window, so Postgres prunes partitions.
* **Keyset pagination** on ``(ts, id)`` - no OFFSET, no ``COUNT(*)`` over the big table.
* **Rollups.** Counters per (day, tenant, category, action) are upserted at flush time, so the
  dashboard never scans raw events.
* **Project index** (``saas_project_index``): a narrow table kept current by the store, so the
  admin project list never opens every project file.
* Secrets/PII-ish keys are redacted and long text truncated before anything is stored.

Tunables live in ``platform.yaml -> activity`` (overridable in the admin Settings page); capture
rules live in ``config/activity.json``.  ``MemoryStore`` is used when Postgres is not configured.
"""

from __future__ import annotations

import atexit
import json
import logging
import queue
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("studio.activity")

SCHEMA_SQL = """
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
"""

_RULES_FILE = Path(__file__).resolve().parents[1] / "config" / "activity.json"
_MAINT_LOCK = 74_210_002  # advisory lock: one process runs partition maintenance


# --------------------------------------------------------------------------- config


def _file_cfg() -> dict[str, Any]:
    try:
        return json.loads(_RULES_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


_FILE_CACHE: dict[str, Any] = {}


def rules_config() -> dict[str, Any]:
    if not _FILE_CACHE:
        _FILE_CACHE.update(_file_cfg())
    return _FILE_CACHE


def cfg(key: str, default: Any = None) -> Any:
    """``activity.<key>`` from the merged platform config (admin overrides included)."""
    try:
        from platform_config import load_platform_config

        v = (load_platform_config().get("activity") or {}).get(key)
        if v is not None:
            return v
    except Exception:  # noqa: BLE001
        pass
    v = rules_config().get(key)
    return default if v is None else v


def enabled() -> bool:
    return bool(cfg("enabled", True))


# --------------------------------------------------------------------------- redaction

_SECRET_VALUE = re.compile(r"(sk-[A-Za-z0-9_\-]{16,}|Bearer\s+[A-Za-z0-9._\-]{16,}|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,})")


def _redact_keys() -> tuple[str, ...]:
    return tuple(str(k).lower() for k in (rules_config().get("redactKeys") or ()))


def sanitize(value: Any, *, max_chars: int | None = None, _depth: int = 0) -> Any:
    """Redact secrets and bound size (depth 4, 30 items, ``maxTextChars`` per string)."""
    limit = int(max_chars or cfg("maxTextChars", 4000))
    if _depth > 4:
        return "…"
    if isinstance(value, str):
        v = _SECRET_VALUE.sub("***", value)
        return v if len(v) <= limit else v[:limit] + f"…[+{len(v) - limit}]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        bad = _redact_keys()
        for i, (k, v) in enumerate(value.items()):
            if i >= 40:
                out["…"] = f"+{len(value) - 40} keys"
                break
            ks = str(k)
            out[ks] = "***" if any(b in ks.lower() for b in bad) else sanitize(v, max_chars=limit, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        items = [sanitize(v, max_chars=limit, _depth=_depth + 1) for v in list(value)[:30]]
        if len(value) > 30:
            items.append(f"…+{len(value) - 30}")
        return items
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return sanitize(str(value), max_chars=limit, _depth=_depth + 1)


# --------------------------------------------------------------------------- helpers


def _day(ts_ms: int) -> int:
    return int(datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y%m%d"))


def _month_bounds(year: int, month: int) -> tuple[int, int]:
    a = datetime(year, month, 1, tzinfo=timezone.utc)
    b = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)
    return int(a.timestamp() * 1000), int(b.timestamp() * 1000)


def encode_cursor(ts: int, id_: int) -> str:
    return f"{ts}.{id_}"


def decode_cursor(c: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"(\d{1,16})\.(\d{1,18})", c or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


# --------------------------------------------------------------------------- stores


class MemoryStore:
    """Tests / no database.  Ring buffer bounded by ``memoryMax``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self.events: list[dict[str, Any]] = []
        self.daily: dict[tuple[int, str, str], list[Any]] = {}
        self.projects: dict[str, dict[str, Any]] = {}

    def init(self) -> None: ...

    def maintain(self, retention_days: int) -> dict[str, Any]:
        cutoff = int((time.time() - retention_days * 86400) * 1000)
        with self._lock:
            self.events = [e for e in self.events if e["ts"] >= cutoff]
        return {"dropped": []}

    def add_events(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            for r in rows:
                self._seq += 1
                self.events.append({**r, "id": self._seq})
                k = (_day(r["ts"]), r["tenant_id"], r["action"])
                d = self.daily.setdefault(k, [r["category"], 0, 0])
                d[1] += 1
                d[2] += 0 if r["ok"] else 1
            over = len(self.events) - 20000
            if over > 0:
                del self.events[:over]

    def query(self, *, since: int, until: int, user_id: str = "", tenant_id: str = "", category: str = "",
              action: str = "", target: str = "", q: str = "", ok: bool | None = None,
              cursor: tuple[int, int] | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = list(self.events)
        out = []
        ql = q.lower()
        for e in sorted(rows, key=lambda r: (r["ts"], r["id"]), reverse=True):
            if not (since <= e["ts"] <= until):
                continue
            if cursor and (e["ts"], e["id"]) >= cursor:
                continue
            if user_id and e["user_id"] != user_id:
                continue
            if tenant_id and e["tenant_id"] != tenant_id:
                continue
            if category and e["category"] != category:
                continue
            if action and not e["action"].startswith(action):
                continue
            if target and e["target"] != target:
                continue
            if ok is not None and bool(e["ok"]) != ok:
                continue
            if ql and ql not in json.dumps(e["detail"], ensure_ascii=False).lower() and ql not in e["email"].lower() \
                    and ql not in e["action"].lower() and ql not in e["target"].lower():
                continue
            out.append(e)
            if len(out) >= limit:
                break
        return out

    def rollup(self, since_day: int, tenant_id: str = "") -> list[dict[str, Any]]:
        out: dict[tuple[int, str], dict[str, Any]] = {}
        with self._lock:
            for k, v in self.daily.items():
                if k[0] >= since_day and (not tenant_id or k[1] == tenant_id):
                    r = out.setdefault((k[0], k[2]), {"day": k[0], "action": k[2], "category": v[0], "n": 0, "fails": 0})
                    r["n"] += v[1]
                    r["fails"] += v[2]
        return list(out.values())

    def index_upsert(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            for r in rows:
                self.projects[r["project_id"]] = dict(r)

    def index_delete(self, ids: list[str]) -> None:
        with self._lock:
            for i in ids:
                self.projects.pop(i, None)

    def index_query(self, *, q: str = "", owner_id: str = "", tenant_id: str = "",
                    cursor: tuple[int, str] | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = list(self.projects.values())
        ql = q.lower()
        rows = [r for r in rows if (not owner_id or r["owner_id"] == owner_id) and (not tenant_id or r["tenant_id"] == tenant_id)
                and (not ql or ql in r["title"].lower() or ql == r["project_id"])]
        rows.sort(key=lambda r: (r["updated_at"], r["project_id"]), reverse=True)
        if cursor:
            rows = [r for r in rows if (r["updated_at"], r["project_id"]) < cursor]
        return rows[:limit]

    def index_count(self) -> int:
        return len(self.projects)

    def index_counts(self, owner_ids: list[str]) -> dict[str, int]:
        out: dict[str, int] = {}
        with self._lock:
            for r in self.projects.values():
                if r["owner_id"] in owner_ids and not r["deleted"]:
                    out[r["owner_id"]] = out.get(r["owner_id"], 0) + 1
        return out

    def index_get(self, pid: str) -> dict[str, Any] | None:
        return self.projects.get(pid)


class PgStore:
    _COLS = "ts,user_id,email,tenant_id,category,action,target,ok,status,ip,imp,detail"

    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend

    def init(self) -> None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)
        self.maintain(int(cfg("retentionDays", 90)))

    def _x(self, sql: str, args: tuple = (), fetch: bool = False) -> Any:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall() if fetch else cur.rowcount

    # -- partitions ---------------------------------------------------------
    def maintain(self, retention_days: int) -> dict[str, Any]:
        """Create current + next partitions, drop partitions fully older than retention."""
        ahead = int(cfg("partitionsAhead", 2))
        made: list[str] = []
        dropped: list[str] = []
        now = datetime.now(timezone.utc)
        cutoff = int((time.time() - retention_days * 86400) * 1000)
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (_MAINT_LOCK,))
            if not (cur.fetchone() or [False])[0]:
                return {"skipped": True}
            y, m = now.year, now.month
            for i in range(ahead + 1):
                yy, mm = y + (m - 1 + i) // 12, (m - 1 + i) % 12 + 1
                a, b = _month_bounds(yy, mm)
                name = f"saas_activity_{yy:04d}{mm:02d}"
                try:
                    cur.execute("SAVEPOINT p")
                    cur.execute(f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF saas_activity FOR VALUES FROM (%s) TO (%s)", (a, b))
                    cur.execute("RELEASE SAVEPOINT p")
                    made.append(name)
                except Exception as exc:  # noqa: BLE001 - overlap with default rows: keep going
                    cur.execute("ROLLBACK TO SAVEPOINT p")
                    log.warning("partition %s: %s", name, exc)
            cur.execute("SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid=i.inhrelid "
                        "JOIN pg_class p ON p.oid=i.inhparent WHERE p.relname='saas_activity'")
            for (rel,) in cur.fetchall():
                mt = re.fullmatch(r"saas_activity_(\d{4})(\d{2})", rel)
                if not mt:
                    continue
                _, end = _month_bounds(int(mt.group(1)), int(mt.group(2)))
                if end < cutoff:
                    cur.execute(f"DROP TABLE IF EXISTS {rel}")
                    dropped.append(rel)
            cur.execute("DELETE FROM saas_activity_daily WHERE day < %s", (_day(cutoff),))
            # rows that arrived before their month partition existed live in DEFAULT: trim in small batches
            cur.execute("DELETE FROM saas_activity_default WHERE (ts, id) IN "
                        "(SELECT ts, id FROM saas_activity_default WHERE ts < %s LIMIT 20000)", (cutoff,))
        return {"created": made, "dropped": dropped}

    # -- events -------------------------------------------------------------
    def add_events(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        from psycopg2.extras import execute_values

        vals = [(r["ts"], r["user_id"], r["email"], r["tenant_id"], r["category"], r["action"], r["target"],
                 r["ok"], r["status"], r["ip"], r["imp"], json.dumps(r["detail"], ensure_ascii=False)) for r in rows]
        agg: dict[tuple[int, str, str], list[Any]] = {}
        for r in rows:
            a = agg.setdefault((_day(r["ts"]), r["tenant_id"], r["action"]), [r["category"], 0, 0])
            a[1] += 1
            a[2] += 0 if r["ok"] else 1
        with self._pg.connection() as conn, conn.cursor() as cur:
            execute_values(cur, f"INSERT INTO saas_activity ({self._COLS}) VALUES %s", vals,
                           template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)", page_size=500)
            execute_values(
                cur,
                "INSERT INTO saas_activity_daily (day,tenant_id,category,action,n,fails) VALUES %s "
                "ON CONFLICT (day,tenant_id,action) DO UPDATE SET n=saas_activity_daily.n+EXCLUDED.n, "
                "fails=saas_activity_daily.fails+EXCLUDED.fails",
                [(k[0], k[1], v[0], k[2], v[1], v[2]) for k, v in agg.items()],
            )

    @staticmethod
    def _row(r: Any) -> dict[str, Any]:
        keys = ["id", "ts", "user_id", "email", "tenant_id", "category", "action", "target", "ok", "status", "ip", "imp", "detail"]
        d = dict(zip(keys, r))
        if isinstance(d["detail"], str):
            d["detail"] = json.loads(d["detail"] or "{}")
        return d

    def query(self, *, since: int, until: int, user_id: str = "", tenant_id: str = "", category: str = "",
              action: str = "", target: str = "", q: str = "", ok: bool | None = None,
              cursor: tuple[int, int] | None = None, limit: int = 50) -> list[dict[str, Any]]:
        w, a = ["ts >= %s", "ts <= %s"], [since, until]
        for col, val in (("user_id", user_id), ("tenant_id", tenant_id), ("category", category), ("target", target)):
            if val:
                w.append(f"{col} = %s")
                a.append(val)
        if action:
            w.append("action LIKE %s")
            a.append(action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if ok is not None:
            w.append("ok = %s")
            a.append(ok)
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            w.append("(email ILIKE %s OR action ILIKE %s OR target ILIKE %s OR detail::text ILIKE %s)")
            a += [like, like, like, like]
        if cursor:
            w.append("(ts, id) < (%s, %s)")
            a += [cursor[0], cursor[1]]
        sql = (f"SELECT id,ts,user_id,email,tenant_id,category,action,target,ok,status,ip,imp,detail FROM saas_activity "
               f"WHERE {' AND '.join(w)} ORDER BY ts DESC, id DESC LIMIT %s")
        return [self._row(r) for r in self._x(sql, tuple(a + [limit]), True)]

    def rollup(self, since_day: int, tenant_id: str = "") -> list[dict[str, Any]]:
        sql = "SELECT day,action,category,SUM(n),SUM(fails) FROM saas_activity_daily WHERE day >= %s"
        args: list[Any] = [since_day]
        if tenant_id:
            sql += " AND tenant_id = %s"
            args.append(tenant_id)
        sql += " GROUP BY day,action,category"  # summed in SQL: result size = days x actions, not x tenants
        return [dict(zip(["day", "action", "category", "n", "fails"], (r[0], r[1], r[2], int(r[3]), int(r[4]))))
                for r in self._x(sql, tuple(args), True)]

    # -- project index ------------------------------------------------------
    def index_upsert(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        from psycopg2.extras import execute_values

        with self._pg.connection() as conn, conn.cursor() as cur:
            execute_values(
                cur,
                "INSERT INTO saas_project_index (project_id,owner_id,tenant_id,title,created_at,updated_at,is_public,deleted) VALUES %s "
                "ON CONFLICT (project_id) DO UPDATE SET owner_id=EXCLUDED.owner_id, tenant_id=EXCLUDED.tenant_id, title=EXCLUDED.title, "
                "created_at=EXCLUDED.created_at, updated_at=EXCLUDED.updated_at, is_public=EXCLUDED.is_public, deleted=EXCLUDED.deleted",
                [(r["project_id"], r["owner_id"], r["tenant_id"], r["title"], r["created_at"], r["updated_at"], r["is_public"], r["deleted"])
                 for r in rows],
            )

    def index_delete(self, ids: list[str]) -> None:
        if ids:
            self._x("DELETE FROM saas_project_index WHERE project_id = ANY(%s)", (ids,))

    _PCOLS = ["project_id", "owner_id", "tenant_id", "title", "created_at", "updated_at", "is_public", "deleted"]

    def index_query(self, *, q: str = "", owner_id: str = "", tenant_id: str = "",
                    cursor: tuple[int, str] | None = None, limit: int = 50) -> list[dict[str, Any]]:
        w, a = ["TRUE"], []
        if owner_id:
            w.append("owner_id = %s")
            a.append(owner_id)
        if tenant_id:
            w.append("tenant_id = %s")
            a.append(tenant_id)
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            w.append("(title ILIKE %s OR project_id = %s)")
            a += [like, q]
        if cursor:
            w.append("(updated_at, project_id) < (%s, %s)")
            a += [cursor[0], cursor[1]]
        sql = (f"SELECT {','.join(self._PCOLS)} FROM saas_project_index WHERE {' AND '.join(w)} "
               f"ORDER BY updated_at DESC, project_id DESC LIMIT %s")
        return [dict(zip(self._PCOLS, r)) for r in self._x(sql, tuple(a + [limit]), True)]

    def index_count(self) -> int:
        # planner estimate: O(1) on any table size
        rows = self._x("SELECT reltuples::bigint FROM pg_class WHERE relname='saas_project_index'", (), True)
        est = int(rows[0][0]) if rows else 0
        if est < 1000:  # small / never analysed: exact count is cheap
            return int(self._x("SELECT count(*) FROM saas_project_index", (), True)[0][0])
        return est

    def index_counts(self, owner_ids: list[str]) -> dict[str, int]:
        if not owner_ids:
            return {}
        rows = self._x("SELECT owner_id, COUNT(*) FROM saas_project_index WHERE owner_id = ANY(%s) AND NOT deleted GROUP BY owner_id",
                       (list(owner_ids),), True)
        return {r[0]: int(r[1]) for r in rows}

    def index_get(self, pid: str) -> dict[str, Any] | None:
        rows = self._x(f"SELECT {','.join(self._PCOLS)} FROM saas_project_index WHERE project_id=%s", (pid,), True)
        return dict(zip(self._PCOLS, rows[0])) if rows else None


# --------------------------------------------------------------------------- store selection

_store: Any = None
_store_for: Any = None
_store_lock = threading.Lock()


def get_store() -> Any:
    global _store, _store_for
    import tenancy

    ts = tenancy.get_store()
    with _store_lock:
        if _store is None or _store_for is not ts:
            if _store is not None:
                _writer.flush(5)
            _store = PgStore() if isinstance(ts, tenancy.PgStore) else MemoryStore()
            _store_for = ts
            try:
                _store.init()
            except Exception as exc:  # noqa: BLE001
                log.warning("activity init failed: %s", exc)
        return _store


# --------------------------------------------------------------------------- async writer


class _Writer:
    """Bounded queue + one flusher thread.  Memory store flushes inline (deterministic tests)."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=int(rules_config().get("queueMax", 20000)))
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.written = 0
        self.dropped = 0
        self.failed = 0
        self.last_error = ""
        self._last_maint = 0.0
        self._idle = threading.Event()
        self._idle.set()

    def put(self, kind: str, item: Any) -> None:
        store = get_store()
        if isinstance(store, MemoryStore):
            self._apply(store, [(kind, item)])
            return
        self._ensure_thread()
        try:
            self._idle.clear()
            self._q.put_nowait((kind, item))
        except queue.Full:
            self.dropped += 1

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="activity-writer", daemon=True)
                self._thread.start()

    def _apply(self, store: Any, items: list[tuple[str, Any]]) -> None:
        evs = [i for k, i in items if k == "ev"]
        proj: dict[str, dict[str, Any]] = {}
        gone: set[str] = set()
        for k, i in items:  # coalesce: last write per project wins
            if k == "proj":
                proj[i["project_id"]] = i
                gone.discard(i["project_id"])
            elif k == "gone":
                gone.add(i)
                proj.pop(i, None)
        try:
            if evs:
                store.add_events(evs)
                self.written += len(evs)
            if proj:
                store.index_upsert(list(proj.values()))
            if gone:
                store.index_delete(list(gone))
        except Exception as exc:  # noqa: BLE001
            self.failed += len(items)
            self.last_error = str(exc)[:200]
            log.warning("activity flush failed: %s", exc)

    def _run(self) -> None:
        batch_size = int(rules_config().get("batchSize", 200))
        every = float(rules_config().get("flushSeconds", 1.0))
        while True:
            items: list[tuple[str, Any]] = []
            try:
                items.append(self._q.get(timeout=every))
                while len(items) < batch_size:
                    items.append(self._q.get_nowait())
            except queue.Empty:
                pass
            if items:
                self._apply(get_store(), items)
            if self._q.empty():
                self._idle.set()
            if time.time() - self._last_maint > 3600:
                self._last_maint = time.time()
                try:
                    get_store().maintain(int(cfg("retentionDays", 90)))
                    import admin_store

                    admin_store.get().prune_events(int(time.time()) - int(cfg("retentionDays", 90)) * 86400)
                except Exception as exc:  # noqa: BLE001
                    log.warning("activity maintenance failed: %s", exc)

    def flush(self, timeout: float = 5.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if self._q.empty():
                time.sleep(0.05)
                if self._q.empty():
                    return True
            time.sleep(0.05)
        return False

    def stats(self) -> dict[str, Any]:
        return {"queued": self._q.qsize(), "written": self.written, "dropped": self.dropped,
                "failed": self.failed, "lastError": self.last_error}


_writer = _Writer()
atexit.register(lambda: _writer.flush(3))


def flush(timeout: float = 5.0) -> bool:
    return _writer.flush(timeout)


def stats() -> dict[str, Any]:
    return _writer.stats()


# --------------------------------------------------------------------------- public API


def _actor() -> dict[str, Any]:
    try:
        from auth_context import get_current_user

        return get_current_user() or {}
    except Exception:  # noqa: BLE001
        return {}


def record(action: str, *, category: str = "other", target: str = "", ok: bool = True, status: int = 0,
           detail: dict[str, Any] | None = None, user: dict[str, Any] | None = None, user_id: str = "",
           tenant_id: str = "", email: str = "", ip: str = "", imp: str = "") -> None:
    """Queue one activity event.  Never raises, never blocks."""
    try:
        if not enabled():
            return
        u = user if user is not None else _actor()
        if not ip:
            import admin_store

            ip = admin_store.request_meta()[0]
        _writer.put("ev", {
            "ts": int(time.time() * 1000),
            "user_id": user_id or str(u.get("userId") or u.get("id") or ""),
            "email": (email or str(u.get("email") or "")).lower()[:200],
            "tenant_id": tenant_id or str(u.get("tenantId") or u.get("orgId") or ""),
            "category": category if category in (rules_config().get("categories") or [category]) else "other",
            "action": str(action)[:80],
            "target": str(target)[:200],
            "ok": bool(ok),
            "status": int(status or 0),
            "ip": ip[:64],
            "imp": str(imp or u.get("impersonatedBy") or "")[:64],
            "detail": sanitize(detail or {}),
        })
    except Exception:  # noqa: BLE001
        pass


def _iso_ms(s: Any) -> int:
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:  # noqa: BLE001
        return 0


def index_project(project: dict[str, Any]) -> None:
    """Called by the project store on every save (coalesced + batched)."""
    try:
        pid = str(project.get("id") or "")
        if not pid:
            return
        _writer.put("proj", {
            "project_id": pid, "owner_id": str(project.get("ownerId") or ""), "tenant_id": str(project.get("tenantId") or ""),
            "title": str(project.get("title") or pid)[:300], "created_at": _iso_ms(project.get("createdAt")),
            "updated_at": _iso_ms(project.get("updatedAt")) or int(time.time() * 1000),
            "is_public": bool(project.get("public")), "deleted": bool(project.get("deletedAt")),
        })
    except Exception:  # noqa: BLE001
        pass


def unindex_project(pid: str) -> None:
    try:
        _writer.put("gone", pid)
    except Exception:  # noqa: BLE001
        pass


def project_owner(pid: str) -> tuple[str, str]:
    """(ownerId, tenantId) from the index; ('','') when unknown.  Small LRU keeps workers off the DB."""
    hit = _owner_cache.get(pid)
    if hit is not None:
        return hit
    try:
        row = get_store().index_get(pid)
    except Exception:  # noqa: BLE001
        row = None
    val = (row["owner_id"], row["tenant_id"]) if row else ("", "")
    if row:
        if len(_owner_cache) > 5000:
            _owner_cache.clear()
        _owner_cache[pid] = val
    return val


_owner_cache: dict[str, tuple[str, str]] = {}


def window(query: dict[str, Any]) -> tuple[int, int]:
    """(since_ms, until_ms) from ``days`` / ``since`` / ``until`` query args, clamped to maxWindowDays."""
    now = int(time.time() * 1000)
    max_days = int(cfg("maxWindowDays", 92))
    try:
        until = int(query.get("until") or now)
    except (TypeError, ValueError):
        until = now
    try:
        days = float(query.get("days") or cfg("defaultWindowDays", 7))
    except (TypeError, ValueError):
        days = 7
    days = min(max(days, 0.01), max_days)
    since = until - int(days * 86400 * 1000)
    try:
        if query.get("since"):
            since = max(int(query["since"]), until - max_days * 86400 * 1000)
    except (TypeError, ValueError):
        pass
    return since, until


def reindex_projects(store: Any, *, pause: float = 0.002, limit: int = 0) -> int:
    """Backfill the project index from the project store (runs in a background thread)."""
    n = 0
    for pid in store.list_ids():
        try:
            st = store.load(pid)
        except Exception:  # noqa: BLE001
            continue
        p = (st or {}).get("project")
        if isinstance(p, dict):
            index_project({**p, "id": p.get("id") or pid})
            n += 1
        if limit and n >= limit:
            break
        time.sleep(pause)
    return n
