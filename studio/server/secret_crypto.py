"""Authenticated encryption for secrets at rest (BYOK keys, OAuth tokens).

Reusable by any workstream (e.g. social-connect token storage):

    from secret_crypto import encrypt_text, decrypt_text, encrypt_map, decrypt_map

Key material comes ONLY from the environment:
  STUDIO_SECRETS_KEY           master key (any high-entropy string, >= 16 chars)
  STUDIO_SECRETS_KEY_PREVIOUS  optional, comma-separated old keys (rotation: decrypt only)

Envelope: ``enc:<scheme>:<urlsafe-b64(nonce || ciphertext || tag)>``
  gcm1   AES-256-GCM (needs the ``cryptography`` package; preferred)
  hmac1  stdlib fallback: HMAC-SHA256 CTR keystream + encrypt-then-MAC
Both bind an optional ``context`` string (AAD), e.g. ``"oauth:tiktok:<tenant>"``,
so a ciphertext cannot be replayed under another context.

Behaviour without a key: ``encrypt_text`` returns plaintext (legacy/dev mode,
``is_configured()`` is False) unless ``require=True``; ``decrypt_text`` passes
non-enveloped values through so existing plaintext files keep working and are
re-encrypted on their next save.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Iterable

PREFIX = "enc:"
KEY_ENV = "STUDIO_SECRETS_KEY"
PREV_KEY_ENV = "STUDIO_SECRETS_KEY_PREVIOUS"
_MIN_KEY_LEN = 16

try:  # optional, preferred
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AESGCM
except Exception:  # pragma: no cover - exercised via fallback tests
    _AESGCM = None


class SecretCryptoError(RuntimeError):
    """Raised on missing key, tampered data or wrong key. Never contains secrets."""


def _derive(master: str, label: bytes) -> bytes:
    # HKDF-SHA256 (RFC 5869), single block (32 bytes).
    prk = hmac.new(b"openmontage-secret-crypto-v1", master.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(prk, label + b"\x01", hashlib.sha256).digest()


def _keys(env: str) -> list[str]:
    raw = os.environ.get(env) or ""
    return [k.strip() for k in raw.split(",") if len(k.strip()) >= _MIN_KEY_LEN]


def _current_key() -> str | None:
    ks = _keys(KEY_ENV)
    return ks[0] if ks else None


def is_configured() -> bool:
    return _current_key() is not None


def is_encrypted(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def _aad(context: str) -> bytes:
    return context.encode("utf-8")


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


def _enc_hmac(master: str, plain: bytes, context: str) -> bytes:
    ek, mk = _derive(master, b"hmac-enc"), _derive(master, b"hmac-mac")
    nonce = os.urandom(16)
    ct = bytes(a ^ b for a, b in zip(plain, _stream(ek, nonce, len(plain))))
    tag = hmac.new(mk, _aad(context) + b"\x00" + nonce + ct, hashlib.sha256).digest()
    return nonce + ct + tag


def _dec_hmac(master: str, blob: bytes, context: str) -> bytes:
    if len(blob) < 48:
        raise SecretCryptoError("ciphertext too short")
    ek, mk = _derive(master, b"hmac-enc"), _derive(master, b"hmac-mac")
    nonce, ct, tag = blob[:16], blob[16:-32], blob[-32:]
    want = hmac.new(mk, _aad(context) + b"\x00" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise SecretCryptoError("authentication failed")
    return bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct))))


def encrypt_text(plain: str, context: str = "", *, require: bool = False) -> str:
    """Encrypt *plain*. Empty strings and already-encrypted values pass through."""
    if not plain or is_encrypted(plain):
        return plain
    master = _current_key()
    if master is None:
        if require:
            raise SecretCryptoError(f"{KEY_ENV} is not set")
        return plain
    data = plain.encode("utf-8")
    if _AESGCM is not None:
        nonce = os.urandom(12)
        blob = nonce + _AESGCM(_derive(master, b"aes-gcm")).encrypt(nonce, data, _aad(context))
        scheme = "gcm1"
    else:
        blob = _enc_hmac(master, data, context)
        scheme = "hmac1"
    return f"{PREFIX}{scheme}:{base64.urlsafe_b64encode(blob).decode('ascii')}"


def decrypt_text(value: str, context: str = "") -> str:
    """Decrypt an envelope; plaintext (legacy) values are returned unchanged."""
    if not is_encrypted(value):
        return value
    try:
        _, scheme, body = value.split(":", 2)
        blob = base64.urlsafe_b64decode(body.encode("ascii"))
    except Exception as exc:
        raise SecretCryptoError("malformed envelope") from exc
    candidates: Iterable[str] = [*_keys(KEY_ENV), *_keys(PREV_KEY_ENV)]
    if not candidates:
        raise SecretCryptoError(f"{KEY_ENV} is not set; cannot decrypt stored secret")
    for master in candidates:
        try:
            if scheme == "gcm1":
                if _AESGCM is None:
                    raise SecretCryptoError("cryptography package required for gcm1")
                plain = _AESGCM(_derive(master, b"aes-gcm")).decrypt(blob[:12], blob[12:], _aad(context))
            elif scheme == "hmac1":
                plain = _dec_hmac(master, blob, context)
            else:
                raise SecretCryptoError("unknown scheme")
            return plain.decode("utf-8")
        except SecretCryptoError:
            raise
        except Exception:
            continue  # wrong key -> try the next (rotation)
    raise SecretCryptoError("decryption failed (wrong key or tampered data)")


def encrypt_map(data: dict, context: str = "") -> dict:
    return {k: encrypt_text(v, context) if isinstance(v, str) else v for k, v in data.items()}


def decrypt_map(data: dict, context: str = "", *, strict: bool = False) -> dict:
    """Decrypt every string value. Non-strict mode drops undecryptable values
    (e.g. key missing) instead of crashing the whole store."""
    out = {}
    for k, v in data.items():
        if isinstance(v, str):
            try:
                out[k] = decrypt_text(v, context)
            except SecretCryptoError:
                if strict:
                    raise
        else:
            out[k] = v
    return out


def reencrypt_text(value: str, context: str = "") -> str:
    """Rotation helper: decrypt with any known key, encrypt with the current one."""
    return encrypt_text(decrypt_text(value, context), context)


def redact(value: object) -> str:
    """Safe-to-log representation of a secret."""
    s = value if isinstance(value, str) else ""
    return "" if not s else ("[encrypted]" if is_encrypted(s) else "[redacted]")
