"""Het ?-knopje per backoffice-scherm met de filmstappen die bij dat scherm horen.

Gebruik: {% load hulp_tags %} en {% hulp_knop "recept-detail" "Titel van het paneel" %}. Welke stappen
bij een sleutel horen staat in landing/hulp.py (HULP_SCHERMEN); docs/features/hulppagina.md.

De films en de hulppagina zitten in de private app `landing`. Zonder die app, zonder film op deze
server of zonder passende stappen rendert de tag niets: het scherm werkt dan gewoon zonder ?.
De films en hun stappen zijn Nederlands; in een andere taal van de backoffice blijft de knop weg.
"""

from __future__ import annotations

from typing import Any

from django import template
from django.apps import apps
from django.utils import translation

from core.services.platform_contact import platform_contact

register = template.Library()


@register.inclusion_tag("includes/_hulp_scherm.html")
def hulp_knop(sleutel: str, titel: str = "") -> dict[str, Any]:
    if not apps.is_installed("landing") or not (translation.get_language() or "").startswith("nl"):
        return {"hulp": None}
    from landing.hulp import hulp_voor_scherm

    hulp = hulp_voor_scherm(sleutel)
    if hulp is None:
        return {"hulp": None}
    contact = platform_contact()
    return {
        "hulp": hulp,
        "titel": titel,
        "support": bool(contact.whatsapp or contact.support_email),
    }
