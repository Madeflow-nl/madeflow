"""Documenttaal van een factuur, bepaald op het moment van aanmaken (COMMIT_62).

Eén order: de vastgelegde ordertaal, ook als die taal later niet meer is vrijgegeven;
de factuur hoort bij de bestelling zoals de klant die deed. Verzamelfactuur over
meerdere orders: de voorkeur van de klant op het factuurmoment, langs dezelfde
vrijgaveregel als een scherm (`resolve_interactive_language`), dus anders de
tenantstandaard of NL. Bedragen, btw en nummering hangen hier nooit van af.
"""

from __future__ import annotations

from collections.abc import Sequence

from core.language_policy import normalize_language, resolve_interactive_language
from core.models import Tenant
from orders.models import Order


def factuurtaal(orders: Sequence[Order], tenant: Tenant) -> str:
    """De taal waarin deze factuur wordt opgemaakt; muteert niets."""
    # audit: geen gebruikersactie - leest alleen.
    if len(orders) == 1:
        return normalize_language(orders[0].language) or "nl"
    customer = orders[0].customer if orders else None
    voorkeur = getattr(customer, "language_preference", "") if customer is not None else ""
    return resolve_interactive_language(tenant, voorkeur)
