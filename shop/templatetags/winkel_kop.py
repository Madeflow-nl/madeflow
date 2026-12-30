"""Winkelkop van het website-thema (docs/features/winkelweergave.md).

``{% winkel_kop_gegevens as zoek %}`` geeft wat de winkelkop nodig heeft (synoniemen en de
categorieën voor de schappenrij), of None als de tenant de rijenweergave niet gebruikt. Dan
blijft de gewone themakop staan.
"""

from __future__ import annotations

from typing import Any

from django import template

from shop.services.winkelweergave import kop_zoekbalk

register = template.Library()


@register.simple_tag(takes_context=True)
def winkel_kop_gegevens(context: template.Context) -> dict[str, Any] | None:
    request = context.get("request")
    tenant = getattr(request, "tenant", None)
    return kop_zoekbalk(tenant) if tenant is not None else None
