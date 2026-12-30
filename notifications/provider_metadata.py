"""Veldnamen in de tracking-metadata die met een mail naar de provider gaat.

Postmark weigert een mail met HTTP 422 zodra een veldnaam in de metadata langer is
dan 20 tekens (een waarde mag hooguit 80 tekens zijn). De interne sleutel in
`context_ids` (`communication_context_id`, 24 tekens) mag dus niet als veldnaam mee;
de provider krijgt de korte naam hieronder. Mails die nog met de oude naam onderweg
zijn (Mailgun user-variables) blijven leesbaar via `context_ref`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

MAX_FIELD_NAME_LENGTH = 20
CONTEXT_REF_FIELD = "comm_context_id"
_LEGACY_CONTEXT_REF_FIELD = "communication_context_id"


def context_ref(metadata: Mapping[str, Any]) -> Any:
    """De contextreferentie uit provider-metadata, onder de korte of de oude naam."""
    return metadata.get(CONTEXT_REF_FIELD) or metadata.get(_LEGACY_CONTEXT_REF_FIELD)
