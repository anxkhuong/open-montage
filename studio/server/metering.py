"""Per-tenant usage metering and plan quotas (SaaS workstream 3).

Counts three metrics per tenant and period (UTC day / UTC month):
  * ``tokens``        - LLM tokens (recorded from ``usage_store.record_usage``)
  * ``images``        - image generations (charged when a call is admitted)
  * ``video_seconds`` - video seconds (charged on admission; estimated per shot)

Limits come from ``platform.yaml`` -> ``metering`` (never hardcoded). A limit of
0 / missing means unlimited. Disabled by default; enable with
``metering.enabled: true`` or ``STUDIO_METERING_ENABLED=1``.

Tenant / plan resolution is deliberately a thin seam so it can be wired to the
auth-tenancy and billing workstreams without touching this module:
  * ``set_tenant_resolver(fn)``  fn() -> tenant id string
  * ``set_plan_resolver(fn)``    fn(tenant_id) -> plan id string
Defaults: tenant = user's ``tenantId``/``orgId``/``workspaceId`` if present,
else the visitor key (user id or client IP); plan = user's ``planId`` if
present, else ``metering.default_plan``.

Counters live in Redis when configured (shared with the media worker), else in
process memory (see docs/saas/metering-quota.md for durability notes).
"""

from __future__ import annotations

import contextvars
import os
import threading
import time
from typing import Any, Callable

from github_star import GitHubStarError

METRICS = ("tokens", "images", "video_seconds")
PERIODS = ("day", "month")
_KIND_METRIC = {"image": "images", "video": "video_seconds"}

_mem: dict[str, int] = {}
_lock = threading.Lock()
_tenant_resolver: Callable[[], str] | None = None
_plan_resolver: Callable[[str], str] | None = None


class MeteringError(GitHubStarError):
    """Raised when a tenant is over its plan limit (HTTP 403, code quota_exceeded)."""

    def __init__(self, message: str, *, metric: str = "", period: str = "", limit: int = 0):
        super().__init__(message, code="quota_exceeded")
        self.metric = metric
        self.period = period
        self.limit = limit


# --------------------------------------------------------------------- config
def _cfg() -> dict[str, Any]:
    try:
        from platform_config import load_platform_config

        return dict(load_platform_config().get("metering") or {})
    except Exception:
        return {}


def enabled() -> bool:
    env = (os.environ.get("STUDIO_METERING_ENABLED") or "").strip().lower()
    if env:
        return env not in {"0", "false", "off", "no"}
    return bool(_cfg().get("enabled"))


def default_plan() -> str:
    return str(_cfg().get("default_plan") or "free")


def video_seconds_per_shot() -> int:
    try:
        return max(1, int(_cfg().get("video_seconds_per_shot") or 5))
    except (TypeError, ValueError):
        return 5


def plan_limits(plan: str) -> dict[str, dict[str, int]]:
    """{period: {metric: limit}} for a plan; unknown plan falls back to default."""
    plans = _cfg().get("plans") or {}
    spec = plans.get(plan) or plans.get(default_plan()) or {}
    raw = spec.get("limits") or {}
    out: dict[str, dict[str, int]] = {}
    for period in PERIODS:
        row = raw.get(period) or {}
        out[period] = {}
        for metric in METRICS:
            try:
                out[period][metric] = max(0, int(row.get(metric) or 0))
            except (TypeError, ValueError):
                out[period][metric] = 0
    return out


def plan_catalog() -> list[dict[str, Any]]:
    plans = _cfg().get("plans") or {}
    return [{"id": pid, "label": (spec or {}).get("label") or pid} for pid, spec in plans.items()]


# ------------------------------------------------------------ tenant & plan
def set_tenant_resolver(fn: Callable[[], str] | None) -> None:
    global _tenant_resolver
    _tenant_resolver = fn


def set_plan_resolver(fn: Callable[[str], str] | None) -> None:
    global _plan_resolver
    _plan_resolver = fn


def _user() -> dict[str, Any]:
    try:
        from auth_context import get_current_user

        return get_current_user() or {}
    except Exception:
        return {}


def current_tenant() -> str:
    if _tenant_resolver:
        t = (_tenant_resolver() or "").strip()
        if t:
            return t
    user = _user()
    for key in ("tenantId", "orgId", "workspaceId"):
        v = str(user.get(key) or "").strip()
        if v:
            return f"t:{v}"
    import visitor_quota

    return visitor_quota.visitor_key()


def current_plan(tenant: str | None = None) -> str:
    tenant = tenant or current_tenant()
    if _plan_resolver:
        p = (_plan_resolver(tenant) or "").strip()
        if p:
            return p
    p = str(_user().get("planId") or "").strip()
    return p or default_plan()


# ------------------------------------------------------------------ counters
def _period_id(period: str) -> str:
    return time.strftime("%Y%m%d" if period == "day" else "%Y%m", time.gmtime())


def _key(tenant: str, period: str, metric: str) -> str:
    return f"om:meter:{tenant}:{period}:{_period_id(period)}:{metric}"


def _ttl(period: str) -> int:
    return 2 * 86400 if period == "day" else 35 * 86400


def _redis():
    try:
        import job_queue

        if job_queue.redis_enabled():
            return job_queue.get_redis()
    except Exception:
        return None
    return None


def _incrby(key: str, amount: int, ttl: int) -> int:
    r = _redis()
    if r is not None:
        try:
            n = int(r.incrby(key, amount))
            if n == amount:
                r.expire(key, ttl)
            return n
        except Exception:
            pass
    with _lock:
        _mem[key] = _mem.get(key, 0) + amount
        return _mem[key]


def _get(key: str) -> int:
    r = _redis()
    if r is not None:
        try:
            return int(r.get(key) or 0)
        except Exception:
            pass
    with _lock:
        return _mem.get(key, 0)


def used(tenant: str, period: str, metric: str) -> int:
    return _get(_key(tenant, period, metric))


# ------------------------------------------------------------ record / enforce
def _billed_org(tenant: str) -> str:
    """Workspace id when the money wallet applies to this tenant, else ""."""
    import wallet

    return tenant[2:] if tenant.startswith("t:") and wallet.enabled() else ""


def _over_cap(tenant: str, plan: str, metric: str, added: int) -> int:
    """How much of ``added`` (already counted) lies above the plan's tightest cap."""
    over = 0
    for period in PERIODS:
        cap = plan_limits(plan)[period][metric]
        if cap:
            over = max(over, min(added, used(tenant, period, metric) - cap))
    return max(0, over)


def record(metric: str, amount: int, tenant: str | None = None) -> None:
    """Add usage unconditionally (post-hoc, e.g. actual LLM tokens) and bill it if due."""
    tenant = tenant or current_tenant()
    org = _billed_org(tenant)
    if metric not in METRICS or amount <= 0 or not (enabled() or org):
        return
    for period in PERIODS:
        _incrby(_key(tenant, period, metric), int(amount), _ttl(period))
    if not org or metric != "tokens":
        return
    import wallet

    plan = wallet.effective_plan(org)
    billable = int(amount) if wallet.is_payg(plan) else _over_cap(tenant, plan, metric, int(amount))
    wallet.charge(org, wallet.cost(metric, billable), note=f"tokens:{billable}", force=True)


def record_tokens(tokens: int) -> None:
    record("tokens", tokens)


def _message(metric: str, period: str, limit: int, plan: str) -> str:
    try:
        from ui_messages import ui_msg

        return ui_msg("quota_exceeded", metric=ui_msg(f"quota_metric_{metric}"), period=ui_msg(f"quota_period_{period}"), limit=limit, plan=plan)
    except Exception:
        return f"Plan quota exceeded: {metric} {limit}/{period} ({plan})"


def _no_money(metric: str) -> MeteringError:
    from ui_messages import ui_msg

    err = MeteringError(ui_msg("insufficient_balance"), metric=metric)
    err.code = "insufficient_balance"
    return err


def _require_storage(org: str, kind: str) -> None:
    """A full workspace cannot create more media; text generation stays available."""
    if not org or kind not in _KIND_METRIC:
        return
    import storage_quota
    from ui_messages import ui_msg

    if not storage_quota.fits(org, storage_quota.default_root()):
        raise MeteringError(ui_msg("storage_full"), metric=_KIND_METRIC[kind])


_last_receipt: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("om_last_receipt", default=None)


def last_receipt() -> dict[str, Any] | None:
    """What the latest ``enforce`` in this context took (units and money), or None."""
    return _last_receipt.get()


def refund(receipt: dict[str, Any] | None) -> bool:
    """Give back what ``enforce`` took when the provider produced nothing.  Idempotent."""
    if not receipt or receipt.get("refunded"):
        return False
    receipt["refunded"] = True
    for key in receipt.get("keys") or []:
        _incrby(key, -int(receipt.get("amount") or 0), 1)
    money, org = int(receipt.get("money") or 0), str(receipt.get("org") or "")
    if money > 0 and org:
        import wallet

        try:
            wallet.credit(org, money, kind="refund", note=f"{receipt.get('metric')}:{receipt.get('amount')}", actor="system")
        except Exception:  # noqa: BLE001 - the customer is owed it; an admin can still see the failed generation
            return False
    return True


def enforce(kind: str, *, video_seconds: int | None = None, price: int | None = None) -> None:
    """Admit one generation or raise MeteringError.

    With the wallet on: pay-as-you-go plans pay for every unit; subscription plans are free
    inside their limits and (if ``wallet.overage``) pay per unit above them.
    Text/TTS is only checked here; real token counts are billed by ``record_tokens``.
    """
    _last_receipt.set(None)
    tenant = current_tenant()
    org = _billed_org(tenant)
    if not (enabled() or org):
        return
    import wallet

    _require_storage(org, kind)
    plan = wallet.effective_plan(org) if org else current_plan(tenant)
    limits = plan_limits(plan)
    payg = bool(org) and wallet.is_payg(plan)
    overage = bool(org) and wallet.overage_allowed()
    metric = _KIND_METRIC.get(kind)
    if metric is None:
        if payg:
            if not wallet.can_spend(org):
                raise _no_money("tokens")
            return
        for period in PERIODS:
            cap = limits[period]["tokens"]
            if cap and used(tenant, period, "tokens") >= cap:
                if not overage:
                    raise MeteringError(_message("tokens", period, cap, plan), metric="tokens", period=period, limit=cap)
                if not wallet.can_spend(org):
                    raise _no_money("tokens")
        return
    amount = 1 if metric == "images" else int(video_seconds or video_seconds_per_shot())
    if price and wallet.unit_price(metric):
        # a dearer model uses up more of the plan's quota, a cheaper one less
        amount = max(1, int(int(price) / wallet.unit_price(metric) + 0.5))
    exceeded: tuple[str, int] | None = None
    charged: list[str] = []
    for period in PERIODS:
        cap = 0 if payg else limits[period][metric]
        key = _key(tenant, period, metric)
        n = _incrby(key, amount, _ttl(period))
        charged.append(key)
        if cap > 0 and n > cap and exceeded is None:
            exceeded = (period, cap)
    receipt = {"org": org, "metric": metric, "amount": amount, "keys": charged, "money": 0, "refunded": False}
    if not payg and exceeded is None:
        _last_receipt.set(receipt)
        return
    try:
        if exceeded and not overage:
            raise MeteringError(_message(metric, exceeded[0], exceeded[1], plan), metric=metric, period=exceeded[0], limit=exceeded[1])
        try:
            money = int(price) if price else wallet.cost(metric, amount)
            wallet.charge(org, money, note=f"{metric}:{amount}")
            receipt["money"] = money
        except wallet.WalletError:
            raise _no_money(metric) from None
    except MeteringError:
        for key in charged:
            _incrby(key, -amount, 1)
        raise
    _last_receipt.set(receipt)


# -------------------------------------------------------------------- summary
def summary() -> dict[str, Any]:
    tenant = current_tenant()
    on = enabled() or bool(_billed_org(tenant))
    plan = current_plan(tenant)
    limits = plan_limits(plan)
    periods: dict[str, dict[str, Any]] = {}
    for period in PERIODS:
        row: dict[str, Any] = {}
        for metric in METRICS:
            u = used(tenant, period, metric)
            cap = limits[period][metric]
            row[metric] = {"used": u, "limit": cap, "remaining": max(0, cap - u) if cap else None}
        periods[period] = row
    now = time.gmtime()
    return {
        "enabled": on,
        "tenant": tenant,
        "plan": plan,
        "plans": plan_catalog(),
        "periods": periods,
        "serverTime": int(time.time()),
        "utcDay": time.strftime("%Y-%m-%d", now),
    }


def _reset_for_tests() -> None:
    global _tenant_resolver, _plan_resolver
    with _lock:
        _mem.clear()
    _tenant_resolver = None
    _plan_resolver = None
