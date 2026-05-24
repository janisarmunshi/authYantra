"""Field-level encryption using Fernet (AES-128-CBC + HMAC-SHA256).

Key derivation: PBKDF2HMAC-SHA256 with 100 000 iterations so that a short or
medium-length ENCRYPTION_KEY still produces full-entropy 32-byte key material.

Backward-compatible: if the new key fails to decrypt an existing ciphertext the
service automatically retries with the legacy padded key (< v2 installs).  Once
every encrypted field has been re-written the _get_fernet_legacy() path can be
removed.
"""
import base64
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from config import get_settings

_fernet: Fernet | None = None
_fernet_legacy: Fernet | None = None

# Static salt keeps derivation deterministic; the raw ENCRYPTION_KEY is the secret.
_KDF_SALT = b"authyantra-fernet-v1"
_KDF_ITERATIONS = 100_000


def _derive_key(raw_key: str) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_KDF_SALT,
        iterations=_KDF_ITERATIONS,
        backend=default_backend(),
    )
    return kdf.derive(raw_key.encode())


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        key_raw = get_settings().ENCRYPTION_KEY
        derived = _derive_key(key_raw)
        _fernet = Fernet(base64.urlsafe_b64encode(derived))
    return _fernet


def _get_fernet_legacy() -> Fernet:
    """Pre-v2 key derivation — used only for decrypting old ciphertext."""
    global _fernet_legacy
    if _fernet_legacy is None:
        key_raw = get_settings().ENCRYPTION_KEY
        key_bytes = key_raw.encode()[:32].ljust(32, b"0")
        _fernet_legacy = Fernet(base64.urlsafe_b64encode(key_bytes))
    return _fernet_legacy


def encrypt(value: str) -> str:
    """Encrypt plaintext → URL-safe base64 ciphertext (PBKDF2-derived key)."""
    return _get_fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    """Decrypt ciphertext.  Falls back to the legacy key for pre-v2 rows."""
    try:
        return _get_fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return _get_fernet_legacy().decrypt(token.encode()).decode()


def encrypt_json(obj: Any) -> str:
    return encrypt(json.dumps(obj))


def decrypt_json(token: str) -> Any:
    return json.loads(decrypt(token))
