"""``{% maatwerk_blok "voet" as html %}``: een maatwerkblok dat de winkel nooit breekt.

Zie ``shop/services/maatwerk.py``. Faalt het blok bij het renderen, dan komt er een lege tekst
terug (de basis toont dan de gewone kop of voet) en een melding in de log. Lokaal (DEBUG) gaat
de fout gewoon door, zodat je hem ziet terwijl je het maatwerk bouwt.
"""

from __future__ import annotations

import logging
from typing import Any

from django import template
from django.conf import settings
from django.template.loader import get_template
from django.utils.safestring import SafeString, mark_safe

from shop.services.maatwerk import blok_sjabloon

register = template.Library()
logger = logging.getLogger(__name__)


@register.simple_tag(takes_context=True)
def maatwerk_blok(context: template.Context, naam: str) -> SafeString | str:
    mw: Any = context.get("maatwerk")
    if not mw or naam not in getattr(mw, "blokken", ()):
        return ""
    try:
        gegevens: dict[str, Any] = {str(k): v for k, v in context.flatten().items()}
        request = context.get("request")
        if "site" not in gegevens:
            # Een blok leest dezelfde stekkerdoos als de homepage (60 s cache per tenant).
            from shop.services.site import site_gegevens

            gegevens["site"] = site_gegevens(
                request.tenant,  # type: ignore[union-attr]
                getattr(request, "LANGUAGE_CODE", None),
            )
        html = get_template(blok_sjabloon(mw.slug, naam)).render(gegevens, request)
    except Exception:
        if settings.DEBUG:
            raise
        logger.exception("maatwerk_blok_faalt", extra={"slug": mw.slug, "blok": naam})
        return ""
    return mark_safe(html)  # noqa: S308 - eigen sjabloon met autoescape, geen vrije invoer
