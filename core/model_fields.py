"""Custom model fields voor MadeFlow.

EncryptedCharField — Fernet-encrypted CharField for secrets at rest.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from cryptography.fernet import Fernet
from django.conf import settings
from django.db import models


def _get_fernet() -> Fernet:
    """Return a Fernet instance using FIELD_ENCRYPTION_KEY from settings."""
    key = getattr(settings, "FIELD_ENCRYPTION_KEY", "")
    if not key:
        raise ValueError(
            "settings.FIELD_ENCRYPTION_KEY is required for encrypted fields. "
            "Generate one with: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
        )
    # Accept either a raw Fernet key (44-char base64) or an arbitrary string
    # that we derive a 32-byte key from via SHA-256.
    try:
        # Validate it's a proper Fernet key (url-safe base64, 32 bytes)
        raw = base64.urlsafe_b64decode(key)
        if len(raw) == 32:
            return Fernet(key.encode() if isinstance(key, str) else key)
    except Exception:
        pass
    # Derive a Fernet key from an arbitrary secret string
    derived = base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest())
    return Fernet(derived)


# Prefix to distinguish encrypted values from plaintext during migration.
_ENC_PREFIX = "enc::"


class EncryptedCharField(models.CharField[str, str]):
    """CharField that transparently encrypts/decrypts using Fernet.

    Stored as ``enc::<fernet-token>`` in the database. Plaintext values
    (pre-migration) are returned as-is on read and encrypted on next save.
    """

    def get_prep_value(self, value: str | None) -> str | None:
        """Python → DB: encrypt non-empty values."""
        if value is None or value == "":
            return value
        # Already encrypted (shouldn't happen, but be safe)
        if isinstance(value, str) and value.startswith(_ENC_PREFIX):
            return value
        f = _get_fernet()
        token = f.encrypt(value.encode()).decode()
        return f"{_ENC_PREFIX}{token}"

    def from_db_value(self, value: str | None, expression: Any, connection: Any) -> str | None:
        """DB → Python: decrypt if encrypted, pass through plaintext."""
        if value is None or value == "":
            return value
        if isinstance(value, str) and value.startswith(_ENC_PREFIX):
            f = _get_fernet()
            decrypted: str = f.decrypt(value[len(_ENC_PREFIX) :].encode()).decode()
            return decrypted
        # Pre-migration plaintext — return as-is, will be encrypted on next save
        return value

    def deconstruct(self) -> tuple[str, str, list[Any], dict[str, Any]]:
        name_str, path, args_seq, kwargs = super().deconstruct()
        # Present as a regular CharField in migrations so Django doesn't
        # generate spurious AlterField ops when the import path changes.
        path = "django.db.models.CharField"
        return name_str, path, list(args_seq), kwargs
