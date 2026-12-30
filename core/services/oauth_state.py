"""Gedeelde OAuth-state-nonce helper voor alle OAuth-koppelingen.

Eén bron voor de kortlevende, eenmalige state-nonce die de boekhoudkoppeling
(Moneybird/Exact) en de Google Business Profile-koppeling delen. Het nonce is
willekeurig en bevat zelf geen tenant-info, zodat de waarde in authorize-URL's,
Referer-headers en logs niets verraadt. De tenant + provider gaan in de gedeelde
Django-cache (DatabaseCache lokaal, Redis in productie - bereikbaar vanaf zowel
de start-host als de callback-host madeflow.nl), met een korte TTL. De callback
consumeert het nonce eenmalig.

Zie docs/features/oauth-callback-crossdomain.md voor de achtergrond (dit verving
de oude deterministische HMAC-state, die als niet-verlopend, herbruikbaar kaartje
koppeling-kaping toeliet zodra de login van de callback af was).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from core.models import Tenant

_OAUTH_STATE_CACHE_PREFIX = "oauth_state:"
_OAUTH_STATE_TTL_SECONDS = 600  # 10 min: ruim voor de klik-en-goedkeuren-ronde
_PARKED_CACHE_PREFIX = "oauth_parked:"
_PARKED_TTL_SECONDS = 600  # 10 min: ruim voor een eventuele herlogin op de tenant-host

# Bestemming na de callback. Server-gekozen enum (nooit user-supplied), zodat de
# callback naar een vaste reverse()-URL mapt en er geen open-redirect ontstaat.
RETURN_TO_SETTINGS = "settings"
RETURN_TO_ONBOARDING = "onboarding"
RETURN_TO_ACCOUNTING_WIZARD = "boekhoudwizard"
_DEFAULT_RETURN_TO = RETURN_TO_SETTINGS


def store_oauth_state(
    tenant_id: int,
    provider: str,
    return_to: str = _DEFAULT_RETURN_TO,
    user_id: int | None = None,
) -> str:
    """Maak een eenmalig, kortlevend OAuth-state-nonce en bewaar het serverside.

    ``return_to`` is een server-gekozen enum die de callback vertelt waarheen terug
    te keren (default ``"settings"``); bestaande callers laten 'm weg en houden hun
    gedrag. Returnt het nonce dat in de authorize-URL meegaat; de callback consumeert
    het eenmalig via ``consume_oauth_state`` / ``consume_oauth_state_full``.

    ``user_id`` is de ingelogde gebruiker die de koppeling start. Alleen een state
    mét ``user_id`` kan via ``park_oauth_callback``/``claim_oauth_callback`` worden
    afgerond (BakteamROOD okt 2026, B1); zonder faalt de claim (fail-closed).
    """
    # Voorvoegsel per installatie (PLAN_KLANTENLAAG_SCHEIDING): de callback herkent zo bij
    # welke installatie de koppeling begon (core/services/oauth_doorsturen.py).
    nonce = f"{settings.OAUTH_STATE_PREFIX}{secrets.token_urlsafe(32)}"
    cache.set(
        f"{_OAUTH_STATE_CACHE_PREFIX}{nonce}",
        {
            "tenant_id": tenant_id,
            "provider": provider,
            "return_to": return_to,
            "user_id": user_id,
        },
        timeout=_OAUTH_STATE_TTL_SECONDS,
    )
    return nonce


@dataclass(frozen=True)
class OAuthGuest:
    """Starter zonder account: een uitnodiging plus de browser waarin hij begon (V6b)."""

    invite_id: int
    browser_hash: str


@dataclass(frozen=True)
class OAuthStateRecord:
    """De inhoud van een geconsumeerd state-nonce."""

    tenant_id: int
    provider: str
    return_to: str
    user_id: int | None
    guest: OAuthGuest | None = None


def _guest_from(data: dict[str, object]) -> OAuthGuest | None:
    invite_id, browser_hash = data.get("invite_id"), data.get("browser_hash")
    if not isinstance(invite_id, int) or not isinstance(browser_hash, str) or not browser_hash:
        return None
    return OAuthGuest(invite_id, browser_hash)


def _consume_record(state: str) -> OAuthStateRecord | None:
    """Verifieer + consumeer (eenmalig) en geef (tenant_id, provider, return_to) of None.

    Fail-closed: een ontbrekend, verlopen, al-geconsumeerd of mis-gevormd nonce geeft
    None (de caller maakt daar een 400 van), nooit een 500. Een ontbrekende/ongeldige
    ``return_to`` valt terug op de default (``"settings"``).
    """
    if not state:
        return None
    cache_key = f"{_OAUTH_STATE_CACHE_PREFIX}{state}"
    data = cache.get(cache_key)
    if not isinstance(data, dict):
        return None
    cache.delete(cache_key)  # single-use
    tenant_id = data.get("tenant_id")
    provider = data.get("provider")
    if not isinstance(tenant_id, int) or not isinstance(provider, str):
        return None
    return_to = data.get("return_to")
    if not isinstance(return_to, str):
        return_to = _DEFAULT_RETURN_TO
    user_id = data.get("user_id")
    if not isinstance(user_id, int):
        user_id = None
    return OAuthStateRecord(tenant_id, provider, return_to, user_id, _guest_from(data))


def consume_oauth_state_record(state: str) -> OAuthStateRecord | None:
    """Als ``consume_oauth_state_full``, maar met de starter (``user_id``) erbij."""
    return _consume_record(state)


def _consume_raw(state: str) -> tuple[int, str, str] | None:
    record = _consume_record(state)
    if record is None:
        return None
    return record.tenant_id, record.provider, record.return_to


def consume_oauth_state(state: str) -> tuple[int, str] | None:
    """Verifieer en consumeer een OAuth-state-nonce. Returnt (tenant_id, provider) of None."""
    raw = _consume_raw(state)
    if raw is None:
        return None
    tenant_id, provider, _return_to = raw
    return tenant_id, provider


def consume_oauth_state_full(state: str) -> tuple[int, str, str] | None:
    """Als ``consume_oauth_state``, maar ook met de server-gekozen ``return_to``-bestemming."""
    return _consume_raw(state)


@dataclass(frozen=True)
class ParkedOAuthCallback:
    """Een geparkeerde provider-code, klaar om op de tenant-host in te wisselen."""

    provider: str
    code: str
    return_to: str


def park_oauth_callback(record: OAuthStateRecord, code: str) -> str | None:
    """Parkeer de provider-code van een callback zonder sessie (madeflow.nl).

    De callback wisselt niets in: hij bewaart alleen de code met de state-gegevens
    onder een nieuwe, eenmalige overdrachtssleutel en stuurt door naar de
    tenant-host. Pas daar (``claim_oauth_callback``) wordt hij ingewisseld, en
    alleen door wie de koppeling startte. Zo kan een bakker die via een
    phishinglink een vreemde koppeling goedkeurt, zijn tokens niet bij een andere
    bakkerij laten landen. Geen tokens in de cache, alleen de kortlevende code.

    Returnt None als de state geen starter kent (oude of foute flow, fail-closed).
    """
    if record.user_id is None or not code:
        return None
    key = secrets.token_urlsafe(32)
    cache.set(
        f"{_PARKED_CACHE_PREFIX}{key}",
        {
            "tenant_id": record.tenant_id,
            "user_id": record.user_id,
            "provider": record.provider,
            "return_to": record.return_to,
            "code": code,
        },
        timeout=_PARKED_TTL_SECONDS,
    )
    return key


def claim_oauth_callback(
    key: str, tenant_id: int, user_id: int | None, provider: str
) -> ParkedOAuthCallback | None:
    """Claim een geparkeerde code: alleen dezelfde starter op dezelfde tenant.

    Eenmalig, ook bij een mislukte poging: elke claim verbrandt de sleutel, zodat
    wie de sleutel ziet maar niet de starter is, hem niet daarna alsnog kan
    gebruiken. None bij ontbrekend, verlopen, al geclaimd, andere tenant, andere
    gebruiker of andere provider.
    """
    # audit: geen gebruikersactie - alleen cache; het koppelen zelf logt de flow
    if not key:
        return None
    if user_id is None:
        cache.delete(f"{_PARKED_CACHE_PREFIX}{key}")
        return None
    cache_key = f"{_PARKED_CACHE_PREFIX}{key}"
    data = cache.get(cache_key)
    cache.delete(cache_key)
    if not isinstance(data, dict):
        return None
    if (
        data.get("tenant_id") != tenant_id
        or data.get("user_id") != user_id
        or data.get("provider") != provider
    ):
        return None
    code = data.get("code")
    return_to = data.get("return_to")
    if not isinstance(code, str) or not isinstance(return_to, str):
        return None
    return ParkedOAuthCallback(provider=provider, code=code, return_to=return_to)


def ensure_oauth_allowed(tenant: Tenant) -> None:
    """Weiger het starten van een koppeling op een demo-tenant.

    Demo-tenants laten rolchecks door (alleen-lezen-demo); een OAuth-start
    daar zou een anoniem bruikbare state voor een echte provider uitgeven.
    """
    if getattr(tenant, "is_demo", False):
        raise PermissionDenied(_("Koppelingen zijn niet beschikbaar in de demo."))
