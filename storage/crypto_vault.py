"""Symmetric Fernet encryption vault for per-user broker credentials and OAuth tokens."""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


def derive_fernet_key(raw_key: str, *, strict: bool = False) -> bytes:
    """Return a valid 32-byte urlsafe-base64 Fernet key from raw config string.

    When strict=True (production), missing or short (<16 chars) keys raise ValueError
    instead of falling back to a hardcoded string.
    """
    cleaned = raw_key.strip()
    if strict and len(cleaned) < 16:
        raise ValueError("BROKER_MASTER_KEY must be set (min 16 characters) in strict mode")
    if cleaned:
        try:
            Fernet(cleaned.encode("utf-8"))
            return cleaned.encode("utf-8")
        except Exception:
            digest = hashlib.sha256(cleaned.encode("utf-8")).digest()
            return base64.urlsafe_b64encode(digest)
    digest = hashlib.sha256(b"pip-core-53-dev-broker-vault-fallback").digest()
    return base64.urlsafe_b64encode(digest)


def mask_secret(value: str, visible_tail: int = 4) -> str:
    """Mask sensitive secrets for safe UI display without leaking plaintext."""
    if not value:
        return ""
    if len(value) <= visible_tail:
        return "•" * len(value)
    return ("•" * min(8, len(value) - visible_tail)) + value[-visible_tail:]


class SecretVault:
    """Encrypts and decrypts JSON credential blobs at rest using Fernet (AES-128-CBC + HMAC-SHA256)."""

    def __init__(self, master_key: str = "", *, strict: bool = False) -> None:
        self._fernet = Fernet(derive_fernet_key(master_key, strict=strict))

    def encrypt_str(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt_str(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Unable to decrypt stored broker credentials (invalid BROKER_MASTER_KEY)") from exc

    def encrypt_json(self, payload: dict[str, Any]) -> str:
        return self.encrypt_str(json.dumps(payload, separators=(",", ":")))

    def decrypt_json(self, ciphertext: str) -> dict[str, Any]:
        raw = self.decrypt_str(ciphertext)
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Decrypted payload is not a JSON object")
        return data
