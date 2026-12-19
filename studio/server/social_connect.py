"""Social account connections (TikTok / YouTube) via OAuth 2.0 + PKCE — workstream 9.

* Connections are per tenant (organization) + provider; only owner/admin may connect or
  disconnect, every member may see the (token-free) status.
* ``state`` is a random single-use value kept server-side with the PKCE verifier, the
  tenant and the user; the callback trusts nothing but that record.
* Access/refresh tokens are encrypted at rest (``token_vault``, bound to
  tenant+provider+kind). Tokens are NEVER returned by any public function: the only
  way out is ``get_access_token`` for server-side publishers. Errors/logs carry codes,
  never provider response bodies.
* Provider endpoints/scopes live in ``platform.yaml`` (``socialConnect``); client
  id/secret/redirect URI come from env ``SOCIAL_<PROVIDER>_CLIENT_ID|CLIENT_SECRET|REDIRECT_URI``.

DEPENDENCY (workstream 6): ``token_vault`` is a thin stand-in for ws6's secret encryption.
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
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from typing import Any

import token_vault

log = logging.getLogger("studio.social")

STATE_TTL_SECONDS = 600
REFRESH_SKEW_SECONDS = 60
MANAGE_ROLES = {"owner", "admin"}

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


class Transport(ABC):
    @abstractmethod
    def post_form(self, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
        """POST application/x-www-form-urlencoded; return (http_status, parsed_json_or_{})."""


class UrllibTransport(Transport):
    def post_form(self, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            url,
            data=urllib.parse.urlencode(data).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except Exception:
            return 0, {}
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}
        return status, body if isinstance(body, dict) else {}


_transport: Transport = UrllibTransport()


def set_transport(t: Transport | None) -> None:
    global _transport
    _transport = t or UrllibTransport()


# --------------------------------------------------------------------------- stores


class MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.conns: dict[tuple[str, str], dict[str, Any]] = {}
        self.states: dict[str, dict[str, Any]] = {}

    def put_conn(self, rec: dict[str, Any]) -> None:
        with self._lock:
            self.conns[(rec["tenant_id"], rec["provider"])] = dict(rec)

    def get_conn(self, tenant_id: str, provider: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conns.get((tenant_id, provider))
            return dict(r) if r else None

    def del_conn(self, tenant_id: str, provider: str) -> None:
        with self._lock:
            self.conns.pop((tenant_id, provider), None)

    def list_conns(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for (t, _), r in self.conns.items() if t == tenant_id]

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
CREATE TABLE IF NOT EXISTS social_connections (
    tenant_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    connected_by TEXT NOT NULL,
    account_id TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT '',
    access_enc TEXT NOT NULL,
    refresh_enc TEXT NOT NULL DEFAULT '',
    expires_at BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'connected',
    connected_at BIGINT NOT NULL,
    PRIMARY KEY (tenant_id, provider)
);
CREATE TABLE IF NOT EXISTS social_oauth_states (
    state_hash TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    expires BIGINT NOT NULL
);
"""
_CONN_COLS = ["tenant_id", "provider", "connected_by", "account_id", "scope", "access_enc",
              "refresh_enc", "expires_at", "status", "connected_at"]


class PgStore:
    """PostgreSQL store (via pg_backend). Not exercised by unit tests (no psycopg2 in CI image)."""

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

    def put_conn(self, rec: dict[str, Any]) -> None:
        cols = ",".join(_CONN_COLS)
        marks = ",".join(["%s"] * len(_CONN_COLS))
        upd = ",".join(f"{c}=EXCLUDED.{c}" for c in _CONN_COLS[2:])
        self._q(
            f"INSERT INTO social_connections ({cols}) VALUES ({marks}) "
            f"ON CONFLICT (tenant_id,provider) DO UPDATE SET {upd}",
            tuple(rec[c] for c in _CONN_COLS),
        )

    def get_conn(self, tenant_id: str, provider: str) -> dict[str, Any] | None:
        row = self._q(f"SELECT {','.join(_CONN_COLS)} FROM social_connections WHERE tenant_id=%s AND provider=%s",
                      (tenant_id, provider), "one")
        return dict(zip(_CONN_COLS, row)) if row else None

    def del_conn(self, tenant_id: str, provider: str) -> None:
        self._q("DELETE FROM social_connections WHERE tenant_id=%s AND provider=%s", (tenant_id, provider))

    def list_conns(self, tenant_id: str) -> list[dict[str, Any]]:
        rows = self._q(f"SELECT {','.join(_CONN_COLS)} FROM social_connections WHERE tenant_id=%s", (tenant_id,), "all")
        return [dict(zip(_CONN_COLS, r)) for r in rows]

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
_refresh_locks: dict[tuple[str, str], threading.Lock] = {}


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


def _aad(tenant_id: str, provider: str, kind: str) -> str:
    return f"{tenant_id}|{provider}|{kind}"


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _pkce_challenge(verifier: str, encoding: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    if encoding == "hex":  # TikTok documents a hex-encoded S256 challenge
        return digest.hex()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _can_manage(user: dict[str, Any]) -> bool:
    return bool(user.get("saas") and user.get("tenantId") and user.get("role") in MANAGE_ROLES)


def public_view(provider: str, conn: dict[str, Any] | None) -> dict[str, Any]:
    """Whitelist of fields safe for the API. Never add token fields here."""
    cfg = _providers().get(provider, {})
    out = {
        "provider": provider,
        "label": cfg.get("label", provider),
        "configured": is_configured(provider),
        "connected": bool(conn),
        "status": conn["status"] if conn else "disconnected",
        "scope": conn["scope"] if conn else "",
        "accountId": conn["account_id"] if conn else "",
        "connectedAt": conn["connected_at"] if conn else 0,
        "expiresAt": conn["expires_at"] if conn else 0,
    }
    return out


def _tenant_of(user: dict[str, Any]) -> str:
    return str(user.get("tenantId") or "")


# --------------------------------------------------------------------------- public API


def list_status(user: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    tenant = _tenant_of(user)
    if not user.get("saas") or not tenant:
        return _err(401, "login required")
    have = {c["provider"]: c for c in get_store().list_conns(tenant)}
    data = [public_view(p, have.get(p)) for p in _providers()]
    return 200, {"ok": True, "data": {"providers": data, "canManage": _can_manage(user)}}


def start_authorize(user: dict[str, Any], provider: str) -> tuple[int, dict[str, Any]]:
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    cfg = _providers().get(provider)
    if not cfg:
        return _err(404, "unknown_provider")
    if not _can_manage(user):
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


def _store_tokens(tenant: str, provider: str, user_id: str, body: dict[str, Any],
                  previous: dict[str, Any] | None) -> None:
    refresh = str(body.get("refresh_token") or "")
    if refresh:
        refresh_enc = token_vault.encrypt(refresh, _aad(tenant, provider, "refresh"))
    else:  # providers like Google omit it on refresh: keep the old one
        refresh_enc = previous["refresh_enc"] if previous else ""
    expires_in = int(body.get("expires_in") or 3600)
    get_store().put_conn({
        "tenant_id": tenant, "provider": provider, "connected_by": user_id,
        "account_id": str(body.get("open_id") or (previous or {}).get("account_id") or ""),
        "scope": str(body.get("scope") or (previous or {}).get("scope") or ""),
        "access_enc": token_vault.encrypt(str(body["access_token"]), _aad(tenant, provider, "access")),
        "refresh_enc": refresh_enc,
        "expires_at": int(time.time()) + expires_in,
        "status": "connected",
        "connected_at": (previous or {}).get("connected_at") or int(time.time()),
    })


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
    # The initiator must still be an owner/admin of that tenant.
    import tenancy

    member = tenancy.get_store().get_member(rec["tenant_id"], rec["user_id"])
    if not member or member.get("role") not in MANAGE_ROLES:
        return "forbidden"
    _, _, redirect = _creds(provider)
    body = _token_request(provider, {
        "grant_type": "authorization_code", "code": params["code"],
        "redirect_uri": redirect, "code_verifier": rec["verifier"],
    })
    if not body:
        return "token_exchange_failed"
    _store_tokens(rec["tenant_id"], provider, rec["user_id"], body, get_store().get_conn(rec["tenant_id"], provider))
    return "connected"


def _refresh(tenant: str, provider: str, conn: dict[str, Any]) -> dict[str, Any] | None:
    if not conn["refresh_enc"]:
        return None
    refresh = token_vault.decrypt(conn["refresh_enc"], _aad(tenant, provider, "refresh"))
    body = _token_request(provider, {"grant_type": "refresh_token", "refresh_token": refresh})
    if not body:
        conn = dict(conn, status="needs_reauth")  # refresh token rejected/revoked: ask the user to reconnect
        get_store().put_conn(conn)
        return None
    _store_tokens(tenant, provider, conn["connected_by"], body, conn)
    return get_store().get_conn(tenant, provider)


def get_access_token(tenant_id: str, provider: str) -> str | None:
    """SERVER-SIDE ONLY (publishers). Returns a valid access token, refreshing if needed."""
    lock = _refresh_locks.setdefault((tenant_id, provider), threading.Lock())
    with lock:
        conn = get_store().get_conn(tenant_id, provider)
        if not conn or conn["status"] != "connected":
            return None
        if conn["expires_at"] - REFRESH_SKEW_SECONDS <= time.time():
            conn = _refresh(tenant_id, provider, conn)
            if not conn:
                return None
        return token_vault.decrypt(conn["access_enc"], _aad(tenant_id, provider, "access"))


def disconnect(user: dict[str, Any], provider: str) -> tuple[int, dict[str, Any]]:
    if not user.get("saas") or not user.get("tenantId"):
        return _err(401, "login required")
    cfg = _providers().get(provider)
    if not cfg:
        return _err(404, "unknown_provider")
    if not _can_manage(user):
        return _err(403, "forbidden")
    tenant = _tenant_of(user)
    conn = get_store().get_conn(tenant, provider)
    if not conn:
        return _err(404, "not_connected")
    revoked = False
    if cfg.get("revokeUrl") and is_configured(provider):
        try:
            token = token_vault.decrypt(conn["access_enc"], _aad(tenant, provider, "access"))
            client_id, secret, _ = _creds(provider)
            status, _body = _transport.post_form(cfg["revokeUrl"], {
                cfg.get("clientIdParam", "client_id"): client_id, "client_secret": secret, "token": token,
            })
            revoked = 200 <= status < 300
            if conn["refresh_enc"]:  # revoke the refresh token too (Google revokes both with either; TikTok does not)
                rtoken = token_vault.decrypt(conn["refresh_enc"], _aad(tenant, provider, "refresh"))
                status, _body = _transport.post_form(cfg["revokeUrl"], {
                    cfg.get("clientIdParam", "client_id"): client_id, "client_secret": secret, "token": rtoken,
                })
                revoked = revoked and (200 <= status < 300 or status == 400)  # 400: already revoked via access token
        except Exception:
            log.warning("social revoke failed provider=%s", provider)
    get_store().del_conn(tenant, provider)  # always forget locally, even if revoke failed
    return 200, {"ok": True, "data": {"provider": provider, "revoked": revoked}}


# --------------------------------------------------------------------------- publisher interface


class SocialPublisher(ABC):
    """Future auto-posting hook. Implementations obtain tokens via ``get_access_token``."""

    provider: str = ""

    @abstractmethod
    def publish(self, video: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
        """Publish ``video`` (e.g. ``{"path"|"url": ...}``) with ``meta`` (title, description, tags, privacy)."""


class StubPublisher(SocialPublisher):
    """Placeholder until the owner implements real TikTok/YouTube posting."""

    def __init__(self, provider: str) -> None:
        self.provider = provider

    def publish(self, video: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "provider": self.provider, "error": "not_implemented"}


def get_publisher(provider: str) -> SocialPublisher:
    return StubPublisher(provider)
