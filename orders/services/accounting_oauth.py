"""Gedeelde OAuth2 token management voor Moneybird en Exact Online."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import requests
from django.conf import settings
from django.utils.translation import gettext

from core.exceptions import AccountingConnectionError, AccountingSyncError
from core.services.oauth_guest import store_guest_state
from core.services.oauth_state import RETURN_TO_SETTINGS, ensure_oauth_allowed, store_oauth_state
from orders.services.accounting_credentials import get_secret, set_secret

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import AccountingConfig

logger = logging.getLogger(__name__)

MONEYBIRD_TOKEN_URL = "https://moneybird.com/oauth/token"
MONEYBIRD_API_BASE = "https://moneybird.com/api/v2"

# Authorize-endpoints + Moneybird-scope. Eén bron voor zowel de settings-start
# als de onboarding-koppelstart (build_accounting_authorize_url).
MONEYBIRD_AUTH_URL = "https://moneybird.com/oauth/authorize"
EXACT_AUTH_URL = "https://start.exactonline.nl/api/oauth2/auth"
# Zonder scope defaultet Moneybird naar alleen sales_invoices (te weinig voor
# webhook-management + grootboek/dagomzet). Space-separated, URL-encoded.
_MONEYBIRD_SCOPE = "sales_invoices%20settings%20documents%20bank"


class AccountingOAuthNotConfiguredError(ValueError):
    """De OAuth-app van deze provider is op deze server niet ingesteld."""


_OAUTH_SETTINGS = {
    "moneybird": ("MONEYBIRD_CLIENT_ID", "MONEYBIRD_REDIRECT_URI", "Moneybird"),
    "exact": ("EXACT_CLIENT_ID", "EXACT_REDIRECT_URI", "Exact Online"),
}


def build_accounting_authorize_url(
    tenant: Tenant,
    provider: str,
    return_to: str = RETURN_TO_SETTINGS,
    *,
    user_id: int | None,
    guest: tuple[int, str] | None = None,
) -> str:
    """Bouw de authorize-URL voor een boekhoud-OAuth-provider + maak het state-nonce.

    ``return_to`` (server-enum) bepaalt waarheen de callback terugkeert; default
    ``"settings"`` houdt de Instellingen-flow ongewijzigd. ``provider`` moet
    ``"moneybird"`` of ``"exact"`` zijn (anders ``ValueError`` — fail-closed).
    Ontbreekt de client-id of het terugadres op deze server, dan
    ``AccountingOAuthNotConfiguredError`` vóór er een nonce ontstaat: anders stuurde
    de knop de bakker met een lege app-sleutel naar de provider.

    ``user_id`` is de ingelogde starter: alleen die kan de koppeling op de
    tenant-host afronden (B1). Demo-tenants krijgen ``PermissionDenied``.
    ``guest`` (uitnodiging, browserwaarde): een boekhouder zonder account (V6), alleen Exact.
    """
    ensure_oauth_allowed(tenant)
    if provider in _OAUTH_SETTINGS:
        client_key, redirect_key, label = _OAUTH_SETTINGS[provider]
        if not getattr(settings, client_key, "") or not getattr(settings, redirect_key, ""):
            raise AccountingOAuthNotConfiguredError(
                gettext("De koppeling met %(label)s is op deze server nog niet ingesteld.")
                % {"label": label}
            )
    if guest is not None:
        if provider != "exact" or user_id is not None:
            raise ValueError("Een boekhouder koppelt alleen Exact Online, zonder account.")
        state = store_guest_state(
            tenant_id=tenant.pk,
            provider=provider,
            return_to=return_to,
            invite_id=guest[0],
            browser_secret=guest[1],
        )
    else:
        state = store_oauth_state(tenant.pk, provider, return_to, user_id=user_id)
    if provider == "moneybird":
        client_id = getattr(settings, "MONEYBIRD_CLIENT_ID", "")
        redirect_uri = getattr(settings, "MONEYBIRD_REDIRECT_URI", "")
        return (
            f"{MONEYBIRD_AUTH_URL}?client_id={client_id}&redirect_uri={redirect_uri}"
            f"&response_type=code&scope={_MONEYBIRD_SCOPE}&state={state}"
        )
    if provider == "exact":
        client_id = getattr(settings, "EXACT_CLIENT_ID", "")
        redirect_uri = getattr(settings, "EXACT_REDIRECT_URI", "")
        return (
            f"{EXACT_AUTH_URL}?client_id={client_id}&redirect_uri={redirect_uri}"
            f"&response_type=code&state={state}"
        )
    raise ValueError(f"Onbekende boekhoud-provider: {provider}")


# Pad waarop COMMIT_5 het inkomende Moneybird-webhook-endpoint hangt op de
# landing-urlconf. Constante hier zodat de registratie en de route nooit
# uit elkaar lopen.
MONEYBIRD_PAID_WEBHOOK_PATH = "/webhooks/moneybird/invoice-paid/"
MONEYBIRD_PAID_WEBHOOK_EVENT = "sales_invoice_state_changed_to_paid"


def get_valid_token(config: AccountingConfig) -> str:
    """Haal een geldig access token op. Refresh automatisch als verlopen."""
    if config.provider == "exact":
        from orders.services.exact_token_chain import token_for

        return token_for(config)
    creds = config.credentials or {}
    expires_at = creds.get("expires_at", 0)

    if time.time() < expires_at - 60:  # 60s marge
        return get_secret(creds, "access_token")

    return refresh_token(config)


def refresh_token(config: AccountingConfig) -> str:
    """Refresh het access token via OAuth2 refresh flow."""
    creds = config.credentials or {}
    rt = get_secret(creds, "refresh_token")
    if not rt:
        raise AccountingConnectionError("Geen refresh token beschikbaar - koppel opnieuw")

    if config.provider == "moneybird":
        return _refresh_moneybird(config, rt)
    else:
        raise AccountingSyncError(f"OAuth refresh niet ondersteund voor {config.provider}")


def _refresh_moneybird(config: AccountingConfig, rt: str) -> str:
    """Refresh Moneybird access token."""
    client_id = getattr(settings, "MONEYBIRD_CLIENT_ID", "")
    client_secret = getattr(settings, "MONEYBIRD_CLIENT_SECRET", "")

    try:
        resp = requests.post(
            MONEYBIRD_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": rt,
            },
            timeout=15,
        )
        resp.raise_for_status()
    except requests.HTTPError as e:
        status = resp.status_code
        if status in (400, 401):
            config.last_error = "Token verlopen - koppel opnieuw via Instellingen"
            config.save(update_fields=["last_error", "updated_at"])
            from orders.services.accounting_connection_notice import LOGIN_EXPIRED, report_broken

            report_broken(config, LOGIN_EXPIRED)
            raise AccountingConnectionError(
                "Moneybird refresh token ongeldig - koppel opnieuw"
            ) from e
        raise AccountingSyncError(f"Moneybird token refresh mislukt: HTTP {status}") from e
    except requests.RequestException as e:
        raise AccountingSyncError(f"Moneybird token refresh mislukt: {e}") from e

    token_data = resp.json()
    access_token: str = token_data.get("access_token", "")
    new_rt: str = token_data.get("refresh_token", rt)
    expires_in: int = token_data.get("expires_in", 3600)

    store_tokens(config, access_token, new_rt, expires_in)
    logger.info("moneybird_token_refreshed", extra={"tenant": config.tenant_id})
    return access_token


def store_tokens(
    config: AccountingConfig,
    access_token: str,
    refresh_token_value: str,
    expires_in: int,
) -> None:
    """Sla tokens op in config.credentials."""
    creds = config.credentials or {}
    set_secret(creds, "access_token", access_token)
    set_secret(creds, "refresh_token", refresh_token_value)
    creds["expires_at"] = int(time.time()) + expires_in
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])
    from orders.services.accounting_connection_notice import close_broken

    close_broken(config.tenant)


def register_moneybird_paid_webhook(config: AccountingConfig) -> None:
    """Registreer Moneybird paid-webhook bij de administratie van de tenant.

    Idempotent: als ``config.webhook_token`` al gevuld is geldt de vorige
    registratie en wordt geen tweede aangemaakt. Fail-open: een mislukte
    registratie laat de OAuth-koppeling staan (gelogd, geen exception naar
    buiten). Het webhook-token wordt nooit gelogd.
    """
    if config.webhook_token:
        return

    admin_id = (config.credentials or {}).get("administration_id", "")
    if not admin_id:
        logger.warning("moneybird_webhook_register_no_admin_id")
        return

    webhook_url = f"https://{settings.WEBHOOK_HOST}{MONEYBIRD_PAID_WEBHOOK_PATH}"
    try:
        access_token = get_valid_token(config)
        resp = requests.post(
            f"{MONEYBIRD_API_BASE}/{admin_id}/webhooks.json",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            # Moneybird verwacht velden top-level (geen `webhook`-wrapper, anders
            # dan bv. sales_invoices.json) en het event-veld heet `enabled_events`,
            # niet `events`. Bevestigd via developer.moneybird.com/webhooks/.
            json={
                "url": webhook_url,
                "enabled_events": [MONEYBIRD_PAID_WEBHOOK_EVENT],
            },
            timeout=15,
        )
        if resp.status_code not in (200, 201):
            # Body in de log, anders is een 400 onmogelijk te diagnosticeren
            # (Moneybird stuurt het concrete probleem in resp.text).
            logger.warning(
                "moneybird_webhook_register_failed",
                extra={"status": resp.status_code, "body": resp.text[:500]},
            )
            return
        data = resp.json()
    except Exception:
        logger.exception("moneybird_webhook_register_failed")
        return

    webhook_token = data.get("token", "")
    if not webhook_token:
        logger.warning("moneybird_webhook_no_token_in_response")
        return

    config.webhook_token = webhook_token
    config.save(update_fields=["webhook_token", "updated_at"])
    logger.info("moneybird_webhook_registered")
