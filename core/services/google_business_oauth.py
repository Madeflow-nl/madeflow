"""OAuth2 token-management en account/location-fetch voor Google Business Profile.

Spiegel van ``orders.services.accounting_oauth`` maar tegen de Google-endpoints.
Tokens worden Fernet-versleuteld in ``GoogleBusinessConfig.credentials`` bewaard
via ``set_secret``/``get_secret`` (enc::-prefix); ze worden nooit gelogd of in
exceptions opgenomen. Fail-closed bij ontbrekende client-id/secret.

Geverifieerde endpoints (Google Business Profile API, docs feb 2026):
- Token:     https://oauth2.googleapis.com/token
- Accounts:  https://mybusinessaccountmanagement.googleapis.com/v1/accounts
- Locations: https://mybusinessbusinessinformation.googleapis.com/v1/{account}/locations
             (readMask verplicht)

Zie docs/features/google-business-profile-sync.md.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import requests
from django.conf import settings

from orders.services.accounting_credentials import get_secret, set_secret

if TYPE_CHECKING:
    from core.models import GoogleBusinessConfig

logger = logging.getLogger(__name__)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ACCOUNTS_URL = "https://mybusinessaccountmanagement.googleapis.com/v1/accounts"
GOOGLE_BUSINESS_INFO_BASE = "https://mybusinessbusinessinformation.googleapis.com/v1"
# readMask is verplicht op de locations.list-call; we tonen naam + titel in de
# mapping-dropdown (COMMIT_4). ``name`` is de resource-naam (locations/...) die
# in PickupLocation.google_location_name belandt.
GOOGLE_LOCATIONS_READ_MASK = "name,title"


class GoogleBusinessOAuthError(Exception):
    """OAuth/token-fout bij de Google Business Profile-koppeling.

    Draagt nooit een token in de boodschap, zodat ``logger.exception`` niets
    gevoeligs lekt.
    """


def _require_client_credentials() -> tuple[str, str]:
    """Return (client_id, client_secret) of raise fail-closed bij ontbreken."""
    client_id = getattr(settings, "GOOGLE_BUSINESS_CLIENT_ID", "")
    client_secret = getattr(settings, "GOOGLE_BUSINESS_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise GoogleBusinessOAuthError("Google Business OAuth is niet geconfigureerd.")
    return client_id, client_secret


def store_tokens(
    config: GoogleBusinessConfig,
    access_token: str,
    refresh_token_value: str,
    expires_in: int,
) -> None:
    """Sla access/refresh-token versleuteld + de vervaltijd op in credentials."""
    creds = config.credentials or {}
    set_secret(creds, "access_token", access_token)
    set_secret(creds, "refresh_token", refresh_token_value)
    creds["expires_at"] = int(time.time()) + expires_in
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])


def exchange_code(code: str) -> dict[str, Any]:
    """Wissel een autorisatie-code in voor tokens. Fail-closed op config.

    Returnt de ruwe token-respons (access_token/refresh_token/expires_in). Raise
    ``GoogleBusinessOAuthError`` met een token-vrije boodschap bij elke fout.
    """
    client_id, client_secret = _require_client_credentials()
    redirect_uri = getattr(settings, "GOOGLE_BUSINESS_REDIRECT_URI", "")
    try:
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            timeout=15,
        )
        resp.raise_for_status()
    except requests.HTTPError as e:
        raise GoogleBusinessOAuthError(
            f"Google token-exchange mislukt: HTTP {resp.status_code}"
        ) from e
    except requests.RequestException as e:
        raise GoogleBusinessOAuthError("Google token-exchange mislukt (netwerkfout).") from e
    token_data: dict[str, Any] = resp.json()
    return token_data


def refresh_token(config: GoogleBusinessConfig) -> str:
    """Refresh het access token. Google geeft bij refresh meestal geen nieuw refresh-token.

    Fail-closed bij ontbrekend refresh-token of config. Bij een 400/401 zet de
    methode ``last_error`` en raised, zodat de bakker "koppel opnieuw" ziet.
    """
    creds = config.credentials or {}
    rt = get_secret(creds, "refresh_token")
    if not rt:
        raise GoogleBusinessOAuthError("Geen refresh token beschikbaar - koppel opnieuw.")
    client_id, client_secret = _require_client_credentials()

    try:
        resp = requests.post(
            GOOGLE_TOKEN_URL,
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
        if resp.status_code in (400, 401):
            config.last_error = "Token verlopen - koppel opnieuw via Instellingen"
            config.save(update_fields=["last_error", "updated_at"])
            raise GoogleBusinessOAuthError("Google refresh token ongeldig - koppel opnieuw.") from e
        raise GoogleBusinessOAuthError(
            f"Google token refresh mislukt: HTTP {resp.status_code}"
        ) from e
    except requests.RequestException as e:
        raise GoogleBusinessOAuthError("Google token refresh mislukt (netwerkfout).") from e

    token_data = resp.json()
    access_token: str = token_data.get("access_token", "")
    new_rt: str = token_data.get("refresh_token", rt)  # Google: meestal geen nieuwe
    expires_in: int = token_data.get("expires_in", 3600)
    store_tokens(config, access_token, new_rt, expires_in)
    logger.info("google_business_token_refreshed", extra={"tenant": config.tenant_id})
    return access_token


def get_valid_token(config: GoogleBusinessConfig) -> str:
    """Haal een geldig access token op; refresh automatisch als (bijna) verlopen."""
    creds = config.credentials or {}
    expires_at = creds.get("expires_at", 0)
    if time.time() < expires_at - 60:  # 60s marge
        return get_secret(creds, "access_token")
    return refresh_token(config)


def fetch_accounts(access_token: str) -> list[dict[str, Any]]:
    """Haal de Google-accounts op waar deze gebruiker toegang toe heeft."""
    resp = requests.get(
        GOOGLE_ACCOUNTS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    resp.raise_for_status()
    accounts: list[dict[str, Any]] = resp.json().get("accounts", [])
    return accounts


def fetch_locations(access_token: str, account_name: str) -> list[dict[str, Any]]:
    """Haal de locaties onder een Google-account op (resource-naam + titel)."""
    resp = requests.get(
        f"{GOOGLE_BUSINESS_INFO_BASE}/{account_name}/locations",
        params={"readMask": GOOGLE_LOCATIONS_READ_MASK},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    resp.raise_for_status()
    locations: list[dict[str, Any]] = resp.json().get("locations", [])
    return locations
