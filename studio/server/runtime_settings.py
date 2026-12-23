"""Admin-editable runtime settings and the subscription-plan catalogue.

Values are stored as *overrides* of ``platform.yaml`` (dotted paths) in ``saas_settings``.  The
override map is cached in-process for ``overrideTtlSec`` so the hot path never touches the
database; ``platform_config.load_platform_config()`` merges it, so every existing consumer
(metering, billing, growth pricing, ...) sees admin changes without code changes.

Adding a setting = adding an entry to ``config/admin_settings.json`` (key = dotted path in
platform.yaml, type, bounds, i18n keys).  No code change, no migration.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS saas_settings (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at BIGINT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT ''
);
"""

_FILE = Path(__file__).resolve().parents[1] / "config" / "admin_settings.json"
_registry: dict[str, Any] = {}


def registry() -> dict[str, Any]:
    if not _registry:
        _registry.update(json.loads(_FILE.read_text(encoding="utf-8")))
    return _registry


def _specs() -> dict[str, dict[str, Any]]:
    return {s["key"]: s for g in registry()["groups"] for s in g["settings"]}


# --------------------------------------------------------------------------- stores


class MemoryStore:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[Any, int, str]] = {}

    def init(self) -> None: ...

    def load(self) -> dict[str, tuple[Any, int, str]]:
        return dict(self.rows)

    def put(self, key: str, value: Any, by: str) -> None:
        self.rows[key] = (value, int(time.time() * 1000), by)

    def delete(self, key: str) -> None:
        self.rows.pop(key, None)


class PgStore:
    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend

    def init(self) -> None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def load(self) -> dict[str, tuple[Any, int, str]]:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT key,value,updated_at,updated_by FROM saas_settings")
            return {k: (v, int(t), b) for k, v, t, b in cur.fetchall()}  # jsonb arrives decoded

    def put(self, key: str, value: Any, by: str) -> None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO saas_settings (key,value,updated_at,updated_by) VALUES (%s,%s::jsonb,%s,%s) "
                "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at, updated_by=EXCLUDED.updated_by",
                (key, json.dumps(value, ensure_ascii=False), int(time.time() * 1000), by),
            )

    def delete(self, key: str) -> None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM saas_settings WHERE key=%s", (key,))


_store: Any = None
_store_for: Any = None
_lock = threading.Lock()
_snap: dict[str, Any] = {"at": 0.0, "version": 0, "data": {}, "rows": {}}


def get_store() -> Any:
    global _store, _store_for
    import tenancy

    ts = tenancy.get_store()
    with _lock:
        if _store is None or _store_for is not ts:
            _store = PgStore() if isinstance(ts, tenancy.PgStore) else MemoryStore()
            _store_for = ts
            _snap.update(at=0.0, version=0, data={}, rows={})
            try:
                _store.init()
            except Exception:  # noqa: BLE001
                pass
        return _store


def _refresh(force: bool = False) -> None:
    ttl = float(registry().get("overrideTtlSec", 10))
    if not force and time.time() - _snap["at"] < ttl:
        return
    try:
        rows = get_store().load()
    except Exception:  # noqa: BLE001 - keep serving the last good snapshot
        _snap["at"] = time.time()
        return
    version = sum(r[1] for r in rows.values()) + len(rows)
    _snap.update(at=time.time(), rows=rows, version=version, data={k: r[0] for k, r in rows.items()})


def provider() -> tuple[int, dict[str, Any]]:
    _refresh()
    return _snap["version"], _snap["data"]


def install() -> None:
    import platform_config

    platform_config.set_override_provider(provider)


def invalidate() -> None:
    import platform_config

    _snap["at"] = 0.0
    _refresh(force=True)
    platform_config.load_platform_config.cache_clear()
    platform_config.set_override_provider(provider)


# --------------------------------------------------------------------------- read


def _base() -> dict[str, Any]:
    import platform_config

    return platform_config._load_base()


def _dig(cfg: dict[str, Any], path: str) -> Any:
    node: Any = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _plan_ids() -> list[str]:
    from platform_config import load_platform_config

    return [str(p["id"]) for p in (load_platform_config().get("billing") or {}).get("plans") or []]


def catalog() -> dict[str, Any]:
    import os

    _refresh(force=True)
    base = _base()
    groups = []
    for g in registry()["groups"]:
        items = []
        for s in g["settings"]:
            ov = _snap["rows"].get(s["key"])
            env = s.get("env", "")
            items.append({
                **s,
                "default": _dig(base, s["key"]),
                "value": ov[0] if ov else _dig(base, s["key"]),
                "overridden": ov is not None,
                "updatedAt": ov[1] if ov else 0,
                "updatedBy": ov[2] if ov else "",
                "envLocked": bool(env and os.environ.get(env, "").strip()),
            })
        groups.append({"id": g["id"], "labelKey": g["labelKey"], "settings": items})
    return {"groups": groups, "planIds": _plan_ids()}


# --------------------------------------------------------------------------- write


class SettingError(ValueError):
    def __init__(self, code: str, key: str = "") -> None:
        super().__init__(code)
        self.code, self.key = code, key


def _coerce(spec: dict[str, Any], value: Any) -> Any:
    t, key = spec["type"], spec["key"]
    if t == "bool":
        if isinstance(value, bool):
            return value
        if str(value).lower() in {"1", "true", "yes", "on"}:
            return True
        if str(value).lower() in {"0", "false", "no", "off"}:
            return False
        raise SettingError("setting_invalid", key)
    if t in {"int", "float"}:
        try:
            v: Any = int(value) if t == "int" and not isinstance(value, bool) else float(value)
        except (TypeError, ValueError):
            raise SettingError("setting_invalid", key) from None
        if "min" in spec and v < spec["min"] or "max" in spec and v > spec["max"]:
            raise SettingError("setting_out_of_range", key)
        return v
    if t == "plan":
        if str(value) not in _plan_ids():
            raise SettingError("setting_unknown_plan", key)
        return str(value)
    s = str(value).strip()
    if "pattern" in spec and not re.fullmatch(spec["pattern"], s):
        raise SettingError("setting_invalid", key)
    return s[:200]


def update(actor: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Apply ``{key: value}``; ``None`` resets a key to the platform.yaml default."""
    specs = _specs()
    clean: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in specs:
            raise SettingError("setting_unknown", key)
        clean[key] = None if value is None else _coerce(specs[key], value)
    store = get_store()
    _refresh(force=True)
    before = {k: (_snap["rows"].get(k) or (_dig(_base(), k),))[0] for k in clean}
    by = str(actor.get("email") or actor.get("id") or "")
    for key, value in clean.items():
        if value is None:
            store.delete(key)
        else:
            store.put(key, value, by)
    invalidate()
    return {"before": before, "after": {k: v for k, v in clean.items()}}


# --------------------------------------------------------------------------- plan catalogue

_METRICS = ("tokens", "images", "video_seconds")
_PERIODS = ("day", "month")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")


def _locale_text(key: str, loc: str) -> str:
    if not key:
        return ""
    try:
        data = json.loads((Path(__file__).resolve().parents[1] / "config" / "locales" / f"{loc}.json").read_text(encoding="utf-8"))
        return str(data.get(key) or "")
    except Exception:  # noqa: BLE001
        return ""


def plans_view() -> dict[str, Any]:
    import storage_quota
    from platform_config import load_platform_config

    cfg = load_platform_config()
    billing = cfg.get("billing") or {}
    meter = (cfg.get("metering") or {}).get("plans") or {}
    locales = registry()["locales"]
    plans = []
    for p in billing.get("plans") or []:
        pid = str(p["id"])
        m = meter.get(pid) or {}
        label = m.get("label") if isinstance(m.get("label"), dict) else {}
        name = p.get("name") if isinstance(p.get("name"), dict) else {}
        desc = p.get("desc") if isinstance(p.get("desc"), dict) else {}
        limits = m.get("limits") or {}
        plans.append({
            "id": pid,
            "name": {lc: name.get(lc) or _locale_text(p.get("nameKey", ""), lc) or label.get(lc) or pid for lc in locales},
            "desc": {lc: desc.get(lc) or _locale_text(p.get("descKey", ""), lc) for lc in locales},
            "priceMonthly": p.get("priceMonthly", 0),
            "monthlyCredits": p.get("monthlyCredits", 0),
            "seats": p.get("seats", 1),
            "storageMb": storage_quota.plan_mb(pid, p),
            "features": list(p.get("features") or []),
            "payg": bool(p.get("payg")),
            "limits": {per: {k: int((limits.get(per) or {}).get(k) or 0) for k in _METRICS} for per in _PERIODS},
        })
    counts: dict[str, int] = {}
    try:
        import admin_store

        counts = admin_store.get().plan_counts()
    except Exception:  # noqa: BLE001
        pass
    return {
        "plans": plans,
        "topups": [dict(t) for t in billing.get("topups") or []],
        "currency": billing.get("currency", "USD"),
        "defaultPlan": billing.get("defaultPlan", "free"),
        "features": registry()["planFeatures"],
        "locales": locales,
        "metering": bool((cfg.get("metering") or {}).get("enabled")),
        "orgCounts": counts,
    }


def _num(v: Any, key: str, lo: float, hi: float, as_int: bool = True) -> Any:
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise SettingError("plan_invalid", key) from None
    if n != n or n < lo or n > hi:
        raise SettingError("plan_out_of_range", key)
    return int(n) if as_int else round(n, 2)


def _storage_default(plan_id: str) -> int:
    import storage_quota

    return storage_quota.plan_mb(plan_id, {})


def plans_save(actor: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    locales = registry()["locales"]
    feats = set(registry()["planFeatures"])
    raw = body.get("plans")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
        raise SettingError("plan_invalid", "plans")
    billing_plans: list[dict[str, Any]] = []
    meter_plans: dict[str, Any] = {}
    seen: set[str] = set()
    for p in raw:
        pid = str(p.get("id") or "")
        if not _ID_RE.match(pid):
            raise SettingError("plan_bad_id", pid)
        if pid in seen:
            raise SettingError("plan_duplicate", pid)
        seen.add(pid)
        name = {lc: str((p.get("name") or {}).get(lc) or "").strip()[:60] for lc in locales}
        if not name.get("en"):
            name["en"] = next((v for v in name.values() if v), pid)
        name = {lc: v or name["en"] for lc, v in name.items()}
        desc = {lc: str((p.get("desc") or {}).get(lc) or "").strip()[:240] for lc in locales}
        features = [f for f in (p.get("features") or []) if f in feats]
        billing_plans.append({
            "id": pid, "name": name, "desc": desc,
            "priceMonthly": _num(p.get("priceMonthly", 0), f"{pid}.price", 0, 10_000_000, as_int=False),
            "monthlyCredits": _num(p.get("monthlyCredits", 0), f"{pid}.credits", 0, 1_000_000_000),
            "seats": _num(p.get("seats", 1), f"{pid}.seats", 1, 100_000),
            "storageMb": _num(p.get("storageMb", _storage_default(pid)), f"{pid}.storage", 0, 100_000_000),
            "features": features,
            "payg": bool(p.get("payg")),
        })
        lim = p.get("limits") or {}
        meter_plans[pid] = {"label": name, "limits": {
            per: {k: _num((lim.get(per) or {}).get(k, 0), f"{pid}.{per}.{k}", 0, 10**12) for k in _METRICS} for per in _PERIODS}}
    default = str(body.get("defaultPlan") or billing_plans[0]["id"])
    if default not in seen:
        raise SettingError("plan_default_missing", default)
    topups = []
    for t in body.get("topups") or []:
        tid = str(t.get("id") or "")
        if not _ID_RE.match(tid):
            raise SettingError("plan_bad_id", tid)
        topups.append({"id": tid, "credits": _num(t.get("credits", 0), f"{tid}.credits", 1, 1_000_000_000),
                       "price": _num(t.get("price", 0), f"{tid}.price", 0, 10_000_000, as_int=False)})
    currency = str(body.get("currency") or "USD").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise SettingError("setting_invalid", "billing.currency")
    # A plan that workspaces still use cannot disappear.
    before = plans_view()
    removed = [p["id"] for p in before["plans"] if p["id"] not in seen and before["orgCounts"].get(p["id"], 0) > 0]
    if removed:
        raise SettingError("plan_in_use", ",".join(removed))
    store = get_store()
    by = str(actor.get("email") or actor.get("id") or "")
    for key, value in (("billing.plans", billing_plans), ("billing.topups", topups), ("billing.currency", currency),
                       ("billing.defaultPlan", default), ("metering.plans", meter_plans), ("metering.default_plan", default)):
        store.put(key, value, by)
    invalidate()
    return {"before": {p["id"]: [p["priceMonthly"], p["monthlyCredits"]] for p in before["plans"]},
            "after": {p["id"]: [p["priceMonthly"], p["monthlyCredits"]] for p in billing_plans}}
