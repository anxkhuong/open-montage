"""SaaS accounts + multi-tenant workspaces (organizations).

Enabled with ``STUDIO_SAAS_MODE=1``. Additive: demo tokens and the demo sign-in keep
working when the flag is off.

Model
-----
* user          — email + scrypt password hash, ``token_version`` for revocation
* organization  — the tenant; every project belongs to exactly one (``tenantId``)
* membership    — user <-> org with a role: owner | admin | member | viewer
* invitation    — single-use, expiring, stored only as a SHA-256 hash

Sessions are HMAC-signed tokens (``omsaas.``) carrying ``uid``, ``tid`` (active
tenant) and ``ver``. Every request re-reads the user + membership from the store, so
removing a member, demoting a role, changing a password or logging out takes effect
immediately instead of at token expiry.

All public functions return ``(http_status, body)`` like ``demo_auth``.
Storage: ``MemoryStore`` (tests / no DB) or ``PgStore`` (``DATABASE_URL`` set).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from typing import Any

TOKEN_PREFIX = "omsaas."
TOKEN_TTL_SECONDS = 7 * 24 * 3600
INVITE_TTL_SECONDS = 7 * 24 * 3600
MIN_PASSWORD_LEN = 10
MAX_FAILED_LOGINS = 5
MAX_FAILED_LOGINS_PER_ACCOUNT = 50
LOCKOUT_SECONDS = 15 * 60

ROLES = ("owner", "admin", "member", "viewer")
WRITE_ROLES = {"owner", "admin", "member"}
MANAGE_ROLES = {"owner", "admin"}

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


def enabled() -> bool:
    return os.environ.get("STUDIO_SAAS_MODE", "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------- crypto


def _secret() -> bytes:
    raw = (os.environ.get("STUDIO_SAAS_SECRET") or "").strip()
    if not raw:
        if enabled():
            # Fail closed: never sign tokens with a guessable default in SaaS mode.
            raise RuntimeError("STUDIO_SAAS_SECRET must be set when STUDIO_SAAS_MODE is on")
        raw = "openmontage-saas-dev-only"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        calc = hashlib.scrypt(
            password.encode("utf-8"), salt=_unb64(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(calc, _unb64(digest))
    except Exception:
        return False


def _sign(payload_part: str) -> str:
    return hmac.new(_secret(), payload_part.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_token(user: dict[str, Any], tenant_id: str, ttl: int = TOKEN_TTL_SECONDS, imp: str = "") -> str:
    now = int(time.time())
    payload = {"uid": user["id"], "tid": tenant_id, "ver": user["token_version"], "iat": now, "exp": now + ttl}
    if imp:  # admin impersonation: id of the administrator acting as this user
        payload["imp"] = imp
    part = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"{TOKEN_PREFIX}{part}.{_sign(part)}"


def parse_token(token: str) -> dict[str, Any] | None:
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    body = token[len(TOKEN_PREFIX):]
    if "." not in body:
        return None
    part, sig = body.rsplit(".", 1)
    try:
        if not hmac.compare_digest(_sign(part), sig):
            return None
        payload = json.loads(_unb64(part).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or int(payload.get("exp") or 0) < int(time.time()):
        return None
    return payload


def is_saas_token(token: str | None) -> bool:
    return bool(token) and str(token).startswith(TOKEN_PREFIX)


def _hash_invite(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- stores


class MemoryStore:
    """Process-local store. Used by tests and when no DATABASE_URL is configured."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.users: dict[str, dict[str, Any]] = {}
        self.orgs: dict[str, dict[str, Any]] = {}
        self.members: dict[tuple[str, str], dict[str, Any]] = {}
        self.invites: dict[str, dict[str, Any]] = {}

    def create_user(self, email: str, pw_hash: str, name: str) -> dict[str, Any] | None:
        with self._lock:
            if any(u["email"] == email for u in self.users.values()):
                return None
            u = {"id": uuid.uuid4().hex, "email": email, "password_hash": pw_hash, "name": name,
                 "token_version": 1, "disabled": False, "created_at": int(time.time())}
            self.users[u["id"]] = u
            return dict(u)

    # --- TOTP second factor (secret is stored encrypted by account_security)
    def get_totp(self, uid: str) -> dict[str, Any] | None:
        t = getattr(self, "totp", {}).get(uid)
        return dict(t) if t else None

    def put_totp(self, uid: str, secret: str, enabled: bool) -> None:
        with self._lock:
            self.totp = getattr(self, "totp", {})
            self.totp[uid] = {"secret": secret, "enabled": enabled}

    def delete_totp(self, uid: str) -> None:
        with self._lock:
            getattr(self, "totp", {}).pop(uid, None)

    # --- one-time account tokens (password reset / email verification) + verified flag
    def put_account_token(self, token_hash: str, uid: str, purpose: str, expires: int) -> None:
        with self._lock:
            self.account_tokens = getattr(self, "account_tokens", {})
            self.account_tokens[token_hash] = {"user_id": uid, "purpose": purpose, "expires": expires}

    def consume_account_token(self, token_hash: str, purpose: str) -> str | None:
        with self._lock:
            t = getattr(self, "account_tokens", {}).get(token_hash)
            if not t or t["purpose"] != purpose or t["expires"] < int(time.time()):
                return None
            del self.account_tokens[token_hash]
            return t["user_id"]

    def set_email_verified(self, uid: str) -> None:
        with self._lock:
            self.verified = getattr(self, "verified", set())
            self.verified.add(uid)

    def is_email_verified(self, uid: str) -> bool:
        return uid in getattr(self, "verified", set())

    def register_account(self, email: str, pw_hash: str, name: str, org_name: str):
        """Create user + workspace + owner membership as one unit. Returns (user, org) or None if email taken."""
        with self._lock:
            user = self.create_user(email, pw_hash, name)
            if not user:
                return None
            org = self.create_org(org_name)
            self.add_member(org["id"], user["id"], "owner")
            return user, org

    def get_user(self, uid: str) -> dict[str, Any] | None:
        u = self.users.get(uid)
        return dict(u) if u else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        for u in self.users.values():
            if u["email"] == email:
                return dict(u)
        return None

    def bump_token_version(self, uid: str) -> None:
        with self._lock:
            if uid in self.users:
                self.users[uid]["token_version"] += 1

    def set_password(self, uid: str, pw_hash: str) -> None:
        with self._lock:
            self.users[uid]["password_hash"] = pw_hash
            self.users[uid]["token_version"] += 1

    def create_org(self, name: str) -> dict[str, Any]:
        with self._lock:
            o = {"id": uuid.uuid4().hex, "name": name, "created_at": int(time.time())}
            self.orgs[o["id"]] = o
            return dict(o)

    def get_org(self, org_id: str) -> dict[str, Any] | None:
        o = self.orgs.get(org_id)
        return dict(o) if o else None

    def get_member(self, org_id: str, uid: str) -> dict[str, Any] | None:
        m = self.members.get((org_id, uid))
        return dict(m) if m else None

    def add_member(self, org_id: str, uid: str, role: str) -> None:
        with self._lock:
            self.members[(org_id, uid)] = {"org_id": org_id, "user_id": uid, "role": role}

    def set_member_role(self, org_id: str, uid: str, role: str) -> None:
        with self._lock:
            self.members[(org_id, uid)]["role"] = role

    def remove_member(self, org_id: str, uid: str) -> None:
        with self._lock:
            self.members.pop((org_id, uid), None)

    def list_user_orgs(self, uid: str) -> list[dict[str, Any]]:
        return [{**self.orgs[m["org_id"]], "role": m["role"]}
                for m in self.members.values() if m["user_id"] == uid]

    def list_members(self, org_id: str) -> list[dict[str, Any]]:
        return [{"user_id": m["user_id"], "role": m["role"],
                 "email": self.users[m["user_id"]]["email"], "name": self.users[m["user_id"]]["name"]}
                for m in self.members.values() if m["org_id"] == org_id]

    def count_role(self, org_id: str, role: str) -> int:
        return sum(1 for m in self.members.values() if m["org_id"] == org_id and m["role"] == role)

    def create_invite(self, org_id: str, email: str, role: str, token_hash: str, expires: int, by: str) -> None:
        with self._lock:
            self.invites[token_hash] = {"org_id": org_id, "email": email, "role": role,
                                        "expires": expires, "invited_by": by, "used": False}

    def consume_invite(self, token_hash: str, email: str | None = None) -> dict[str, Any] | None:
        """Atomically mark a valid invite used and return it (single use).

        When ``email`` is given the invite is only consumed if it was issued to that
        address, so a wrong user cannot burn someone else's invitation.
        """
        with self._lock:
            inv = self.invites.get(token_hash)
            if not inv or inv["used"] or inv["expires"] < int(time.time()):
                return None
            if email is not None and inv["email"] != email:
                return None
            inv["used"] = True
            return dict(inv)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS saas_users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    token_version INTEGER NOT NULL DEFAULT 1,
    disabled BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS saas_orgs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS saas_members (
    org_id TEXT NOT NULL REFERENCES saas_orgs(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES saas_users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
    PRIMARY KEY (org_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_saas_members_user ON saas_members (user_id);
CREATE TABLE IF NOT EXISTS saas_login_failures (
    email TEXT PRIMARY KEY,
    n INTEGER NOT NULL,
    first_ts DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_account_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES saas_users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK (purpose IN ('reset','verify')),
    expires BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS saas_totp (
    user_id TEXT PRIMARY KEY REFERENCES saas_users(id) ON DELETE CASCADE,
    secret TEXT NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS saas_verified_emails (
    user_id TEXT PRIMARY KEY REFERENCES saas_users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS saas_invites (
    token_hash TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES saas_orgs(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','member','viewer')),
    expires BIGINT NOT NULL,
    invited_by TEXT NOT NULL,
    used BOOLEAN NOT NULL DEFAULT FALSE
);
"""


class PgStore:
    """PostgreSQL store (psycopg2 via pg_backend.connection()).."""

    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def _one(self, sql: str, args: tuple, cols: list[str]) -> dict[str, Any] | None:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            row = cur.fetchone()
            return dict(zip(cols, row)) if row else None

    def _all(self, sql: str, args: tuple, cols: list[str]) -> list[dict[str, Any]]:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _exec(self, sql: str, args: tuple) -> int:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.rowcount

    _U = ["id", "email", "password_hash", "name", "token_version", "disabled"]

    def register_account(self, email: str, pw_hash: str, name: str, org_name: str):
        """User + workspace + owner membership in ONE transaction (no orphan users on failure)."""
        uid, oid = uuid.uuid4().hex, uuid.uuid4().hex
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO saas_users (id,email,password_hash,name) VALUES (%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING",
                (uid, email, pw_hash, name),
            )
            if not cur.rowcount:
                return None
            cur.execute("INSERT INTO saas_orgs (id,name) VALUES (%s,%s)", (oid, org_name))
            cur.execute("INSERT INTO saas_members (org_id,user_id,role) VALUES (%s,%s,'owner')", (oid, uid))
        return self.get_user(uid), {"id": oid, "name": org_name}

    # --- TOTP second factor (secret is stored encrypted by account_security)
    def get_totp(self, uid: str) -> dict[str, Any] | None:
        return self._one("SELECT secret, enabled FROM saas_totp WHERE user_id=%s", (uid,), ["secret", "enabled"])

    def put_totp(self, uid: str, secret: str, enabled: bool) -> None:
        self._exec(
            "INSERT INTO saas_totp (user_id,secret,enabled) VALUES (%s,%s,%s) "
            "ON CONFLICT (user_id) DO UPDATE SET secret=EXCLUDED.secret, enabled=EXCLUDED.enabled",
            (uid, secret, enabled),
        )

    def delete_totp(self, uid: str) -> None:
        self._exec("DELETE FROM saas_totp WHERE user_id=%s", (uid,))

    # --- one-time account tokens (password reset / email verification) + verified flag
    def put_account_token(self, token_hash: str, uid: str, purpose: str, expires: int) -> None:
        self._exec(
            "INSERT INTO saas_account_tokens (token_hash,user_id,purpose,expires) VALUES (%s,%s,%s,%s)",
            (token_hash, uid, purpose, expires),
        )

    def consume_account_token(self, token_hash: str, purpose: str) -> str | None:
        row = self._one(
            "DELETE FROM saas_account_tokens WHERE token_hash=%s AND purpose=%s AND expires >= %s RETURNING user_id",
            (token_hash, purpose, int(time.time())), ["user_id"],
        )
        return row["user_id"] if row else None

    def set_email_verified(self, uid: str) -> None:
        self._exec("INSERT INTO saas_verified_emails (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))

    def is_email_verified(self, uid: str) -> bool:
        return bool(self._one("SELECT user_id FROM saas_verified_emails WHERE user_id=%s", (uid,), ["user_id"]))

    # --- login failures (shared across workers/replicas)
    def failures(self, email: str) -> tuple[int, float]:
        row = self._one("SELECT n, first_ts FROM saas_login_failures WHERE email=%s", (email,), ["n", "first_ts"])
        return (int(row["n"]), float(row["first_ts"])) if row else (0, 0.0)

    def note_failure(self, email: str, now: float) -> None:
        self._exec(
            "INSERT INTO saas_login_failures (email,n,first_ts) VALUES (%s,1,%s) "
            "ON CONFLICT (email) DO UPDATE SET n = saas_login_failures.n + 1",
            (email, now),
        )

    def clear_failures(self, email: str) -> None:
        self._exec("DELETE FROM saas_login_failures WHERE email=%s", (email,))

    def create_user(self, email: str, pw_hash: str, name: str) -> dict[str, Any] | None:
        uid = uuid.uuid4().hex
        n = self._exec(
            "INSERT INTO saas_users (id,email,password_hash,name) VALUES (%s,%s,%s,%s) ON CONFLICT (email) DO NOTHING",
            (uid, email, pw_hash, name),
        )
        return self.get_user(uid) if n else None

    def get_user(self, uid: str) -> dict[str, Any] | None:
        return self._one("SELECT id,email,password_hash,name,token_version,disabled FROM saas_users WHERE id=%s", (uid,), self._U)

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        return self._one("SELECT id,email,password_hash,name,token_version,disabled FROM saas_users WHERE email=%s", (email,), self._U)

    def bump_token_version(self, uid: str) -> None:
        self._exec("UPDATE saas_users SET token_version=token_version+1 WHERE id=%s", (uid,))

    def set_password(self, uid: str, pw_hash: str) -> None:
        self._exec("UPDATE saas_users SET password_hash=%s, token_version=token_version+1 WHERE id=%s", (pw_hash, uid))

    def create_org(self, name: str) -> dict[str, Any]:
        oid = uuid.uuid4().hex
        self._exec("INSERT INTO saas_orgs (id,name) VALUES (%s,%s)", (oid, name))
        return {"id": oid, "name": name}

    def get_org(self, org_id: str) -> dict[str, Any] | None:
        return self._one("SELECT id,name FROM saas_orgs WHERE id=%s", (org_id,), ["id", "name"])

    def get_member(self, org_id: str, uid: str) -> dict[str, Any] | None:
        return self._one("SELECT org_id,user_id,role FROM saas_members WHERE org_id=%s AND user_id=%s", (org_id, uid), ["org_id", "user_id", "role"])

    def add_member(self, org_id: str, uid: str, role: str) -> None:
        self._exec(
            "INSERT INTO saas_members (org_id,user_id,role) VALUES (%s,%s,%s) ON CONFLICT (org_id,user_id) DO UPDATE SET role=EXCLUDED.role",
            (org_id, uid, role),
        )

    def set_member_role(self, org_id: str, uid: str, role: str) -> None:
        self._exec("UPDATE saas_members SET role=%s WHERE org_id=%s AND user_id=%s", (role, org_id, uid))

    def remove_member(self, org_id: str, uid: str) -> None:
        self._exec("DELETE FROM saas_members WHERE org_id=%s AND user_id=%s", (org_id, uid))

    def list_user_orgs(self, uid: str) -> list[dict[str, Any]]:
        return self._all(
            "SELECT o.id,o.name,m.role FROM saas_members m JOIN saas_orgs o ON o.id=m.org_id WHERE m.user_id=%s",
            (uid,), ["id", "name", "role"],
        )

    def list_members(self, org_id: str) -> list[dict[str, Any]]:
        return self._all(
            "SELECT m.user_id,m.role,u.email,u.name FROM saas_members m JOIN saas_users u ON u.id=m.user_id WHERE m.org_id=%s",
            (org_id,), ["user_id", "role", "email", "name"],
        )

    def count_role(self, org_id: str, role: str) -> int:
        row = self._one("SELECT COUNT(*) FROM saas_members WHERE org_id=%s AND role=%s", (org_id, role), ["n"])
        return int((row or {}).get("n") or 0)

    def create_invite(self, org_id: str, email: str, role: str, token_hash: str, expires: int, by: str) -> None:
        self._exec(
            "INSERT INTO saas_invites (token_hash,org_id,email,role,expires,invited_by) VALUES (%s,%s,%s,%s,%s,%s)",
            (token_hash, org_id, email, role, expires, by),
        )

    def consume_invite(self, token_hash: str, email: str | None = None) -> dict[str, Any] | None:
        if email is None:
            return self._one(
                "UPDATE saas_invites SET used=TRUE WHERE token_hash=%s AND used=FALSE AND expires>=%s RETURNING org_id,email,role",
                (token_hash, int(time.time())), ["org_id", "email", "role"],
            )
        return self._one(
            "UPDATE saas_invites SET used=TRUE WHERE token_hash=%s AND used=FALSE AND expires>=%s AND email=%s RETURNING org_id,email,role",
            (token_hash, int(time.time()), email), ["org_id", "email", "role"],
        )


_store: Any = None
_store_lock = threading.Lock()


def get_store() -> Any:
    global _store
    with _store_lock:
        if _store is None:
            try:
                import pg_backend

                _store = PgStore() if pg_backend.enabled() else MemoryStore()
            except ImportError:  # psycopg2 not installed
                _store = MemoryStore()
        return _store


def set_store(store: Any) -> None:
    """Swap the store (tests)."""
    global _store
    with _store_lock:
        _store = store
    _failed_logins.clear()


# --------------------------------------------------------------------------- helpers

_failed_logins: dict[str, tuple[int, float]] = {}
_failed_lock = threading.Lock()


def _client_ip() -> str:
    try:
        import admin_store

        return admin_store.request_meta()[0]
    except Exception:  # noqa: BLE001
        return ""


def _failure_keys(email: str) -> list[tuple[str, int]]:
    """A stranger's wrong guesses lock their own address out, not the account's owner."""
    ip = _client_ip()
    if not ip:
        return [(email, MAX_FAILED_LOGINS)]
    return [(f"{email}|{ip}", MAX_FAILED_LOGINS), (email, MAX_FAILED_LOGINS_PER_ACCOUNT)]


def _failures(key: str) -> int:
    store = get_store()
    if hasattr(store, "failures"):  # shared (Postgres) state
        n, first = store.failures(key)
        if n and time.time() - first >= LOCKOUT_SECONDS:
            store.clear_failures(key)
            return 0
        return n
    with _failed_lock:
        n, first = _failed_logins.get(key, (0, 0.0))
        if n and time.time() - first >= LOCKOUT_SECONDS:
            _failed_logins.pop(key, None)
            return 0
        return n


def _locked(email: str) -> bool:
    return any(_failures(key) >= limit for key, limit in _failure_keys(email))


def clear_failed_logins(email: str) -> None:
    store = get_store()
    for key, _ in _failure_keys(email):
        if hasattr(store, "clear_failures"):
            store.clear_failures(key)
        with _failed_lock:
            _failed_logins.pop(key, None)


MAX_TRACKED_FAILURES = 10000


def _note_failure(email: str) -> None:
    for key, limit in _failure_keys(email):
        _count_failure(key)
        if _failures(key) == limit:
            _alert_lockout(email)


def _alert_lockout(email: str) -> None:
    try:
        import bank_payments

        name, _, domain = email.partition("@")
        bank_payments.alert(f"Sign-in locked after repeated failures: {name[:2]}***@{domain}")
    except Exception:  # noqa: BLE001
        pass


def _count_failure(email: str) -> None:
    store = get_store()
    if hasattr(store, "note_failure"):
        store.note_failure(email, time.time())
        return
    with _failed_lock:
        if email not in _failed_logins and len(_failed_logins) >= MAX_TRACKED_FAILURES:
            now = time.time()  # bound memory: drop expired entries, then the oldest
            for k in [k for k, (_, t) in _failed_logins.items() if now - t >= LOCKOUT_SECONDS]:
                _failed_logins.pop(k, None)
            if len(_failed_logins) >= MAX_TRACKED_FAILURES:
                _failed_logins.pop(min(_failed_logins, key=lambda k: _failed_logins[k][1]), None)
        n, first = _failed_logins.get(email, (0, time.time()))
        _failed_logins[email] = (n + 1, first)


def _err(status: int, msg: str) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": msg}


_COMMON_PASSWORDS = {
    "1234567890", "12345678910", "123456789a", "0123456789", "0987654321", "qwertyuiop", "1q2w3e4r5t",
    "password12", "password123", "password1234", "passw0rd123", "iloveyou123", "abc1234567",
    "abcdefghij", "matkhau123", "matkhau1234", "admin12345", "admin123456", "welcome123",
}


def password_problem(password: str, email: str = "") -> str:
    """Why a new password is refused, or "" when it is acceptable."""
    if len(password) < MIN_PASSWORD_LEN:
        return f"password must be at least {MIN_PASSWORD_LEN} characters"
    low = password.lower()
    if low in _COMMON_PASSWORDS or len(set(low)) < 5 or (email and low in {email, email.split("@")[0]}):
        return "password is too easy to guess"
    return ""


def _norm_email(email: Any) -> str:
    return str(email or "").strip().lower()


def _session(store: Any, user: dict[str, Any], tenant_id: str) -> dict[str, Any]:
    member = store.get_member(tenant_id, user["id"])
    token = issue_token(user, tenant_id)
    return {
        "token": token, "accessToken": token, "expiresIn": TOKEN_TTL_SECONDS,
        "userId": user["id"], "username": user["name"] or user["email"], "email": user["email"],
        "tenantId": tenant_id, "role": (member or {}).get("role"), "saas": True,
        "orgs": store.list_user_orgs(user["id"]),
    }


# --------------------------------------------------------------------------- auth API


def _is_reserved_admin_email(email: str) -> bool:
    """Without this, whoever signs up first with an administrator's address owns the platform."""
    if os.environ.get("STUDIO_ADMIN_SELF_REGISTER", "").strip() == "1":
        return False
    import admin_console

    return email in admin_console.admin_emails()


def register(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = get_store()
    email = _norm_email(body.get("email"))
    password = str(body.get("password") or "")
    name = str(body.get("name") or "").strip()[:80]
    if not _EMAIL_RE.match(email):
        return _err(400, "invalid email")
    problem = password_problem(password, email)
    if problem:
        return _err(400, problem)
    if _is_reserved_admin_email(email):
        return _err(409, "email already registered")  # administrators are created on the server
    org_name = str(body.get("orgName") or "").strip()[:80] or f"{name or email.split('@')[0]}'s workspace"
    created = store.register_account(email, hash_password(password), name, org_name)
    if not created:
        return _err(409, "email already registered")
    user, org = created
    _emit("register", user=user)
    return 201, {"ok": True, "data": _session(store, user, org["id"]), "msg": "ok"}


LOGIN_HOOKS: list = []


def _emit(event: str, *, user: dict[str, Any] | None = None, email: str = "", ok: bool = True, detail: dict[str, Any] | None = None) -> None:
    try:
        import admin_store

        admin_store.log_event(event, user_id=(user or {}).get("id", ""), email=(user or {}).get("email", "") or email,
                              ok=ok, detail=detail)
    except Exception:  # noqa: BLE001
        pass


def login(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = get_store()
    email = _norm_email(body.get("email"))
    password = str(body.get("password") or "")
    if _locked(email):
        _emit("login", email=email, ok=False, detail={"reason": "locked"})
        return _err(429, "too many failed attempts; try again later")
    user = store.get_user_by_email(email)
    # Always run a hash so response time doesn't reveal whether the email exists.
    ok = verify_password(password, user["password_hash"] if user else hash_password("x"))
    if not user or not ok or user.get("disabled"):
        _note_failure(email)
        reason = "unknown_email" if not user else ("disabled" if ok and user.get("disabled") else "bad_password")
        _emit("login", user=user, email=email, ok=False, detail={"reason": reason})
        return _err(401, "invalid email or password")
    mfa = store.get_totp(user["id"]) if hasattr(store, "get_totp") else None
    if mfa and mfa.get("enabled"):
        import account_security

        if not account_security.check_totp(user["id"], str(body.get("code") or "")):
            if body.get("code"):
                _note_failure(email)  # wrong codes count towards the lockout
            _emit("login", user=user, ok=False, detail={"reason": "mfa_required" if not body.get("code") else "bad_code"})
            return 401, {"ok": False, "error": "second factor required", "mfaRequired": True}
    clear_failed_logins(email)
    orgs = store.list_user_orgs(user["id"])
    if not orgs:
        return _err(403, "account has no workspace")
    _emit("login", user=user, detail={"mfa": bool(mfa and mfa.get("enabled"))})
    for hook in LOGIN_HOOKS:  # e.g. cancel a pending soft deletion (app.py registers it)
        try:
            hook(user["id"])
        except Exception:
            pass
    return 200, {"ok": True, "data": _session(store, user, orgs[0]["id"]), "msg": "ok"}


def resolve_token(token: str) -> dict[str, Any] | None:
    """Return the request user dict (same shape app.py expects) or None."""
    payload = parse_token(token)
    if not payload:
        return None
    store = get_store()
    user = store.get_user(str(payload.get("uid")))
    if not user or user.get("disabled") or user["token_version"] != payload.get("ver"):
        return None
    member = store.get_member(str(payload.get("tid")), user["id"])
    if not member:
        return None
    return {
        "id": user["id"], "userId": user["id"], "username": user["name"] or user["email"],
        "email": user["email"], "avatar": "", "tenantId": member["org_id"], "role": member["role"], "saas": True,
        **({"impersonatedBy": str(payload["imp"])} if payload.get("imp") else {}),
    }


def me(token: str) -> tuple[int, dict[str, Any]]:
    user = resolve_token(token)
    if not user:
        return _err(401, "invalid or expired token")
    return 200, {"ok": True, "data": {**user, "orgs": get_store().list_user_orgs(user["id"])}, "msg": "ok"}


def logout(token: str) -> tuple[int, dict[str, Any]]:
    payload = parse_token(token)
    if payload and payload.get("imp"):  # impersonation ends without touching the real user's sessions
        return 200, {"ok": True, "data": None}
    if payload and resolve_token(token):
        _emit("logout", user=get_store().get_user(str(payload["uid"])))
        get_store().bump_token_version(str(payload["uid"]))  # revokes ALL sessions of this user
    return 200, {"ok": True, "data": None}


def change_password(token: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    user = resolve_token(token)
    if not user:
        return _err(401, "invalid or expired token")
    store = get_store()
    row = store.get_user(user["id"])
    if _locked(user["email"]):
        return _err(429, "too many failed attempts; try again later")
    if not verify_password(str(body.get("currentPassword") or ""), row["password_hash"]):
        _note_failure(user["email"])  # a stolen session must not be able to brute-force the password
        return _err(403, "current password is incorrect")
    new = str(body.get("newPassword") or "")
    problem = password_problem(new, user["email"])
    if problem:
        return _err(400, problem)
    store.set_password(user["id"], hash_password(new))
    _emit("password_change", user=row)
    fresh = store.get_user(user["id"])
    return 200, {"ok": True, "data": _session(store, fresh, user["tenantId"])}


# --------------------------------------------------------------------------- org API


def list_orgs(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return 200, {"ok": True, "data": get_store().list_user_orgs(user["id"])}


def create_org(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    name = str(body.get("name") or "").strip()[:80]
    if not name:
        return _err(400, "name required")
    store = get_store()
    org = store.create_org(name)
    store.add_member(org["id"], user["id"], "owner")
    return 201, {"ok": True, "data": {**org, "role": "owner"}}


def switch_org(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    store = get_store()
    target = str(body.get("tenantId") or "")
    if not store.get_member(target, user["id"]):
        return _err(404, "workspace not found")  # same answer for "doesn't exist" and "not yours"
    return 200, {"ok": True, "data": _session(store, store.get_user(user["id"]), target)}


def list_members(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    return 200, {"ok": True, "data": get_store().list_members(user["tenantId"])}


def invite(user: dict[str, Any], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if user["role"] not in MANAGE_ROLES:
        return _err(403, "insufficient role")
    email = _norm_email(body.get("email"))
    role = str(body.get("role") or "member")
    if not _EMAIL_RE.match(email):
        return _err(400, "invalid email")
    if role not in ROLES or role == "owner":
        return _err(400, "role must be admin, member or viewer")
    if role == "admin" and user["role"] != "owner":
        return _err(403, "only an owner can invite admins")
    token = secrets.token_urlsafe(32)
    get_store().create_invite(user["tenantId"], email, role, _hash_invite(token),
                              int(time.time()) + INVITE_TTL_SECONDS, user["id"])
    # The raw token is returned once so the caller can email it; only its hash is stored.
    return 201, {"ok": True, "data": {"inviteToken": token, "email": email, "role": role}}


def accept_invite(token: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Accept an invite as the logged-in user whose email matches the invitation."""
    user = resolve_token(token)
    if not user:
        return _err(401, "login required")
    store = get_store()
    # Bound to the caller's email: a different logged-in user cannot burn the invite.
    inv = store.consume_invite(_hash_invite(str(body.get("inviteToken") or "")), user["email"])
    if not inv:
        return _err(400, "invalid or expired invitation")
    if not store.get_member(inv["org_id"], user["id"]):
        store.add_member(inv["org_id"], user["id"], inv["role"])
    return 200, {"ok": True, "data": _session(store, store.get_user(user["id"]), inv["org_id"])}


def set_role(user: dict[str, Any], target_uid: str, role: str) -> tuple[int, dict[str, Any]]:
    store = get_store()
    if user["role"] not in MANAGE_ROLES:
        return _err(403, "insufficient role")
    if role not in ROLES:
        return _err(400, "invalid role")
    cur = store.get_member(user["tenantId"], target_uid)
    if not cur:
        return _err(404, "member not found")
    if "owner" in (role, cur["role"]) and user["role"] != "owner":
        return _err(403, "only an owner can change owner roles")
    if "admin" in (role, cur["role"]) and user["role"] != "owner":
        return _err(403, "only an owner can grant, revoke or change admin roles")  # same rule as invite()
    if cur["role"] == "owner" and role != "owner" and store.count_role(user["tenantId"], "owner") <= 1:
        return _err(409, "workspace must keep at least one owner")
    store.set_member_role(user["tenantId"], target_uid, role)
    return 200, {"ok": True, "data": {"userId": target_uid, "role": role}}


def remove_member(user: dict[str, Any], target_uid: str) -> tuple[int, dict[str, Any]]:
    store = get_store()
    cur = store.get_member(user["tenantId"], target_uid)
    if not cur:
        return _err(404, "member not found")
    leaving = target_uid == user["id"]
    if not leaving and user["role"] not in MANAGE_ROLES:
        return _err(403, "insufficient role")
    if cur["role"] == "owner":
        if not leaving and user["role"] != "owner":
            return _err(403, "only an owner can remove an owner")
        if store.count_role(user["tenantId"], "owner") <= 1:
            return _err(409, "workspace must keep at least one owner")
    if cur["role"] == "admin" and not leaving and user["role"] != "owner":
        return _err(403, "only an owner can remove an admin")
    store.remove_member(user["tenantId"], target_uid)
    return 200, {"ok": True, "data": None}


# --------------------------------------------------------------------------- media access
# <img>/<video> cannot send a Bearer header, so /api/media/ stays reachable without one.
# For tenant-owned projects access is instead proven with a short-lived HMAC capability
# bound to one project id (``?mt=<exp>.<sig>``), minted by an authenticated, tenant-checked call.

MEDIA_TOKEN_TTL_SECONDS = 3600


def legacy_auth_allowed() -> bool:
    """Demo tokens in SaaS mode: off unless explicitly re-enabled (dev only)."""
    return os.environ.get("STUDIO_SAAS_ALLOW_LEGACY_AUTH", "").strip().lower() in ("1", "true", "yes", "on")


def _media_sig(project_id: str, exp: int) -> str:
    return hmac.new(_secret(), f"media|{project_id}|{exp}".encode("utf-8"), hashlib.sha256).hexdigest()


def sign_media(project_id: str, ttl: int = MEDIA_TOKEN_TTL_SECONDS) -> str:
    exp = int(time.time()) + int(ttl)
    return f"{exp}.{_media_sig(project_id, exp)}"


def verify_media(project_id: str, token: str | None) -> bool:
    try:
        exp_s, sig = str(token or "").split(".", 1)
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    return hmac.compare_digest(_media_sig(project_id, exp), sig)


def media_access(user: dict[str, Any] | None, project: dict[str, Any], project_id: str, media_token: str | None) -> bool:
    """May this request read media of ``project``? (SaaS mode only; caller checks ``enabled()``.)"""
    if not project_tenant(project):
        return True  # legacy / seed / shared-library content keeps the old public behaviour
    if project.get("public"):
        return True
    if verify_media(project_id, media_token):
        return True
    return bool(user and user.get("saas") and check_project_access(user, project, write=False, is_public=False) is None)


# --------------------------------------------------------------------------- project scoping


def project_tenant(project: dict[str, Any]) -> str:
    return str(project.get("tenantId") or "").strip()


def check_project_access(user: dict[str, Any] | None, project: dict[str, Any], *, write: bool, is_public: bool) -> tuple[int, str] | None:
    """Tenant rule for SaaS users. Returns ``(status, message)`` to deny, ``None`` to allow.

    Non-SaaS users (demo) are not handled here and always return ``None``.
    """
    if not user or not user.get("saas"):
        return None
    tid = project_tenant(project)
    if tid:
        if tid != user["tenantId"]:
            return 404, "project not found"  # don't reveal other tenants' project ids
        if write and user["role"] not in WRITE_ROLES:
            return 403, "your role is read-only in this workspace"
        return None
    # Legacy project without a tenant: only its original owner, or public read-only content.
    if str(project.get("ownerId") or "") == user["id"]:
        return None
    if is_public and not write:
        return None
    return 404, "project not found"


def can_see_project(user: dict[str, Any], project: dict[str, Any], *, is_seed: bool) -> bool:
    """Listing filter for SaaS users."""
    tid = project_tenant(project)
    if tid:
        return tid == user["tenantId"]
    return is_seed or str(project.get("ownerId") or "") == user["id"]
