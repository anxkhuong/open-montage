"""Admin console backend (workstream 5).

Platform administrators only. Admin identity = SaaS user whose e-mail is listed in the
env var named by ``config/admin.json`` (``STUDIO_PLATFORM_ADMINS``, comma separated).
Org roles (owner/admin) are tenant-scoped and never grant platform admin.

Functions return ``(http_status, body)`` like ``tenancy``. Errors carry an ``errorKey``
(i18n key in ``config/locales/admin.*.json``) plus an ``error`` fallback string.

Dependencies not merged yet (thin interfaces, in-memory mocks by default):
* billing       -> ``CreditsProvider`` / ``PlanProvider``
* metering      -> usage is not shown yet
* job-reliability -> ``JobProvider`` (failed / dead-letter jobs)
Replace via ``set_providers(...)`` when those branches land.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

import tenancy

_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "admin.json"
_config_cache: dict[str, Any] | None = None


def config() -> dict[str, Any]:
    global _config_cache
    if _config_cache is None:
        _config_cache = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    return _config_cache


# --------------------------------------------------------------------------- providers


class CreditsProvider(Protocol):
    def balance(self, tenant_id: str) -> int: ...
    def adjust(self, tenant_id: str, delta: int, reason: str, actor: str) -> int: ...


class PlanProvider(Protocol):
    def get_plan(self, tenant_id: str) -> str: ...
    def set_plan(self, tenant_id: str, plan: str) -> None: ...


class JobProvider(Protocol):
    def list_failed(self, limit: int) -> list[dict[str, Any]]: ...
    def retry(self, job_id: str) -> bool: ...
    def cancel(self, job_id: str) -> bool: ...


class MockBilling:
    """In-memory stand-in for billing (credits ledger + plan). Not persistent."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bal: dict[str, int] = {}
        self._plan: dict[str, str] = {}

    def balance(self, tenant_id: str) -> int:
        return self._bal.get(tenant_id, 0)

    def adjust(self, tenant_id: str, delta: int, reason: str, actor: str) -> int:
        with self._lock:
            new = self._bal.get(tenant_id, 0) + delta
            if new < 0:
                raise ValueError("balance_negative")
            self._bal[tenant_id] = new
            return new

    def get_plan(self, tenant_id: str) -> str:
        return self._plan.get(tenant_id, default_plan())

    def set_plan(self, tenant_id: str, plan: str) -> None:
        self._plan[tenant_id] = plan


class MockJobs:
    def __init__(self, jobs: list[dict[str, Any]] | None = None) -> None:
        self.jobs = jobs if jobs is not None else []

    def list_failed(self, limit: int) -> list[dict[str, Any]]:
        return [dict(j) for j in self.jobs if j.get("status") in ("failed", "dead")][:limit]

    def _find(self, job_id: str) -> dict[str, Any] | None:
        return next((j for j in self.jobs if j.get("id") == job_id), None)

    def retry(self, job_id: str) -> bool:
        j = self._find(job_id)
        if not j:
            return False
        j["status"] = "queued"
        return True

    def cancel(self, job_id: str) -> bool:
        j = self._find(job_id)
        if not j:
            return False
        j["status"] = "cancelled"
        return True


class StoreBilling:
    """Real provider: plan + credit ledger live in admin_store (Postgres when available).

    The plan really drives quotas: ``metering.set_plan_resolver(admin_store.plan_for_tenant)``.
    """

    def balance(self, tenant_id: str) -> int:
        import admin_store

        return admin_store.get().balance(tenant_id)

    def adjust(self, tenant_id: str, delta: int, reason: str, actor: str) -> int:
        import admin_store

        return admin_store.get().add_ledger(tenant_id, delta, reason, actor)

    def get_plan(self, tenant_id: str) -> str:
        import admin_store

        return admin_store.get().get_plan(tenant_id) or default_plan()

    def set_plan(self, tenant_id: str, plan: str) -> None:
        import admin_store
        import wallet

        wallet.store().set_fields(tenant_id, plan_until=0)  # granted by an admin: no renewal charge

        admin_store.get().set_plan(tenant_id, plan)


class SocialJobs:
    """Real provider: failed social publish jobs across all tenants."""

    def list_failed(self, limit: int) -> list[dict[str, Any]]:
        import social_publish

        return social_publish.admin_list("failed", limit)

    def retry(self, job_id: str) -> bool:
        import social_publish

        return social_publish.admin_retry(job_id)

    def cancel(self, job_id: str) -> bool:
        import social_publish

        return social_publish.admin_cancel(job_id)


_billing: Any = StoreBilling()
_jobs: Any = SocialJobs()
_mocks_active = False


def set_providers(*, billing: Any | None = None, jobs: Any | None = None) -> None:
    global _billing, _jobs, _mocks_active
    if billing is not None:
        _billing = billing
    if jobs is not None:
        _jobs = jobs
    _mocks_active = False


# --------------------------------------------------------------------------- audit log


class AuditLog:
    """Append-only. Memory ring + optional JSONL file (env STUDIO_AUDIT_LOG_PATH).

    TODO(postgres): persist in a table when PgStore is exercised in CI.
    """

    def __init__(self, path: str | None = None) -> None:
        self._lock = threading.Lock()
        self._entries: list[dict[str, Any]] = []
        self._path = path

    def _file(self) -> str | None:
        return self._path or os.environ.get(config()["auditLogPathEnv"], "") or None

    def record(self, actor: dict[str, Any], action: str, target: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {"id": uuid.uuid4().hex, "ts": int(time.time()), "actorId": actor.get("id"),
                 "actorEmail": actor.get("email"), "action": action, "target": target,
                 "detail": detail or {}}
        with self._lock:
            self._entries.append(entry)
            path = self._file()
            if path:
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def list(self, limit: int, action: str = "", target: str = "") -> list[dict[str, Any]]:
        with self._lock:
            rows = [e for e in reversed(self._entries)
                    if (not action or e["action"] == action) and (not target or e["target"] == target)]
        return rows[:limit]


class StoreAudit:
    """Persistent audit trail (admin_store: Postgres table or memory)."""

    def record(self, actor: dict[str, Any], action: str, target: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        import admin_store

        entry = {"id": uuid.uuid4().hex, "ts": int(time.time()), "actorId": actor.get("id"),
                 "actorEmail": actor.get("email"), "action": action, "target": target, "detail": detail or {}}
        admin_store.get().add_audit(entry)
        return entry

    def list(self, limit: int, action: str = "", target: str = "", q: str = "", offset: int = 0):
        import admin_store

        rows, _ = admin_store.get().query_audit(action=action, target=target, q=q, limit=limit, offset=offset)
        return rows

    def page(self, limit: int, offset: int, action: str = "", target: str = "", q: str = ""):
        import admin_store

        return admin_store.get().query_audit(action=action, target=target, q=q, limit=limit, offset=offset)


_audit: Any = StoreAudit()


def audit() -> AuditLog:
    return _audit


def set_audit(log: AuditLog) -> None:
    global _audit
    _audit = log


# --------------------------------------------------------------------------- access


def admin_path() -> str:
    """URL path of the admin UI (own entry point, not part of the normal app nav).

    Set STUDIO_ADMIN_PATH to something unguessable in production, e.g. /console-7f3a9c.
    """
    cfg = config()
    raw = (os.environ.get(cfg["pathEnv"]) or cfg["defaultPath"]).strip()
    return "/" + raw.strip("/")


def ip_allowed(headers: Any, peer: str) -> bool:
    """Optional network allowlist (comma-separated IPs/CIDRs); empty = no restriction."""
    import ipaddress

    raw = os.environ.get(config()["allowedIpsEnv"], "")
    nets = [t.strip() for t in raw.split(",") if t.strip()]
    if not nets:
        return True
    from rate_limit import client_key

    ip = client_key(headers, peer).removeprefix("ip:")
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for n in nets:
        try:
            if addr in ipaddress.ip_network(n, strict=False):
                return True
        except ValueError:
            continue
    return False


def admin_emails() -> set[str]:
    raw = os.environ.get(config()["adminEmailsEnv"], "")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_admin(user: dict[str, Any] | None) -> bool:
    """Re-checked per request against the live store (disabled users never pass)."""
    if not user or not user.get("saas") or not tenancy.enabled():
        return False
    if str(user.get("email") or "").lower() not in admin_emails():
        return False
    store = tenancy.get_store()
    stored = store.get_user(str(user.get("id")))
    if not stored or stored.get("disabled"):
        return False
    if os.environ.get("STUDIO_ADMIN_REQUIRE_2FA", "1").strip() == "0":
        return True
    mfa = store.get_totp(str(user.get("id")))
    return bool(mfa and mfa.get("enabled"))


def _err(status: int, key: str, fallback: str) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": fallback, "errorKey": key}


def plan_ids() -> list[str]:
    """Plan catalogue ids (admin-editable, see runtime_settings); admin.json is only the fallback."""
    try:
        from platform_config import load_platform_config

        ids = [str(p["id"]) for p in (load_platform_config().get("billing") or {}).get("plans") or []]
        if ids:
            return ids
    except Exception:  # noqa: BLE001
        pass
    return list(config()["plans"])


def default_plan() -> str:
    try:
        from platform_config import load_platform_config

        d = str((load_platform_config().get("billing") or {}).get("defaultPlan") or "")
        if d in plan_ids():
            return d
    except Exception:  # noqa: BLE001
        pass
    return plan_ids()[0]


def _forbidden() -> tuple[int, dict[str, Any]]:
    return _err(403, "admin_forbidden", "administrators only")


def _limit(raw: Any) -> int:
    cfg = config()
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = cfg["pageSize"]
    return max(1, min(n, cfg["maxPageSize"]))


# --------------------------------------------------------------------------- user store adapter


def _all_users(store: Any) -> list[dict[str, Any]]:
    if hasattr(store, "users"):  # MemoryStore
        return [dict(u) for u in store.users.values()]
    return store._all(  # PgStore
        "SELECT id,email,name,token_version,disabled,EXTRACT(EPOCH FROM created_at)::bigint FROM saas_users ORDER BY created_at DESC",
        (), ["id", "email", "name", "token_version", "disabled", "created_at"])


def _set_disabled(store: Any, uid: str, disabled: bool) -> None:
    if hasattr(store, "users"):
        with store._lock:
            store.users[uid]["disabled"] = disabled
            store.users[uid]["token_version"] += 1  # kill live sessions immediately
        return
    store._exec("UPDATE saas_users SET disabled=%s, token_version=token_version+1 WHERE id=%s", (disabled, uid))


def _public_user(store: Any, u: dict[str, Any]) -> dict[str, Any]:
    orgs = store.list_user_orgs(u["id"])
    return {"id": u["id"], "email": u["email"], "name": u.get("name", ""), "disabled": bool(u.get("disabled")),
            "createdAt": u.get("created_at"), "isAdmin": u["email"].lower() in admin_emails(),
            "orgs": [{"id": o["id"], "name": o["name"], "role": o["role"],
                      "plan": _billing.get_plan(o["id"]), "credits": _billing.balance(o["id"])} for o in orgs]}


# --------------------------------------------------------------------------- API


def overview(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    users = _all_users(tenancy.get_store())
    return 200, {"ok": True, "users": len(users), "disabled": sum(1 for u in users if u.get("disabled")),
                 "plans": plan_ids(), "mocked": _mocks_active}


def list_users(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    store = tenancy.get_store()
    q = str(query.get("q") or "").strip().lower()
    rows = [u for u in _all_users(store) if not q or q in u["email"].lower() or q in (u.get("name") or "").lower()]
    rows.sort(key=lambda u: u.get("created_at") or 0, reverse=True)
    return 200, {"ok": True, "users": [_public_user(store, u) for u in rows[:_limit(query.get("limit"))]]}


def set_user_disabled(user: dict[str, Any], uid: str, disabled: bool, reason: str = "") -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    store = tenancy.get_store()
    target = store.get_user(uid)
    if not target:
        return _err(404, "admin_user_not_found", "user not found")
    if disabled:
        if uid == user["id"]:
            return _err(400, "admin_cannot_disable_self", "cannot disable yourself")
        if target["email"].lower() in admin_emails():
            return _err(400, "admin_cannot_disable_admin", "cannot disable another administrator")
    _set_disabled(store, uid, disabled)
    audit().record(user, "user.disable" if disabled else "user.enable", uid,
                   {"email": target["email"], "reason": reason.strip()})
    return 200, {"ok": True, "userId": uid, "disabled": disabled}


def set_org_plan(user: dict[str, Any], org_id: str, plan: str) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    if plan not in plan_ids():
        return _err(400, "admin_invalid_plan", "unknown plan")
    if not tenancy.get_store().get_org(org_id):
        return _err(404, "admin_user_not_found", "organization not found")
    prev = _billing.get_plan(org_id)
    _billing.set_plan(org_id, plan)
    audit().record(user, "plan.set", org_id, {"from": prev, "to": plan})
    return 200, {"ok": True, "orgId": org_id, "plan": plan}


def adjust_credits(user: dict[str, Any], org_id: str, delta: Any, reason: str) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    reason = str(reason or "").strip()
    if not reason:
        return _err(400, "admin_reason_required", "reason required")
    try:
        d = int(delta)
    except (TypeError, ValueError):
        return _err(400, "admin_invalid_amount", "invalid amount")
    if d == 0 or abs(d) > config()["maxCreditAdjust"] or isinstance(delta, bool):
        return _err(400, "admin_invalid_amount", "invalid amount")
    if not tenancy.get_store().get_org(org_id):
        return _err(404, "admin_user_not_found", "organization not found")
    try:
        bal = _billing.adjust(org_id, d, reason, user["id"])
    except ValueError:
        return _err(400, "admin_balance_negative", "balance cannot go negative")
    audit().record(user, "credits.adjust", org_id, {"delta": d, "reason": reason, "balance": bal})
    return 200, {"ok": True, "orgId": org_id, "balance": bal}


def list_failed_jobs(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    return 200, {"ok": True, "jobs": _jobs.list_failed(_limit(query.get("limit"))), "mocked": _mocks_active}


def job_action(user: dict[str, Any], job_id: str, action: str) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    if action not in ("retry", "cancel"):
        return _err(400, "admin_job_not_found", "unknown action")
    ok = _jobs.retry(job_id) if action == "retry" else _jobs.cancel(job_id)
    if not ok:
        return _err(404, "admin_job_not_found", "job not found")
    audit().record(user, f"job.{action}", job_id)
    return 200, {"ok": True, "jobId": job_id, "action": action}


def list_audit(user: dict[str, Any], query: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if not is_admin(user):
        return _forbidden()
    return 200, {"ok": True, "entries": audit().list(_limit(query.get("limit")), str(query.get("action") or ""),
                                                      str(query.get("target") or ""))}
