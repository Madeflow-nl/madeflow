"""Provider-neutrale suppression-helper (reactiveren van een geblokkeerd adres).

Eén publiek contract — `remove_from_suppression_list(tenant, email)` — dat op
basis van `active_provider(tenant)` (C5-resolver) de juiste provider-API kiest:

- **Mailgun**: DELETE op de bounces-API van het tenant-domein.
- **Postmark**: POST suppression-delete op de transactionele stream (`outbound`).
  Postmark auto-suppresst hard bounces; deze call reactiveert het adres.

Semantiek ongewijzigd t.o.v. het oude `mailgun_api`: True bij succes (of "al
weg"), False bij een ontbrekende sleutel, andere status, of netwerkfout
(fail-closed — nooit stil True bij een API-fout).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import requests
from django.conf import settings

from core.logging import get_logger
from notifications.services.provider import active_provider

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Postmark's transactionele default-stream (besluit Q2). Alle huidige mailtypes
# rijden hierover; suppression-beheer gebeurt per stream.
_POSTMARK_TRANSACTIONAL_STREAM = "outbound"


def remove_from_suppression_list(tenant: Tenant, email: str) -> bool:
    """Reactiveer een adres bij de actieve provider van de tenant.

    Returns True bij succes (of als het adres al niet meer gesuppresst was),
    False bij ontbrekende config, een andere status of een netwerkfout.
    """
    if active_provider(tenant) == "postmark":
        return _remove_postmark(email)
    return _remove_mailgun(tenant, email)


def _remove_mailgun(tenant: Tenant, email: str) -> bool:
    """Remove email from Mailgun bounces suppression list.

    Returns True on success (200) or if already removed (404).
    Returns False on other status codes or exceptions.
    """
    api_key = settings.MAILGUN_API_KEY
    if not api_key:
        return False

    domain = tenant.mailgun_domain or settings.MAILGUN_SENDER_DOMAIN
    if not domain:
        return False

    api_url = settings.MAILGUN_API_URL or "https://api.eu.mailgun.net/v3"
    url = f"{api_url}/{domain}/bounces/{email}"

    try:
        response = requests.delete(url, auth=("api", api_key), timeout=10)
        if response.status_code in (200, 404):
            return True
        logger.warning(
            "mailgun_suppression_remove_failed",
            email=email,
            status_code=response.status_code,
        )
        return False
    except requests.RequestException:
        logger.warning(
            "mailgun_suppression_remove_error",
            email=email,
        )
        return False


def _remove_postmark(email: str) -> bool:
    """Verwijder een suppression op Postmark's transactionele stream (= reactiveren).

    Returns True bij 200 (Postmark accepteert de delete idempotent, ook als het
    adres niet gesuppresst was), False bij ontbrekende token, andere status of
    netwerkfout.
    """
    token = settings.POSTMARK_SERVER_TOKEN
    if not token:
        return False

    api_url = settings.POSTMARK_API_URL or "https://api.postmarkapp.com"
    url = f"{api_url}/message-streams/{_POSTMARK_TRANSACTIONAL_STREAM}/suppressions/delete"

    try:
        response = requests.post(
            url,
            json={"Suppressions": [{"EmailAddress": email}]},
            headers={
                "X-Postmark-Server-Token": token,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            timeout=10,
        )
        if response.status_code == 200:
            return True
        logger.warning(
            "postmark_suppression_remove_failed",
            email=email,
            status_code=response.status_code,
        )
        return False
    except requests.RequestException:
        logger.warning(
            "postmark_suppression_remove_error",
            email=email,
        )
        return False
