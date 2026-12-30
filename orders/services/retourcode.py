"""Retourcode: normaliseren en digest (docs/features/retour.md).

Zelfde patroon als cadeaucodes (``gifts/services/credentials.py``): alleen een digest
over tenant plus genormaliseerde code komt in de database, nooit de leesbare code.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import TYPE_CHECKING

from gifts.services.credentials import CODE_ALPHABET, CODE_LENGTH

if TYPE_CHECKING:
    from core.models import Tenant


def normaliseer_retourcode(code: str) -> str | None:
    """Invoer naar de 8 codetekens; ``None`` als het geen geldige code kan zijn."""
    if not isinstance(code, str):
        return None
    schoon = code.upper().replace("-", "").replace(" ", "")
    if len(schoon) != CODE_LENGTH or any(teken not in CODE_ALPHABET for teken in schoon):
        return None
    return schoon


def retourcode_digest(tenant: Tenant, code: str) -> str | None:
    """sha256 over tenant en genormaliseerde code; ``None`` bij een ongeldige vorm."""
    schoon = normaliseer_retourcode(code)
    if schoon is None:
        return None
    return hashlib.sha256(f"retour:{tenant.pk}:{schoon}".encode()).hexdigest()


def nieuwe_retourcode() -> str:
    """Leesbare code ``XXXX-XXXX`` uit het cadeau-alfabet (geen 0/1/I/L/O)."""
    ruw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{ruw[:4]}-{ruw[4:]}"
