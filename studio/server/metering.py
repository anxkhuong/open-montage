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
def record(metric: str, amount: int, tenant: str | None = None) -> None:
    """Add usage unconditionally (post-hoc, e.g. actual LLM tokens)."""
    if metric not in METRICS or amount <= 0 or not enabled():
        return
    tenant = tenant or current_tenant()
    for period in PERIODS:
        _incrby(_key(tenant, period, metric), int(amount), _ttl(period))


def record_tokens(tokens: int) -> None:
    record("tokens", tokens)


def _message(metric: str, period: str, limit: int, plan: str) -> str:
    try:
        from ui_messages import ui_msg

        return ui_msg("quota_exceeded", metric=ui_msg(f"quota_metric_{metric}"), period=ui_msg(f"quota_period_{period}"), limit=limit, plan=plan)
    except Exception:
        return f"Plan quota exceeded: {metric} {limit}/{period} ({plan})"


def enforce(kind: str, *, video_seconds: int | None = None) -> None:
    """Admit one generation or raise MeteringError.

    kind "image" / "video" are charged atomically (rolled back if over limit).
    Any other kind (text, tts) is only checked: blocked when tokens are already
    exhausted; the real token count is recorded later via record_tokens.
    """
    if not enabled():
        return
    tenant = current_tenant()
    plan = current_plan(tenant)
    limits = plan_limits(plan)
    metric = _KIND_METRIC.get(kind)
    if metric is None:
        for period in PERIODS:
            cap = limits[period]["tokens"]
            if cap and used(tenant, period, "tokens") >= cap:
                raise MeteringError(_message("tokens", period, cap, plan), metric="tokens", period=period, limit=cap)
        return
    amount = 1 if metric == "images" else int(video_seconds or video_seconds_per_shot())
    charged: list[tuple[str, int]] = []
    for period in PERIODS:
        cap = limits[period][metric]
        if cap <= 0:
            continue
        key = _key(tenant, period, metric)
        n = _incrby(key, amount, _ttl(period))
        charged.append((key, amount))
        if n > cap:
            for k, a in charged:
                _incrby(k, -a, 1)
            raise MeteringError(_message(metric, period, cap, plan), metric=metric, period=period, limit=cap)
    # Unlimited periods are not charged above; count them for display.
    for period in PERIODS:
        if limits[period][metric] <= 0:
            _incrby(_key(tenant, period, metric), amount, _ttl(period))


# -------------------------------------------------------------------- summary
def summary() -> dict[str, Any]:
    on = enabled()
    tenant = current_tenant()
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
