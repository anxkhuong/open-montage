"""At-rest encryption for third-party OAuth tokens.

Adapter over ``secret_crypto`` (workstream 6), so OAuth tokens and BYOK keys share one
key-management story: master key ``STUDIO_SECRETS_KEY`` (rotation via
``STUDIO_SECRETS_KEY_PREVIOUS``). Unlike BYOK values, tokens are never stored as plaintext:
``encrypt`` raises ``VaultError`` when no key is configured. ``aad`` (tenant|provider|kind)
is used as the ``secret_crypto`` context, so a row copied to another tenant fails to decrypt.
"""

from __future__ import annotations

import secret_crypto


class VaultError(Exception):
    """Raised without ever including plaintext or key material in the message."""


def configured() -> bool:
    return secret_crypto.is_configured()


def encrypt(plaintext: str, aad: str = "") -> str:
    try:
        out = secret_crypto.encrypt_text(plaintext, aad, require=True)
    except secret_crypto.SecretCryptoError as exc:
        raise VaultError(str(exc)) from None
    if plaintext and not secret_crypto.is_encrypted(out):
        raise VaultError("token was not encrypted")
    return out


def decrypt(blob: str, aad: str = "") -> str:
    if not secret_crypto.is_encrypted(blob):
        raise VaultError("stored token is not an encrypted envelope")
    try:
        return secret_crypto.decrypt_text(blob, aad)
    except secret_crypto.SecretCryptoError as exc:
        raise VaultError(str(exc)) from None
