"""Social account connections (TikTok / YouTube) via OAuth 2.0 + PKCE — workstream 9.

* Every user links THEIR OWN accounts (any number per provider, e.g. several TikTok channels);
  an account belongs to one user inside one workspace and is invisible to everyone else,
  workspace owners included. Videos are published only to accounts of the user who asks (or owns
  the project), and every failure is reported back to that same user (see ``social_publish``).
* ``state`` is a random single-use value kept server-side with the PKCE verifier, the
  tenant and the user; the callback trusts nothing but that record.
* Access/refresh tokens are encrypted at rest (``token_vault``, bound to
  tenant+provider+kind). Tokens are NEVER returned by any public function: the only
  way out is ``get_access_token`` for server-side publishers. Errors/logs carry codes,
  never provider response bodies.
* Provider endpoints/scopes live in ``platform.yaml`` (``socialConnect``); client
  id/secret/redirect URI come from env ``SOCIAL_<PROVIDER>_CLIENT_ID|CLIENT_SECRET|REDIRECT_URI``.

``token_vault`` is a thin adapter over ``secret_crypto`` (key: ``STUDIO_SECRETS_KEY``).
Real OAuth is never used in tests; a mock ``Transport`` is injected.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.parse
import uuid
from typing import Any

import social_providers
import token_vault
from social_providers import PublishError, Transport, UrllibTransport  # noqa: F401  (re-exported)

log = logging.getLogger("studio.social")

STATE_TTL_SECONDS = 600
REFRESH_SKEW_SECONDS = 60
CONNECT_ROLES = {"owner", "admin", "member"}  # viewers are read-only

# --------------------------------------------------------------------------- providers


def _providers() -> dict[str, dict[str, Any]]:
    if _providers_override is not None:
        return _providers_override
    from platform_config import load_platform_config

    items = (load_platform_config().get("socialConnect") or {}).get("providers") or []
    return {str(p["id"]): p for p in items if isinstance(p, dict) and p.get("id")}


_providers_override: dict[str, dict[str, Any]] | None = None


def set_providers(providers: dict[str, dict[str, Any]] | None) -> None:
    """Tests: replace the provider table."""
    global _providers_override
    _providers_override = providers


def _env(provider: str, name: str) -> str:
    return (os.environ.get(f"SOCIAL_{provider.upper()}_{name}") or "").strip()


def _creds(provider: str) -> tuple[str, str, str]:
    return _env(provider, "CLIENT_ID"), _env(provider, "CLIENT_SECRET"), _env(provider, "REDIRECT_URI")


def is_configured(provider: str) -> bool:
    cid, secret, redirect = _creds(provider)
    return bool(cid and secret and redirect) and token_vault.configured()


# --------------------------------------------------------------------------- transport

_transport: Transport = UrllibTransport()


def set_transport(t: Transport | None) -> None:
    global _transport
    _transport = t or UrllibTransport()


def get_transport() -> Transport:
    return _transport


# --------------------------------------------------------------------------- stores

_COLS = ["id", "tenant_id", "user_id", "provider", "account_id", "account_name", "avatar_url", "scope",
         "access_enc", "refresh_enc", "expires_at", "status", "connected_at", "auto_publish", "defaults"]


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.conns: dict[str, dict[str, Any]] = {}
        self.states: dict[str, dict[str, Any]] = {}

    def put_conn(self, rec: dict[str, Any]) -> None:
        with self._lock:
            self.conns[rec["id"]] = dict(rec)

    def get_conn(self, conn_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conns.get(conn_id)
            return dict(r) if r else None

    def find_conn(self, tenant_id: str, user_id: str, provider: str, account_id: str) -> dict[str, Any] | None:
        with self._lock:
            for r in self.conns.values():
                if (r["tenant_id"], r["user_id"], r["provider"], r["account_id"]) == (tenant_id, user_id, provider, account_id):
                    return dict(r)
        return None

    def del_conn(self, conn_id: str) -> None:
        with self._lock:
            self.conns.pop(conn_id, None)

    def list_conns(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self.conns.values() if r["tenant_id"] == tenant_id and r["user_id"] == user_id]
        return sorted(rows, key=lambda r: r["connected_at"])

    def put_state(self, state_hash: str, rec: dict[str, Any]) -> None:
        with self._lock:
            now = time.time()
            self.states = {k: v for k, v in self.states.items() if v["expires"] > now}
            self.states[state_hash] = dict(rec)

    def pop_state(self, state_hash: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self.states.pop(state_hash, None)
        return rec if rec and rec["expires"] > time.time() else None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS social_accounts (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account_name TEXT NOT NULL DEFAULT '',
    avatar_url TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT '',
    access_enc TEXT NOT NULL,
    refresh_enc TEXT NOT NULL DEFAULT '',
    expires_at BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'connected',
    connected_at BIGINT NOT NULL,
    auto_publish BOOLEAN NOT NULL DEFAULT FALSE,
    defaults TEXT NOT NULL DEFAULT '{}',
    UNIQUE (tenant_id, user_id, provider, account_id)
);
CREATE INDEX IF NOT EXISTS social_accounts_user ON social_accounts (tenant_id, user_id);
CREATE TABLE IF NOT EXISTS social_oauth_states (
    state_hash TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    expires BIGINT NOT NULL
);
"""


class PgStore:
    """PostgreSQL store (via pg_backend)."""

    def __init__(self) -> None:
        import pg_backend

        self._pg = pg_backend
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA_SQL)

    def _q(self, sql: str, args: tuple, fetch: str = "") -> Any:
        with self._pg.connection() as conn, conn.cursor() as cur:
            cur.execute(sql, args)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            return cur.rowcount

    @staticmethod
    def _row(row: Any) -> dict[str, Any] | None:
        return dict(zip(_COLS, row)) if row else None

    def put_conn(self, rec: dict[str, Any]) -> None:
        cols = ",".join(_COLS)
        marks = ",".join(["%s"] * len(_COLS))
        upd = ",".join(f"{c}=EXCLUDED.{c}" for c in _COLS[1:])
        self._q(f"INSERT INTO social_accounts ({cols}) VALUES ({marks}) ON CONFLICT (id) DO UPDATE SET {upd}",
                tuple(rec[c] for c in _COLS))

    def get_conn(self, conn_id: str) -> dict[str, Any] | None:
        return self._row(self._q(f"SELECT {','.join(_COLS)} FROM social_accounts WHERE id=%s", (conn_id,), "one"))

    def find_conn(self, tenant_id: str, user_id: str, provider: str, account_id: str) -> dict[str, Any] | None:
        return self._row(self._q(
            f"SELECT {','.join(_COLS)} FROM social_accounts WHERE tenant_id=%s AND user_id=%s AND provider=%s AND account_id=%s",
            (tenant_id, user_id, provider, account_id), "one"))

    def del_conn(self, conn_id: str) -> None:
        self._q("DELETE FROM social_accounts WHERE id=%s", (conn_id,))

    def list_conns(self, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        rows = self._q(f"SELECT {','.join(_COLS)} FROM social_accounts WHERE tenant_id=%s AND user_id=%s ORDER BY connected_at",
                       (tenant_id, user_id), "all")
        return [self._row(r) for r in rows]

    def put_state(self, state_hash: str, rec: dict[str, Any]) -> None:
        self._q("DELETE FROM social_oauth_states WHERE expires<%s", (int(time.time()),))
        self._q("INSERT INTO social_oauth_states (state_hash,data,expires) VALUES (%s,%s,%s)",
                (state_hash, json.dumps(rec), int(rec["expires"])))

    def pop_state(self, state_hash: str) -> dict[str, Any] | None:
        row = self._q("DELETE FROM social_oauth_states WHERE state_hash=%s RETURNING data", (state_hash,), "one")
        rec = json.loads(row[0]) if row else None
        return rec if rec and rec["expires"] > time.time() else None


_store: Any = None
_store_lock = threading.Lock()
_refresh_locks: dict[str, threading.Lock] = {}


def get_store() -> Any:
    global _store
    with _store_lock:
        if _store is None:
            try:
                import pg_backend

                _store = PgStore() if pg_backend.enabled() else MemoryStore()
            except ImportError:
                _store = MemoryStore()
        return _store


def set_store(store: Any) -> None:
    global _store
    with _store_lock:
        _store = store


# --------------------------------------------------------------------------- helpers


def _err(status: int, code: str) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": code}


def _aad(conn: dict[str, Any], kind: str) -> str:
    return f"{conn['tenant_id']}|{conn['provider']}|{conn['id']}|{kind}"


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _pkce_challenge(verifier: str, encoding: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    if encoding == "hex":  # TikTok documents a hex-encoded S256 challenge
        return digest.hex()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _can_connect(user: dict[str, Any]) -> bool:
    return bool(user.get("saas") and user.get("tenantId") and user.get("role") in CONNECT_ROLES)


def _tenant_of(user: dict[str, Any]) -> str:
    return str(user.get("tenantId") or "")


def public_view(conn: dict[str, Any]) -> dict[str, Any]:
    """Whitelist of fields safe for the API. Never add token fields here."""
    cfg = _providers().get(conn["provider"], {})
    try:
        defaults = json.loads(conn.get("defaults") or "{}")
    except Exception:
        defaults = {}
    return {
        "id": conn["id"], "provider": conn["provider"], "label": cfg.get("label", conn["provider"]),
        "accountId": conn["account_id"], "accountName": conn["account_name"], "avatarUrl": conn["avatar_url"],
        "status": conn["status"], "scope": conn["scope"], "connectedAt": conn["connected_at"],
        "autoPublish": bool(conn["auto_publish"]), "defaults": defaults,
    }


def own_conn(user: dict[str, Any], conn_id: str) -> dict[str, Any] | None:
    """The connection only if it belongs to this user in this workspace (else None: same answer as 'missing')."""
    conn = get_store().get_conn(conn_id)
    if conn and conn["tenant_id"] == _tenant_of(user) and conn["user_id"] == str(user.get("id")):
        return conn
    return None


# --------------------------------------------------------------------------- public API


def list_status(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    tenant = _tenant_of(user)
    if not user.get("saas") or not tenant:
        return _err(401, "login required")
    accounts = [public_view(c) for c in get_store().list_conns(tenant, str(user["id"]))]
    providers = [{"provider": p, "label": cfg.get("label", p), "configured": is_configured(p)}
                 for p, cfg in _providers().items()]
    return 200, {"ok": True, "data": {"providers": providers, "accounts": accounts, "canConnect": _can_connect(user)}}


def start_authorize(user: dict[str, Any], provider: str) -> tuple[int, dict[str, Any]]:
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    cfg = _providers().get(provider)
    if not cfg:
        return _err(404, "unknown_provider")
    if not _can_connect(user):
        return _err(403, "forbidden")
    if not is_configured(provider):
        return _err(503, "provider_not_configured")
    client_id, _secret, redirect = _creds(provider)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    get_store().put_state(_hash_state(state), {
        "tenant_id": _tenant_of(user), "user_id": str(user["id"]), "provider": provider,
        "verifier": verifier, "expires": time.time() + STATE_TTL_SECONDS,
    })
    params = {
        cfg.get("clientIdParam", "client_id"): client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": str(cfg.get("scopeSeparator", " ")).join(cfg.get("scopes") or []),
        "state": state,
        "code_challenge": _pkce_challenge(verifier, cfg.get("challengeEncoding", "base64url")),
        "code_challenge_method": "S256",
        **{str(k): str(v) for k, v in (cfg.get("extraAuthParams") or {}).items()},
    }
    return 200, {"ok": True, "data": {"url": cfg["authorizeUrl"] + "?" + urllib.parse.urlencode(params)}}


def _token_request(provider: str, extra: dict[str, str]) -> dict[str, Any] | None:
    cfg = _providers()[provider]
    client_id, secret, _ = _creds(provider)
    data = {cfg.get("clientIdParam", "client_id"): client_id, "client_secret": secret, **extra}
    status, body = _transport.post_form(cfg["tokenUrl"], data)
    if status != 200 or not body.get("access_token"):
        log.warning("social token request failed provider=%s http=%s", provider, status)  # no body: may echo secrets
        return None
    return body


def _save_tokens(conn: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    """Encrypt + persist fresh tokens onto ``conn`` (keeps the old refresh token when none is returned)."""
    refresh = str(body.get("refresh_token") or "")
    if refresh:
        conn["refresh_enc"] = token_vault.encrypt(refresh, _aad(conn, "refresh"))
    conn["access_enc"] = token_vault.encrypt(str(body["access_token"]), _aad(conn, "access"))
    conn["expires_at"] = int(time.time()) + int(body.get("expires_in") or 3600)
    conn["scope"] = str(body.get("scope") or conn.get("scope") or "")
    conn["status"] = "connected"
    get_store().put_conn(conn)
    return conn


def handle_callback(provider: str, params: dict[str, str]) -> str:
    """Complete the flow. Returns an outcome code: ``connected`` or an error code (never raises)."""
    state = params.get("state") or ""
    rec = get_store().pop_state(_hash_state(state)) if state else None  # single use
    if not rec or rec["provider"] != provider or provider not in _providers():
        return "invalid_state"
    if params.get("error") or not params.get("code"):
        return "denied"
    if not is_configured(provider):
        return "provider_not_configured"
    # The initiator must still be a (non read-only) member of that workspace.
    import tenancy

    member = tenancy.get_store().get_member(rec["tenant_id"], rec["user_id"])
    if not member or member.get("role") not in CONNECT_ROLES:
        return "forbidden"
    _, _, redirect = _creds(provider)
    body = _token_request(provider, {
        "grant_type": "authorization_code", "code": params["code"],
        "redirect_uri": redirect, "code_verifier": rec["verifier"],
    })
    if not body:
        return "token_exchange_failed"
    # Who did the user just link? (stable account id + display name)
    client = social_providers.get_client(provider)
    prof = {"account_id": str(body.get("open_id") or ""), "name": "", "avatar": ""}
    if client:
        try:
            prof = client.profile(str(body["access_token"]), _transport)
        except PublishError as exc:
            return exc.code if exc.code == "no_youtube_channel" else "profile_failed"
    if not prof.get("account_id"):
        return "profile_failed"
    store = get_store()
    existing = store.find_conn(rec["tenant_id"], rec["user_id"], provider, prof["account_id"])  # re-linking updates, never duplicates
    conn = existing or {
        "id": uuid.uuid4().hex, "tenant_id": rec["tenant_id"], "user_id": rec["user_id"], "provider": provider,
        "account_id": prof["account_id"], "connected_at": int(time.time()), "refresh_enc": "", "auto_publish": False,
        "defaults": "{}",
    }
    conn["account_name"], conn["avatar_url"] = prof.get("name", ""), prof.get("avatar", "")
    _save_tokens(conn, body)
    return "connected"


def _refresh(conn: dict[str, Any]) -> dict[str, Any] | None:
    if not conn["refresh_enc"]:
        conn["status"] = "needs_reauth"
        get_store().put_conn(conn)
        return None
    refresh = token_vault.decrypt(conn["refresh_enc"], _aad(conn, "refresh"))
    body = _token_request(conn["provider"], {"grant_type": "refresh_token", "refresh_token": refresh})
    if not body:
        conn["status"] = "needs_reauth"  # refresh token rejected/revoked: ask the user to reconnect
        get_store().put_conn(conn)
        return None
    return _save_tokens(conn, body)


def get_access_token(conn_id: str) -> str | None:
    """SERVER-SIDE ONLY (publishers). Returns a valid access token, refreshing if needed."""
    lock = _refresh_locks.setdefault(conn_id, threading.Lock())
    with lock:
        conn = get_store().get_conn(conn_id)
        if not conn or conn["status"] != "connected":
            return None
        if conn["expires_at"] - REFRESH_SKEW_SECONDS <= time.time():
            conn = _refresh(conn)
            if not conn:
                return None
        return token_vault.decrypt(conn["access_enc"], _aad(conn, "access"))


def mark_needs_reauth(conn_id: str) -> None:
    conn = get_store().get_conn(conn_id)
    if conn:
        conn["status"] = "needs_reauth"
        get_store().put_conn(conn)


def update_settings(user: dict[str, Any], conn_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Toggle auto-publish and set the default title/description/tags/privacy for this account."""
    conn = own_conn(user, conn_id)
    if not conn:
        return _err(404, "not_found")
    if "autoPublish" in body:
        conn["auto_publish"] = bool(body["autoPublish"])
    if isinstance(body.get("defaults"), dict):
        d = body["defaults"]
        clean = {
            "privacy": d.get("privacy") if d.get("privacy") in ("public", "friends", "private") else "private",
            "description": str(d.get("description") or "")[:5000],
            "tags": [str(t)[:60] for t in (d.get("tags") or [])][:30] if isinstance(d.get("tags"), list) else [],
        }
        conn["defaults"] = json.dumps(clean, ensure_ascii=False)
    get_store().put_conn(conn)
    return 200, {"ok": True, "data": public_view(conn)}


def disconnect(user: dict[str, Any], conn_id: str) -> tuple[int, dict[str, Any]]:
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    conn = own_conn(user, conn_id)
    if not conn:
        return _err(404, "not_connected")
    provider = conn["provider"]
    cfg = _providers().get(provider) or {}
    revoked = False
    if cfg.get("revokeUrl") and is_configured(provider):
        try:
            token = token_vault.decrypt(conn["access_enc"], _aad(conn, "access"))
            client_id, secret, _ = _creds(provider)
            status, _body = _transport.post_form(cfg["revokeUrl"], {
                cfg.get("clientIdParam", "client_id"): client_id, "client_secret": secret, "token": token,
            })
            revoked = 200 <= status < 300
            if conn["refresh_enc"]:  # revoke the refresh token too (Google revokes both with either; TikTok does not)
                rtoken = token_vault.decrypt(conn["refresh_enc"], _aad(conn, "refresh"))
                status, _body = _transport.post_form(cfg["revokeUrl"], {
                    cfg.get("clientIdParam", "client_id"): client_id, "client_secret": secret, "token": rtoken,
                })
                revoked = revoked and (200 <= status < 300 or status == 400)  # 400: already revoked via access token
        except Exception:
            log.warning("social revoke failed provider=%s", provider)
    get_store().del_conn(conn_id)  # always forget locally, even if revoke failed
    try:
        import social_publish

        social_publish.cancel_for_account(conn_id)
    except Exception:  # noqa: BLE001
        pass
    return 200, {"ok": True, "data": {"provider": provider, "revoked": revoked}}
