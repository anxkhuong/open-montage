"""Request-scoped auth user (contextvars) for per-user secrets / projects."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

_current_user: ContextVar[dict[str, Any] | None] = ContextVar("om_current_user", default=None)


def set_current_user(user: dict[str, Any] | None) -> None:
    _current_user.set(user)


def get_current_user() -> dict[str, Any] | None:
    return _current_user.get()


def current_user_id() -> str:
    user = get_current_user() or {}
    return str(user.get("userId") or user.get("id") or user.get("uid") or "").strip()


def current_scope_id() -> str:
    """Storage scope for per-account data (BYOK keys, credits).

    SaaS users: the workspace (``t_<tenantId>``), so every member shares one key/credit pool
    and data never crosses tenants. Everyone else: the user id (unchanged behaviour).
    """
    user = get_current_user() or {}
    tid = str(user.get("tenantId") or "").strip()
    if user.get("saas") and tid:
        return f"t_{tid}"
    return current_user_id()


def require_user() -> dict[str, Any]:
    user = get_current_user()
    if not user:
        raise PermissionError("login required")
    return user
