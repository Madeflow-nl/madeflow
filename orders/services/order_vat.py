"""Order-totalen via de centrale btw-module (``pricing.vat``).

Bouwt de ``(bedrag, tarief)``-regels uit een order in de juiste stand
(incl/excl via :func:`lines_include_vat`) en rekent de totalen per tarief.
``order.recalculate_totals`` en de integriteitscheck gebruiken deze ene
functie, zodat het order-totaal per constructie gelijk is aan het
factuurtotaal (de factuur voert dezelfde regels in dezelfde stand).
Zie ``docs/features/btw-afronding.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from orders.services.vat_mode import lines_include_vat
from pricing.vat import compute_totals

if TYPE_CHECKING:
    from orders.models import Order, OrderLine

_ZERO = Decimal("0.00")


def resolve_order_line_rate(line: OrderLine) -> Decimal:
    """Btw-tarief van een regel: snapshot ``tax_rate``, fallback productcategorie.

    Zelfde resolutie als de factuur (``_resolve_tax_rate``) zodat order, factuur
    en dagomzet per constructie hetzelfde tarief gebruiken. Niet bepaalbaar -> 0
    (fail-safe: geen crash, de regel telt mee als 0%).
    """
    if line.tax_rate is not None:
        return line.tax_rate
    product = line.product
    if product is not None and product.vat_category is not None:
        return product.vat_category.rate
    return _ZERO


def compute_order_totals(order: Order) -> tuple[Decimal, Decimal, Decimal]:
    """Bereken ``(total_excl, total_vat, total_incl)`` voor een order.

    Laadt de regels 1x (met productcategorie voor de tarief-fallback), bepaalt
    de stand uit diezelfde regels, en rekent per tarief over het totaal via
    ``pricing.vat``. In de incl-stand (B2C) is ``total_incl`` exact het bedrag
    dat de klant betaalde; in de excl-stand (B2B) is het ``grondslag + btw``.
    """
    lines = list(order.lines.select_related("product__vat_category"))
    prices_include_vat = lines_include_vat(order, lines)
    vat_lines: list[tuple[Decimal, Decimal]] = []
    for line in lines:
        amount = line.total_price or _ZERO
        if prices_include_vat:
            amount = amount + (line.total_tax or _ZERO)
        vat_lines.append((amount, resolve_order_line_rate(line)))
    return compute_totals(vat_lines, prices_include_vat=prices_include_vat)
