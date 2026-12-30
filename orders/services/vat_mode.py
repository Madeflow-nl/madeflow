"""Gedeelde btw-stand-bepaling voor een order (B2C incl vs B2B excl).

Eén plek die bepaalt of de btw van een order in de incl-stand (webshop,
B2C) of de excl-stand (zakelijk, B2B) berekend moet worden. Order, factuur,
creditnota, dagomzet en de providers gebruiken ALLEMAAL deze helper en
geven het resultaat door aan ``pricing.vat``, zodat ze nooit van stand
verschillen. Zie ``docs/features/btw-afronding.md``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orders.models import Order, OrderLine


def lines_include_vat(order: Order, lines: Iterable[OrderLine]) -> bool:
    """Bepaal de btw-stand uit reeds-geladen regels (prefetch-vriendelijk).

    Primair signaal: B2C-regels krijgen ``unit_price_incl`` gevuld op het
    bestelmoment (``order_create``), B2B-regels niet. Dat is de bevroren
    waarheid en de meest betrouwbare bron. Heeft geen enkele regel het veld
    (legacy regels van voor ``unit_price_incl``), dan valt de stand terug op
    de prijscategorie van de klant.

    LET OP: het "geen enkele regel"-geval is ambigu (een B2B-order en een
    legacy-B2C-order hebben beide alle ``unit_price_incl = None``). De
    fallback lost dit meestal op, maar kan misfiren bij een B2B-order voor
    een klant met een B2C-categorie. Omdat order, factuur en integriteit
    dezelfde helper gebruiken blijven ze onderling consistent; alleen de
    stand-vs-klant kan in die zeldzame edge afwijken.
    """
    if any(line.unit_price_incl is not None for line in lines):
        return True

    category = getattr(order.customer, "price_category", None)
    return bool(category and category.display_incl_vat)


def order_prices_include_vat(order: Order) -> bool:
    """Bepaal de btw-stand van een order; laadt de regels (zie :func:`lines_include_vat`).

    Gebruikt ``order.lines.all()`` zodat een ``prefetch_related("lines")`` op de
    caller wordt hergebruikt (geen extra query).
    """
    return lines_include_vat(order, order.lines.all())
