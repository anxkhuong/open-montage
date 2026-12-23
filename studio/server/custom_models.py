"""Per-user / per-workspace custom LLM models (bring your own endpoint).

A model is ``{id, label, kind, baseUrl, model, apiKey}`` where ``kind`` is one of
``openai`` (any OpenAI-compatible /chat/completions), ``anthropic`` or ``gemini``.
The list lives in the caller's own secrets scope (``settings_store``: encrypted at
rest, one scope per workspace in SaaS mode), so one tenant never sees another's
models or keys.  Ids are ``user:<slug>`` and plug into the normal LLM routing
(``LLM_PROVIDER=user:<slug>`` pins one; otherwise they are tried first).

Because the server will call a URL chosen by the user, ``validate_base_url``
rejects non-HTTP(S) schemes, credentials in the URL and any host that resolves to
a private / loopback / link-local address (SSRF guard).  Self-hosters that really
want a LAN endpoint can set ``STUDIO_CUSTOM_MODEL_ALLOW_PRIVATE=1``.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from typing import Any
from urllib.parse import urlsplit

SECRET_KEY = "USER_MODELS_JSON"
ID_PREFIX = "user:"
KINDS = ("openai", "anthropic", "gemini")
MAX_MODELS = 20
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class ModelError(ValueError):
    """Validation failure; ``code`` is a stable key for UI translation."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _allow_private() -> bool:
    return (os.environ.get("STUDIO_CUSTOM_MODEL_ALLOW_PRIVATE") or "").lower() in {"1", "true", "yes", "on"}


def _ip_blocked(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_base_url(url: str, *, resolve: bool = True) -> str:
    text = str(url or "").strip().rstrip("/")
    if not text:
        raise ModelError("base_required")
    parts = urlsplit(text)
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise ModelError("base_invalid")
    if parts.username or parts.password:
        raise ModelError("base_invalid")
    if parts.scheme == "http" and not _allow_private():
        raise ModelError("base_https_required")
    if _allow_private():
        return text
    host = parts.hostname
    try:
        literal = ipaddress.ip_address(host)
        addrs = [literal]
    except ValueError:
        addrs = []
        if resolve:
            try:
                infos = socket.getaddrinfo(host, parts.port or 443, proto=socket.IPPROTO_TCP)
            except OSError as exc:
                raise ModelError("base_unresolvable", str(exc)) from exc
            addrs = [ipaddress.ip_address(i[4][0]) for i in infos]
        elif host.lower() in {"localhost"} or host.lower().endswith((".local", ".internal")):
            raise ModelError("base_private")
    for ip in addrs:
        if _ip_blocked(ip):
            raise ModelError("base_private")
    return text


def _slug(text: str) -> str:
    return _SLUG_RE.sub("-", str(text or "").lower()).strip("-")[:40]


def _load_raw() -> list[dict[str, Any]]:
    from settings_store import get_secret

    raw = get_secret(SECRET_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    return [m for m in data if isinstance(m, dict) and m.get("id")] if isinstance(data, list) else []


def _save_raw(models: list[dict[str, Any]]) -> None:
    from settings_store import _projects_root, save_secrets

    if _projects_root is None:
        raise RuntimeError("secrets store not initialized")
    save_secrets(_projects_root, {SECRET_KEY: json.dumps(models, ensure_ascii=False) if models else ""})


def _mask(key: str) -> str:
    return "" if not key else (key[:3] + "…" + key[-4:] if len(key) > 10 else "…")


def public_view(m: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": m["id"],
        "label": m.get("label") or m.get("model") or m["id"],
        "kind": m.get("kind") or "openai",
        "baseUrl": m.get("baseUrl") or "",
        "model": m.get("model") or "",
        "keyMasked": _mask(str(m.get("apiKey") or "")),
    }


def list_models() -> list[dict[str, Any]]:
    """Full records (with api keys): internal use by the LLM router only."""
    return _load_raw()


def list_public() -> list[dict[str, Any]]:
    return [public_view(m) for m in _load_raw()]


def get_model(model_id: str) -> dict[str, Any] | None:
    for m in _load_raw():
        if m.get("id") == model_id:
            return m
    return None


def as_provider_meta(m: dict[str, Any]) -> dict[str, Any]:
    """Shape compatible with llm_catalog entries, with endpoint data inline."""
    return {
        "id": m["id"],
        "label": m.get("label") or m.get("model") or m["id"],
        "kind": m.get("kind") or "openai",
        "inline": {
            "key": str(m.get("apiKey") or ""),
            "base": str(m.get("baseUrl") or ""),
            "model": str(m.get("model") or ""),
        },
        "custom": True,
    }


def provider_metas() -> list[dict[str, Any]]:
    return [as_provider_meta(m) for m in _load_raw()]


def upsert(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("kind") or "openai").strip().lower()
    if kind not in KINDS:
        raise ModelError("kind_invalid")
    model = str(payload.get("model") or "").strip()
    if not model or len(model) > 200:
        raise ModelError("model_required")
    base = validate_base_url(payload.get("baseUrl") or "")
    label = str(payload.get("label") or "").strip()[:80] or model
    models = _load_raw()
    mid = str(payload.get("id") or "").strip()
    existing = next((m for m in models if m["id"] == mid), None) if mid else None
    api_key = str(payload.get("apiKey") or "").strip()
    if existing and not api_key:
        api_key = str(existing.get("apiKey") or "")
    if not api_key:
        raise ModelError("key_required")
    if not existing:
        if len(models) >= MAX_MODELS:
            raise ModelError("too_many")
        slug = _slug(label) or "model"
        taken = {m["id"] for m in models}
        mid, n = f"{ID_PREFIX}{slug}", 2
        while mid in taken:
            mid, n = f"{ID_PREFIX}{slug}-{n}", n + 1
    record = {"id": mid, "label": label, "kind": kind, "baseUrl": base, "model": model, "apiKey": api_key}
    models = [record if m["id"] == mid else m for m in models] if existing else [*models, record]
    _save_raw(models)
    return public_view(record)


def remove(model_id: str) -> bool:
    models = _load_raw()
    kept = [m for m in models if m["id"] != model_id]
    if len(kept) == len(models):
        return False
    _save_raw(kept)
    return True
