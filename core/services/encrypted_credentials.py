"""Gedeelde Fernet value-level encryptie voor secrets in een JSON-dict.

Tokens en API-keys worden niet als platte tekst in een ``JSONField`` opgeslagen.
Hergebruikt de Fernet-machinerie en de ``enc::``-prefix-conventie van
``core.model_fields`` (EncryptedCharField), zodat encrypted en legacy-platte
waarden deterministisch te onderscheiden zijn.

Gedeelde core-variant van de orders-specifieke
``orders/services/accounting_credentials.py``: pure kopie van diezelfde logica,
zodat payments deze kan gebruiken zonder uit ``orders`` te importeren en de live
boekhoud-helper ongemoeid blijft. Zie docs/features/mollie-connect.md.
"""

from __future__ import annotations

from typing import Any

from cryptography.fernet import InvalidToken

from core.logging import get_logger
from core.model_fields import _ENC_PREFIX, _get_fernet

logger = get_logger(__name__)


def set_secret(creds: dict[str, Any], key: str, value: str) -> None:
    """Versleutel ``value`` en sla op in ``creds[key]`` als ``enc::<token>``.

    Een lege waarde wordt als lege string opgeslagen (niet versleuteld).
    """
    if not value:
        creds[key] = ""
        return
    token = _get_fernet().encrypt(value.encode()).decode()
    creds[key] = f"{_ENC_PREFIX}{token}"


def get_secret(creds: dict[str, Any], key: str) -> str:
    """Lees en ontsleutel ``creds[key]``.

    - Geen/lege/niet-string waarde -> "".
    - Geen ``enc::``-prefix -> platte (legacy) waarde, teruggegeven zoals hij is.
    - Wel prefix, decrypt lukt -> de platte secret.
    - Wel prefix, decrypt faalt (verkeerde/geroteerde key) -> error gelogd (zonder
      de waarde), "" teruggegeven (fail-closed: caller ziet "niet geconfigureerd").
    """
    raw = creds.get(key, "")
    if not isinstance(raw, str) or not raw:
        return ""
    if not raw.startswith(_ENC_PREFIX):
        return raw
    try:
        return _get_fernet().decrypt(raw[len(_ENC_PREFIX) :].encode()).decode()
    except InvalidToken:
        logger.error("encrypted_credential_decrypt_failed", key=key)
        return ""
