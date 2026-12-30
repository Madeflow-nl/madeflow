"""Tap to Pay op de handheld via de CCV SoftPOS-app (PLAN_KASSA_HANDHELD COMMIT_17).

De server start de betaling bij CCV met ``method: softpos``; de browser opent daarna de deeplink
``ccvsoftpos://transaction?methodTransactionId=...&callback=...`` naar de app op hetzelfde toestel.
De app keert terug naar de callback, maar dat is een signaal en geen bewijs: de uitkomst komt
alleen uit ``GET /transaction`` (``CcvTerminalProvider.read``), net als bij een vaste terminal.

Achter een slot dat standaard dicht staat (``CCV_SOFTPOS_ALLOWED``): pas open na de testgate
(CCV-testsleutel + goedgekeurd toestel, ontwikkelaarsopties uit). Zie
``docs/features/ccv-pinterminal.md`` (sectie SoftPOS).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.core.cache import cache

if TYPE_CHECKING:
    from payments.models import MollieTerminal, Payment

# Het pad van de terugkeerpagina op de kassa-host (``kassa/urls.py``).
RETURN_PATH = "/softpos/terug/"
# CCV: ``ccvsoftpos`` voor de echte app, ``ccvsoftpos-demo`` voor de demo-app van de dev kit.
DEFAULT_SCHEME = "ccvsoftpos"
# De deeplink is alleen nodig tussen de start en het antwoord aan de kassa (zelfde verzoek);
# daarna leest de kassa de uitkomst bij de server. Kort bewaren is genoeg.
_LINK_TTL_SECONDS = 15 * 60


def softpos_allowed() -> bool:
    """Staat Tap to Pay open? Standaard dicht (besluit productowner: niet live voor de testgate)."""
    return bool(getattr(settings, "CCV_SOFTPOS_ALLOWED", False))


def is_softpos_terminal(terminal: MollieTerminal | None) -> bool:
    """Is dit een CCV SoftPOS-installatie (en staat het slot open)?"""
    return (
        terminal is not None
        and terminal.provider == "ccv"
        and bool(terminal.softpos)
        and softpos_allowed()
    )


def return_url_for(webhook_url: str, order_id: int) -> str:
    """Het adres waar de app naar terugkeert: de terugkeerpagina op de host van de kassa."""
    parts = urlsplit(webhook_url)
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}{RETURN_PATH}?{urlencode({'order': order_id})}"


def deeplink(method_transaction_id: str, callback_url: str) -> str:
    """De deeplink naar de CCV SoftPOS-app voor deze betaling."""
    scheme = getattr(settings, "CCV_SOFTPOS_SCHEME", "") or DEFAULT_SCHEME
    query = urlencode({"methodTransactionId": method_transaction_id, "callback": callback_url})
    return f"{scheme}://transaction?{query}"


def _cache_key(payment_id: int) -> str:
    return f"ccv-softpos-link:{payment_id}"


def remember_link(payment: Payment, link: str) -> None:
    """Bewaar de deeplink van deze betaling tot de kassa hem ophaalt (zelfde verzoek)."""
    cache.set(_cache_key(payment.pk), link, _LINK_TTL_SECONDS)


def link_for(payment: Payment | None) -> str:
    """De deeplink van deze betaling, of leeg (geen SoftPOS, of al verlopen)."""
    if payment is None:
        return ""
    return str(cache.get(_cache_key(payment.pk)) or "")
