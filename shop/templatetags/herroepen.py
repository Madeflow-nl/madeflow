"""Ingang "Herroepen" in footers en bij bestellingen (docs/features/herroeping.md).

Dunne laag over ``orders.services.bedenktijd``; de regels staan daar.
"""

from __future__ import annotations

from typing import Any

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def toon_herroepen_link(context: Any) -> bool:
    """True als de footer de link "Bestelling herroepen" toont (bakkerij verkoopt per post)."""
    from orders.services.bedenktijd import toon_herroepen

    request = context.get("request")
    tenant = getattr(request, "tenant", None)
    return tenant is not None and toon_herroepen(tenant)


@register.filter
def herroepen_stand(order: Any) -> dict[str, Any] | None:
    """Link en open/dicht voor de knop "Herroepen" bij één bestelling, of ``None``."""
    from orders.services.bedenktijd import herroepen_stand as stand

    return stand(order)
