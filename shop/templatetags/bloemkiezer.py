"""Bloemkiezer-knopje in de webshop (docs/features/winkelpaginas.md, "Bloemkiezer").

``{% bloemkiezer_knopfoto as foto %}`` geeft de url van een meelfoto voor het knopje, of None.
"""

from __future__ import annotations

from django import template

from shop.services.bloemkiezer import knopfoto

register = template.Library()


@register.simple_tag(takes_context=True)
def bloemkiezer_knopfoto(context: template.Context) -> str | None:
    request = context.get("request")
    tenant = getattr(request, "tenant", None)
    return knopfoto(tenant) if tenant is not None else None
