"""Maatwerk voor één klant in de bestelmodule: een stylesheet en twee vaste blokken.

docs/features/website-stekkerdoos.md, "Maatwerk in de bestelmodule". De homepage kiest al een
maatwerk-sjabloon (``shop/services/ontwerpen.py``); de bestelmodule zelf (assortiment, mandje,
afrekenen) blijft altijd van MadeFlow. Maatwerk mag daar alleen:

- ``static/maatwerk/<slug>/stijl.css`` laden, als laatste stylesheet;
- ``templates/maatwerk/<slug>/_kop.html`` tonen boven de kop (een band, geen vervanging);
- ``templates/maatwerk/<slug>/_voet.html`` tonen in plaats van de gewone voet.

Zo kan maatwerk de functionele delen (inloggen, mandje, betalen) nooit weghalen. Een blok dat
niet laadt of bij het renderen faalt, valt stil terug op de gewone opmaak (``maatwerk_tags``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings
from django.contrib.staticfiles import finders
from django.template import TemplateDoesNotExist
from django.template.loader import get_template

from core.models import Tenant
from shop.services.ontwerpen import _VEILIG

logger = logging.getLogger(__name__)

BLOKKEN = ("kop", "voet")
STIJL = "stijl.css"


@dataclass(frozen=True)
class Maatwerk:
    slug: str = ""
    css: str = ""  # static-pad, leeg = geen eigen stylesheet
    blokken: frozenset[str] = frozenset()

    @property
    def actief(self) -> bool:
        return bool(self.css or self.blokken)


GEEN = Maatwerk()


def blok_sjabloon(slug: str, naam: str) -> str:
    return f"maatwerk/{slug}/_{naam}.html"


def _zoek(slug: str) -> Maatwerk:
    css_pad = f"maatwerk/{slug}/{STIJL}"
    css = css_pad if finders.find(css_pad) else ""
    blokken = set()
    for naam in BLOKKEN:
        try:
            get_template(blok_sjabloon(slug, naam))
        except TemplateDoesNotExist:
            continue
        except Exception:  # syntaxfout in het maatwerk: niet tonen, wel melden
            logger.exception("maatwerk_blok_onbruikbaar", extra={"slug": slug, "blok": naam})
            continue
        blokken.add(naam)
    if not css and not blokken:
        return GEEN
    return Maatwerk(slug=slug, css=css, blokken=frozenset(blokken))


@lru_cache(maxsize=256)
def _zoek_bewaard(slug: str) -> Maatwerk:
    # Maatwerk verandert alleen bij een deploy (nieuwe processen), dus per proces bewaren mag.
    return _zoek(slug)


def maatwerk_voor(tenant: Tenant | None) -> Maatwerk:
    """Het maatwerk van deze tenant, of ``GEEN``; een slug met rare tekens doet nooit mee."""
    slug = getattr(tenant, "slug", "") or ""
    if not _VEILIG.match(slug):
        return GEEN
    if settings.DEBUG:  # lokaal meteen zien wat je verandert
        return _zoek(slug)
    return _zoek_bewaard(slug)
