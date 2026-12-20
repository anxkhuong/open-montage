"""Password reset and email verification for SaaS accounts (workstream auth-tenancy follow-up).

Tokens are random, single use, short lived, and only their SHA-256 hash is stored. Delivery goes
through a pluggable mailer (``set_mailer``): the default sends NOTHING (the owner wires a real
provider later). Responses never reveal whether an email is registered, and a reset revokes all
existing sessions (token_version bump).
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Callable

import tenancy

RESET_TTL = 3600  # 1 hour
VERIFY_TTL = 3 * 24 * 3600

Mailer = Callable[[dict[str, Any]], None]
_mailer: Mailer | None = None


def set_mailer(fn: Mailer | None) -> None:
    """``fn({"to", "template", "token"})``. Template keys: ``password_reset``, ``verify_email``."""
    global _mailer
    _mailer = fn


def _send(to: str, template: str, token: str) -> None:
    if _mailer is None:
        return
    try:
        _mailer({"to": to, "template": template, "token": token})
    except Exception:  # delivery failure must not leak account existence via a 500
        pass


def _new_token(store: Any, uid: str, purpose: str, ttl: int) -> str:
    raw = secrets.token_urlsafe(32)
    store.put_account_token(tenancy._hash_invite(raw), uid, purpose, int(time.time()) + ttl)
    return raw


def request_password_reset(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = tenancy.get_store()
    email = tenancy._norm_email(body.get("email"))
    user = store.get_user_by_email(email) if tenancy._EMAIL_RE.match(email) else None
    if user and not user.get("disabled"):
        _send(email, "password_reset", _new_token(store, user["id"], "reset", RESET_TTL))
    return 200, {"ok": True, "msg": "if the account exists, an email was sent"}  # same answer either way


def reset_password(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = tenancy.get_store()
    new = str(body.get("newPassword") or "")
    if len(new) < tenancy.MIN_PASSWORD_LEN:
        return tenancy._err(400, f"password must be at least {tenancy.MIN_PASSWORD_LEN} characters")
    uid = store.consume_account_token(tenancy._hash_invite(str(body.get("token") or "")), "reset")
    if not uid:
        return tenancy._err(400, "invalid or expired token")
    store.set_password(uid, tenancy.hash_password(new))  # also bumps token_version -> all sessions revoked
    user = store.get_user(uid)
    if user:
        store.clear_failures(user["email"]) if hasattr(store, "clear_failures") else None
        tenancy._failed_logins.pop(user["email"], None)
    return 200, {"ok": True, "msg": "password updated; please sign in"}


def request_verification(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = tenancy.get_store()
    if store.is_email_verified(user["id"]):
        return 200, {"ok": True, "data": {"verified": True}}
    _send(user["email"], "verify_email", _new_token(store, user["id"], "verify", VERIFY_TTL))
    return 200, {"ok": True, "data": {"verified": False}, "msg": "verification email sent"}


def verify_email(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = tenancy.get_store()
    uid = store.consume_account_token(tenancy._hash_invite(str(body.get("token") or "")), "verify")
    if not uid:
        return tenancy._err(400, "invalid or expired token")
    store.set_email_verified(uid)
    return 200, {"ok": True, "data": {"verified": True}}
