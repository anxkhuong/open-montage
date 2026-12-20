"""Thin at-rest encryption for third-party OAuth tokens.

DEPENDENCY (workstream 6 ``security-compliance``): this is a stand-in. When ws6 lands
its secret-encryption module, replace ``encrypt``/``decrypt`` here (keep the
signatures) so tokens and BYOK keys share one key-management story.

Scheme (stdlib only, no ``cryptography`` dependency): encrypt-then-MAC.
* master key: env ``SOCIAL_TOKEN_KEY`` (any long random string); subkeys for
  encryption and MAC are derived with HMAC-SHA256 and distinct labels.
* keystream: HMAC-SHA256(enc_key, nonce || counter) in counter mode, 16-byte nonce.
* tag: HMAC-SHA256(mac_key, version || aad || nonce || ciphertext), checked in
  constant time. ``aad`` binds a ciphertext to its tenant+provider+kind so a row copied
  to another tenant fails to decrypt.
Format: ``v1.<base64url(nonce|ciphertext|tag)>``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

VERSION = "v1"
_NONCE = 16
_TAG = 32


class VaultError(Exception):
    """Raised without ever including plaintext or key material in the message."""


def _master() -> bytes:
    raw = (os.environ.get("SOCIAL_TOKEN_KEY") or "").strip()
    if len(raw) < 16:
        raise VaultError("SOCIAL_TOKEN_KEY is missing or too short (min 16 chars)")
    return raw.encode("utf-8")


def configured() -> bool:
    return len((os.environ.get("SOCIAL_TOKEN_KEY") or "").strip()) >= 16


def _subkey(label: bytes) -> bytes:
    return hmac.new(_master(), b"om-social-vault|" + label, hashlib.sha256).digest()


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


def encrypt(plaintext: str, aad: str = "") -> str:
    data = plaintext.encode("utf-8")
    nonce = secrets.token_bytes(_NONCE)
    ks = _stream(_subkey(b"enc"), nonce, len(data))
    ct = bytes(a ^ b for a, b in zip(data, ks))
    tag = hmac.new(_subkey(b"mac"), f"{VERSION}|{aad}|".encode() + nonce + ct, hashlib.sha256).digest()
    return VERSION + "." + base64.urlsafe_b64encode(nonce + ct + tag).decode("ascii")


def decrypt(blob: str, aad: str = "") -> str:
    try:
        version, _, body = blob.partition(".")
        if version != VERSION:
            raise ValueError
        raw = base64.urlsafe_b64decode(body.encode("ascii"))
        if len(raw) < _NONCE + _TAG:
            raise ValueError
        nonce, ct, tag = raw[:_NONCE], raw[_NONCE:-_TAG], raw[-_TAG:]
    except Exception:
        raise VaultError("malformed ciphertext") from None
    want = hmac.new(_subkey(b"mac"), f"{VERSION}|{aad}|".encode() + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise VaultError("ciphertext failed authentication")
    ks = _stream(_subkey(b"enc"), nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks)).decode("utf-8")
