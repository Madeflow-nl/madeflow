"""Logo-rij onderaan de webshop-footer: "Betalen met Bitcoin" en "Powered by MadeFlow".

Mockup: docs/mockups/bitcoin_betaalblok_footer/. Bitcoin staat er alleen bij een
bakker die bitcoin aan heeft.
"""

from __future__ import annotations

from typing import Any

from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def toon_bitcoin_in_footer(context: Any) -> bool:
    """True als de bakker bitcoin aan heeft en de koppeling compleet is.

    ``bitcoin_configured`` en niet ``bitcoin_gate_open``: de footer staat op elke
    pagina en mag geen node-ping doen. Hij zegt "deze bakker doet aan bitcoin";
    of je nu kunt betalen, beslist de checkout.
    """
    from pricing.services import bitcoin_configured

    request = context.get("request")
    tenant = getattr(request, "tenant", None)
    return tenant is not None and bitcoin_configured(tenant)


MADEFLOW_LOGO_MARK = "landing/img/madeflow-logo-mark.svg"


@register.simple_tag
def madeflow_logo_url() -> str:
    """URL van het MadeFlow-beeldmerk, of leeg als het bestand ontbreekt.

    Het logo gaat mee in de open versie (besluit 16 nov 2026). Ontbreekt het bestand toch,
    dan geeft de manifest-opslag een ValueError en zou elke webshoppagina crashen; de
    footer toont dan alleen de tekst "Powered by MadeFlow".
    """
    from django.contrib.staticfiles.storage import staticfiles_storage

    try:
        return str(staticfiles_storage.url(MADEFLOW_LOGO_MARK))
    except ValueError:
        return ""
