"""OAuth-state voor een starter zonder account: de boekhouder met een code (V6b, 3 dec 2026).

De gewone claim (``claim_oauth_callback``) hoort bij een ingelogde gebruiker en blijft zonder
gebruiker dicht. Hier hoort de koppeling bij een uitnodiging én bij de browser waarin hij begon:
die browser heeft een willekeurige waarde in een cookie, wij bewaren alleen de hash. Zonder die
cookie kan niemand de koppeling afmaken, ook niet met de code of het teruggestuurde adres.

Eigen cache-voorvoegsel: de twee claims kunnen nooit elkaars geparkeerde code pakken. Of de
uitnodiging nog geldt, toetst de aanroeper bij het afronden (onder een rij-slot).
"""

from __future__ import annotations

import hashlib
import secrets

from django.conf import settings
from django.core.cache import cache

from core.services.oauth_state import (
    _OAUTH_STATE_CACHE_PREFIX,
    _OAUTH_STATE_TTL_SECONDS,
    OAuthStateRecord,
    ParkedOAuthCallback,
)

_PARKED_PREFIX = "oauth_parked_guest:"
_BURNED_PREFIX = "oauth_parked_guest_used:"


def new_browser_secret() -> str:
    """De waarde voor de cookie; nooit bewaren, alleen de hash."""
    return secrets.token_urlsafe(32)


def hash_browser_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def store_guest_state(
    *, tenant_id: int, provider: str, return_to: str, invite_id: int, browser_secret: str
) -> str:
    """Eenmalige state zonder gebruiker, gebonden aan uitnodiging en browser."""
    # audit: geen gebruikersactie - alleen cache; het koppelen zelf logt de flow
    if not browser_secret:
        raise ValueError("Een state zonder browserwaarde is niet te beschermen.")
    nonce = f"{settings.OAUTH_STATE_PREFIX}{secrets.token_urlsafe(32)}"
    cache.set(
        f"{_OAUTH_STATE_CACHE_PREFIX}{nonce}",
        {
            "tenant_id": tenant_id,
            "provider": provider,
            "return_to": return_to,
            "user_id": None,
            "invite_id": invite_id,
            "browser_hash": hash_browser_secret(browser_secret),
        },
        timeout=_OAUTH_STATE_TTL_SECONDS,
    )
    return nonce


def park_guest_callback(record: OAuthStateRecord, code: str) -> str | None:
    """Parkeer de code van een boekhouder; None als de state niet van een boekhouder is."""
    if record.guest is None or record.user_id is not None or not code:
        return None
    key = secrets.token_urlsafe(32)
    cache.set(
        f"{_PARKED_PREFIX}{key}",
        {
            "owner": [
                record.tenant_id,
                record.provider,
                record.guest.invite_id,
                record.guest.browser_hash,
            ],
            "return_to": record.return_to,
            "code": code,
        },
        timeout=_OAUTH_STATE_TTL_SECONDS,
    )
    return key


def claim_guest_callback(
    key: str, *, tenant_id: int, provider: str, invite_id: int, browser_secret: str
) -> ParkedOAuthCallback | None:
    """Alleen dezelfde browser, uitnodiging, bakkerij en provider. Elke poging verbrandt de sleutel."""
    # audit: geen gebruikersactie - alleen cache; het koppelen zelf logt de flow
    if not key:
        return None
    cache_key = f"{_PARKED_PREFIX}{key}"
    data = cache.get(cache_key)
    cache.delete(cache_key)
    if not isinstance(data, dict) or not browser_secret:
        return None
    # ``add`` is atomair: van twee gelijktijdige claims wint er precies één.
    if not cache.add(f"{_BURNED_PREFIX}{key}", 1, timeout=_OAUTH_STATE_TTL_SECONDS):
        return None
    if data["owner"] != [tenant_id, provider, invite_id, hash_browser_secret(browser_secret)]:
        return None
    return ParkedOAuthCallback(provider=provider, code=data["code"], return_to=data["return_to"])
