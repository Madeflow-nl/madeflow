"""Afmelding bij Postmark op de broadcast-stream van een bakkerij (ManualSuppression).

Lokaal afmelden is leidend; deze module zet daarna, na de commit, dezelfde keuze bij
Postmark zodat geen enkele verzendweg (ook een los script) het adres nog mailt.
Herinschrijven haalt de suppressie weg. Daarnaast twee alleen-lezen helpers voor het
verzendcommando: de huidige suppressielijst en de afmeldstand van de stream.

API: https://postmarkapp.com/developer/api/suppressions-api en
https://postmarkapp.com/developer/api/message-streams-api.
"""

from __future__ import annotations

from typing import Any

import requests
from django.conf import settings
from django.db import transaction

from core.logging import get_logger
from core.models import Tenant
from notifications.exceptions import MailPermanent, MailTransient
from notifications.services.broadcast import broadcast_route

logger = get_logger(__name__)

_TIMEOUT = 10
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


def _api(path: str) -> str:
    base = getattr(settings, "POSTMARK_API_URL", "") or "https://api.postmarkapp.com"
    return f"{base.rstrip('/')}{path}"


def _headers() -> dict[str, str]:
    return {
        "X-Postmark-Server-Token": settings.POSTMARK_SERVER_TOKEN,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def push_broadcast_suppression(tenant: Tenant, email: str, *, suppress: bool) -> bool:
    """Zet (of verwijder) één ManualSuppression op de broadcast-stream van de tenant.

    True bij "Suppressed"/"Deleted". False bij een permanente fout (geen route, 4xx,
    "Failed"): gelogd, niet opnieuw proberen. MailTransient bij netwerk, 429 of 5xx,
    zodat de Celery-taak het later opnieuw probeert.
    """
    # audit: geen gebruikersactie - providerkant van een al gelogde consentwijziging.
    try:
        stream = broadcast_route(tenant)["stream"]
    except MailPermanent:
        logger.warning("newsletter_suppression_failed", tenant_id=tenant.pk, reason="route")
        return False
    suffix = "" if suppress else "/delete"
    try:
        response = requests.post(
            _api(f"/message-streams/{stream}/suppressions{suffix}"),
            json={"Suppressions": [{"EmailAddress": email}]},
            headers=_headers(),
            timeout=_TIMEOUT,
        )
    except requests.RequestException:
        raise MailTransient("Postmark niet bereikbaar.") from None
    if response.status_code in _RETRY_STATUS:
        raise MailTransient(f"Postmark gaf {response.status_code}.")
    expected = "Suppressed" if suppress else "Deleted"
    try:
        results = response.json().get("Suppressions") if response.status_code == 200 else None
    except ValueError:
        results = None
    ok = isinstance(results, list) and any(
        isinstance(item, dict) and item.get("Status") == expected for item in results
    )
    if not ok:
        logger.warning(
            "newsletter_suppression_failed",
            tenant_id=tenant.pk,
            reason="status",
            status_code=response.status_code,
            suppress=suppress,
        )
    return ok


def schedule_broadcast_suppression(tenant: Tenant, email: str, *, suppress: bool) -> None:
    """Na de commit: Celery-taak met retry; is de broker weg, dan één directe poging."""
    # audit: geen gebruikersactie - providerkant van een al gelogde consentwijziging.

    def _dispatch() -> None:
        from notifications.tasks import sync_broadcast_suppression

        try:
            sync_broadcast_suppression.delay(tenant.pk, email, suppress)
        except Exception:  # noqa: BLE001 - broker onbereikbaar mag de afmelding niet raken
            logger.warning("newsletter_suppression_queue_unavailable", tenant_id=tenant.pk)
            try:
                push_broadcast_suppression(tenant, email, suppress=suppress)
            except MailTransient:
                logger.warning(
                    "newsletter_suppression_failed", tenant_id=tenant.pk, reason="transient"
                )

    transaction.on_commit(_dispatch)


def fetch_broadcast_suppressions(tenant: Tenant) -> set[str]:
    """Alle gesuppreste adressen op de broadcast-stream (alleen lezen, fail-closed)."""
    stream = broadcast_route(tenant)["stream"]
    try:
        response = requests.get(
            _api(f"/message-streams/{stream}/suppressions/dump"),
            headers=_headers(),
            timeout=30,
        )
        data: Any = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        data = None
    items = data.get("Suppressions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise MailPermanent("Suppressielijst van Postmark niet op te halen.")
    return {
        item["EmailAddress"].strip().lower()
        for item in items
        if isinstance(item, dict) and isinstance(item.get("EmailAddress"), str)
    }


def stream_unsubscribe_handling(tenant: Tenant) -> str:
    """`Postmark`, `Custom` of `None` voor de broadcast-stream (alleen lezen, fail-closed)."""
    stream = broadcast_route(tenant)["stream"]
    try:
        response = requests.get(
            _api(f"/message-streams/{stream}"), headers=_headers(), timeout=_TIMEOUT
        )
        data: Any = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        data = None
    config = data.get("SubscriptionManagementConfiguration") if isinstance(data, dict) else None
    mode = config.get("UnsubscribeHandlingType") if isinstance(config, dict) else None
    if not isinstance(mode, str) or not mode:
        raise MailPermanent("Afmeldstand van de stream niet op te halen.")
    return mode
