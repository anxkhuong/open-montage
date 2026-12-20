"""Password reset and email verification for SaaS accounts (workstream auth-tenancy follow-up).

Tokens are random, single use, short lived, and only their SHA-256 hash is stored. Delivery goes
through a pluggable mailer (``set_mailer``): the default sends NOTHING (the owner wires a real
provider later). Responses never reveal whether an email is registered, and a reset revokes all
existing sessions (token_version bump).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote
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


# ---------------------------------------------------------------- TOTP (RFC 6238, stdlib only)
def _totp_at(secret_b32: str, t: float, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(t // step)), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _vault(secret: str, uid: str, decrypt: bool = False) -> str:
    try:
        import secret_crypto

        f = secret_crypto.decrypt_text if decrypt else secret_crypto.encrypt_text
        return f(secret, f"totp:{uid}")
    except Exception:
        return secret


def _valid_code(secret_b32: str, code: str, now: float | None = None) -> bool:
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) != 6:
        return False
    now = time.time() if now is None else now
    return any(hmac.compare_digest(_totp_at(secret_b32, now + d * 30), code) for d in (-1, 0, 1))


def check_totp(uid: str, code: str) -> bool:
    row = tenancy.get_store().get_totp(uid)
    return bool(row and row["enabled"] and _valid_code(_vault(row["secret"], uid, True), code))


def totp_enroll(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Start enrollment: returns the secret + otpauth URI once. Not active until confirmed."""
    store = tenancy.get_store()
    cur = store.get_totp(user["id"])
    if cur and cur["enabled"]:
        return tenancy._err(409, "two-factor already enabled")
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    store.put_totp(user["id"], _vault(secret, user["id"]), False)
    uri = f"otpauth://totp/OpenMontage:{quote(user['email'])}?secret={secret}&issuer=OpenMontage"
    return 200, {"ok": True, "data": {"secret": secret, "otpauthUri": uri}}


def totp_confirm(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = tenancy.get_store()
    row = store.get_totp(user["id"])
    if not row or row["enabled"]:
        return tenancy._err(400, "no pending enrollment")
    if not _valid_code(_vault(row["secret"], user["id"], True), str(body.get("code") or "")):
        return tenancy._err(400, "invalid code")
    store.put_totp(user["id"], row["secret"], True)
    return 200, {"ok": True, "data": {"enabled": True}}


def totp_disable(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Needs the current password AND a valid code, so a stolen session cannot switch 2FA off."""
    store = tenancy.get_store()
    row = store.get_user(user["id"])
    if not tenancy.verify_password(str(body.get("password") or ""), row["password_hash"]):
        return tenancy._err(403, "password is incorrect")
    if not check_totp(user["id"], str(body.get("code") or "")):
        return tenancy._err(403, "invalid code")
    store.delete_totp(user["id"])
    return 200, {"ok": True, "data": {"enabled": False}}
