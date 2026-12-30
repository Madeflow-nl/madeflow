"""Mollie Connect (OAuth) service voor settlements.

De zelf-bediening-laag: de bakker koppelt zijn Mollie via inloggen + toestemming
in plaats van een handmatig plak-token. Deze module bouwt de authorize-URL,
wisselt de callback-code in + verifieert de koppeling, geeft een geldige
geauthenticeerde Mollie-client terug (met native refresh) en levert de gedeelde
"is gekoppeld"-waarheid. Geen HTTP/request-details hier - dat is de view
(COMMIT_3). Zie docs/features/mollie-connect.md.

Top-level module (zoals ``payout_sync.py``), niet onder ``services/``: de
gevoelige token-dict wordt ``enc::``-versleuteld via
``core.services.encrypted_credentials`` en de Mollie-client ververst het token
zelf (geen hand-gerolde refresh-lus, anders dan Moneybird/Exact).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from django.conf import settings
from django.utils import timezone
from mollie.api.client import Client as MollieClient

from core.logging import get_logger
from core.services.activity_log import log_activity
from core.services.encrypted_credentials import get_secret, set_secret
from core.services.oauth_state import RETURN_TO_SETTINGS, ensure_oauth_allowed, store_oauth_state
from payments.models import TenantPaymentSettings

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Geverifieerd tegen de Mollie-OAuth-docs + de officiele oauth2-mollie-php
# provider (2026-06): dot-separator, space-separated in de scope-param.
MOLLIE_OAUTH_SCOPES = ["settlements.read", "payments.read", "refunds.read"]


class MollieOAuthError(Exception):
    """Mollie-OAuth-config of -flow faalt (fail-closed naar de caller)."""


def _get_oauth_config() -> tuple[str, str, str]:
    """Lees de OAuth-app-config uit settings. Fail-closed bij ontbrekende waarde.

    Geen halve flow met een lege client_id: zonder volledige config stoppen we
    expliciet (de view maakt daar een nette melding van).
    """
    client_id = getattr(settings, "MOLLIE_OAUTH_CLIENT_ID", "")
    client_secret = getattr(settings, "MOLLIE_OAUTH_CLIENT_SECRET", "")
    redirect_uri = getattr(settings, "MOLLIE_OAUTH_REDIRECT_URI", "")
    if not (client_id and client_secret and redirect_uri):
        raise MollieOAuthError(
            "Mollie OAuth niet geconfigureerd "
            "(MOLLIE_OAUTH_CLIENT_ID/SECRET/REDIRECT_URI ontbreekt)."
        )
    return client_id, client_secret, redirect_uri


def _replace_state(url: str, state: str) -> str:
    """Vervang de ``state``-query-param in ``url`` door onze eigen nonce.

    De Mollie-client (``OAuth2Session``) genereert intern een eigen random state;
    wij overschrijven die met onze eenmalige nonce, zodat de cross-domain callback
    de tenant kan resolven via ``consume_oauth_state``.
    """
    parts = urlparse(url)
    query = parse_qs(parts.query)
    query["state"] = [state]
    return urlunparse(parts._replace(query=urlencode(query, doseq=True)))


def _encrypt_token_into(creds: dict[str, Any], token: dict[str, Any]) -> None:
    """Schrijf een Mollie-token-dict versleuteld in ``creds`` (in-place).

    Gevoelige waarden (access/refresh) via ``set_secret`` (``enc::``); de niet-
    gevoelige ``expires_at``/``token_type`` blijven plat zodat de native refresh
    de vervaltijd kan lezen zonder te ontsleutelen.
    """
    set_secret(creds, "access_token", token.get("access_token", ""))
    set_secret(creds, "refresh_token", token.get("refresh_token", ""))
    expires_at = token.get("expires_at")
    if expires_at is None and token.get("expires_in") is not None:
        expires_at = time.time() + float(token["expires_in"])
    creds["expires_at"] = expires_at or 0
    creds["token_type"] = token.get("token_type", "Bearer")


def _make_token_writer(
    payment_settings: TenantPaymentSettings,
) -> Callable[[dict[str, Any]], None]:
    """Bouw de ``set_token``-callback die een vers (ververst) token terugschrijft.

    De Mollie-client roept deze callback aan bij auto-refresh; wij persisteren het
    nieuwe token versleuteld, zodat de volgende call het verse token gebruikt.
    """

    def writer(token: dict[str, Any]) -> None:
        _encrypt_token_into(payment_settings.mollie_oauth_credentials, token)
        payment_settings.save(update_fields=["mollie_oauth_credentials", "updated_at"])

    return writer


def build_authorize_url(
    tenant: Tenant, return_to: str = RETURN_TO_SETTINGS, *, user_id: int | None
) -> str:
    """Bouw de Mollie authorize-URL met onze eenmalige state-nonce.

    ``return_to`` (server-enum) bepaalt waarheen de callback terugkeert; default
    ``"settings"`` houdt de Instellingen-flow ongewijzigd. ``user_id`` is de
    ingelogde starter: alleen die rondt de koppeling op de tenant-host af (B1).
    Fail-closed: zonder volledige OAuth-config -> ``MollieOAuthError``; een
    demo-tenant -> ``PermissionDenied``.
    """
    ensure_oauth_allowed(tenant)
    client_id, client_secret, redirect_uri = _get_oauth_config()
    nonce = store_oauth_state(tenant.pk, "mollie", return_to, user_id=user_id)
    client = MollieClient()
    # token={} -> nog niet geautoriseerd -> setup_oauth bouwt de authorize-URL
    # (lokaal, geen netwerk) en returnt (authorized, url).
    _authorized, url = client.setup_oauth(
        client_id,
        client_secret,
        redirect_uri,
        MOLLIE_OAUTH_SCOPES,
        {},  # type: ignore[arg-type]  # Mollie-stub typt token als str; runtime = dict
        lambda _token: None,
    )
    if not url:
        raise MollieOAuthError("Mollie gaf geen authorize-URL terug.")
    return _replace_state(url, nonce)


def handle_callback(tenant: Tenant, code: str) -> None:
    """Wissel de callback-code in en koppel alleen bij geslaagde verificatie.

    Verifieer-op-koppelen (les fase 5): we tonen de koppeling pas als "gekoppeld"
    nadat een mini-call (``settlements.list(limit=1)``) is gelukt - settlements
    bestaan alleen live + met de juiste scope. Faalt de exchange of de verificatie,
    dan bewaren we NIETS van het token en zetten we status "fout". Fail-closed.
    """
    client_id, client_secret, redirect_uri = _get_oauth_config()
    payment_settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant)

    client = MollieClient()
    client.setup_oauth(
        client_id,
        client_secret,
        redirect_uri,
        MOLLIE_OAUTH_SCOPES,
        {},  # type: ignore[arg-type]  # Mollie-stub typt token als str; runtime = dict
        lambda _token: None,
    )
    try:
        # Exchange-by-code (niet authorization_response): de cross-domain callback
        # heeft geen sessie om de state tegen te valideren; consume_oauth_state in
        # de view is de gate. Daarom rechtstreeks via de OAuth2Session van de client.
        token = client._oauth_client.fetch_token(
            client.OAUTH_TOKEN_URL,
            code=code,
            client_secret=client_secret,
        )
        # Verifieer-op-koppelen: faalt bij verkeerde scope/test-modus.
        client.settlements.list(limit=1)
    except Exception as exc:
        logger.warning("mollie_oauth_connect_failed", tenant=tenant.pk, error=str(exc))
        payment_settings.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR
        payment_settings.mollie_oauth_last_error = _translate_error(exc)
        payment_settings.save(
            update_fields=["mollie_oauth_status", "mollie_oauth_last_error", "updated_at"]
        )
        return

    _encrypt_token_into(payment_settings.mollie_oauth_credentials, token)
    payment_settings.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
    payment_settings.mollie_oauth_last_error = ""
    payment_settings.mollie_oauth_last_sync_at = timezone.now()
    payment_settings.save(
        update_fields=[
            "mollie_oauth_credentials",
            "mollie_oauth_status",
            "mollie_oauth_last_error",
            "mollie_oauth_last_sync_at",
            "updated_at",
        ]
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="mollie_connected",
        target_type="payment_settings",
        target_id=payment_settings.pk,
    )


def get_valid_mollie_client(tenant: Tenant) -> MollieClient:
    """Geef een geauthenticeerde Mollie-client met native refresh terug.

    De ``set_token``-callback schrijft een ververst token versleuteld terug. Raise
    ``MollieOAuthError`` als er geen OAuth-creds zijn (geen lege/anonieme client).
    """
    client_id, client_secret, redirect_uri = _get_oauth_config()
    try:
        payment_settings = TenantPaymentSettings.objects.get(tenant=tenant)
    except TenantPaymentSettings.DoesNotExist as exc:
        raise MollieOAuthError("Geen Mollie-OAuth-koppeling voor deze bakkerij.") from exc

    creds = payment_settings.mollie_oauth_credentials or {}
    access_token = get_secret(creds, "access_token")
    if not access_token:
        raise MollieOAuthError("Geen Mollie-OAuth-koppeling voor deze bakkerij.")

    token = {
        "access_token": access_token,
        "refresh_token": get_secret(creds, "refresh_token"),
        "token_type": creds.get("token_type", "Bearer"),
        "expires_at": creds.get("expires_at", 0),
    }
    client = MollieClient()
    client.setup_oauth(
        client_id,
        client_secret,
        redirect_uri,
        MOLLIE_OAUTH_SCOPES,
        token,  # type: ignore[arg-type]  # Mollie-stub typt token als str; runtime = dict
        _make_token_writer(payment_settings),
    )
    return client


def is_mollie_connected(tenant: Tenant) -> bool:
    """Gedeelde waarheid: geldige OAuth-creds OF een niet-leeg plak-token.

    Eén bron voor sync, scherm en card. Doet geen netwerk-call (geen kosten/N+1).
    """
    try:
        payment_settings = TenantPaymentSettings.objects.get(tenant=tenant)
    except TenantPaymentSettings.DoesNotExist:
        return False
    creds = payment_settings.mollie_oauth_credentials or {}
    if get_secret(creds, "access_token"):
        return True
    return bool(payment_settings.mollie_settlements_token)


def disconnect(tenant: Tenant) -> None:
    """Wis de OAuth-koppeling (creds + status). Het plak-token blijft ongemoeid."""
    try:
        payment_settings = TenantPaymentSettings.objects.get(tenant=tenant)
    except TenantPaymentSettings.DoesNotExist:
        return
    payment_settings.mollie_oauth_credentials = {}
    payment_settings.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_NONE
    payment_settings.mollie_oauth_last_error = ""
    payment_settings.save(
        update_fields=[
            "mollie_oauth_credentials",
            "mollie_oauth_status",
            "mollie_oauth_last_error",
            "updated_at",
        ]
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="mollie_disconnected",
        target_type="payment_settings",
        target_id=payment_settings.pk,
    )


def _translate_error(exc: Exception) -> str:
    """Vertaal een koppel-fout naar een korte NL-reden voor de UI (geen secrets)."""
    return (
        "Koppeling mislukt. Controleer of je Mollie-organisatie uitbetalingen "
        "toestaat en probeer opnieuw te verbinden."
    )
