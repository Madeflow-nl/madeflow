"""Shared pricing calculation helpers.

Single source of truth for BTW conversion. Used by webshop serializer,
order service, en product write-pad. Zie ADR-0006 voor de canon-regel.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

CENTS = Decimal("0.01")
MICROS = Decimal("0.000001")


def price_excl_to_incl(price_excl: Decimal, vat_rate: Decimal) -> Decimal:
    """Convert price excl BTW to incl BTW, rounded to cents.

    Uses ROUND_HALF_UP to match Dutch tax rounding convention.
    This is THE canonical conversion — serializers and order services
    must both use this function.
    """
    return (price_excl * (1 + vat_rate)).quantize(CENTS, rounding=ROUND_HALF_UP)


def incl_to_excl(price_incl: Decimal, vat_rate: Decimal) -> Decimal:
    """Convert inclusive price to exclusive, 6-decimal precision.

    Canon voor round-trip BTW: tikt klant 2,00 op een 9%-product, dan
    wordt 1,834862 opgeslagen. Bij display via price_excl_to_incl en
    quantize_for_display komt 2,00 er weer uit. Zie ADR-0006.

    Caller is verantwoordelijk voor geldige rate (0 <= rate < 1).
    """
    return (price_incl / (Decimal("1") + vat_rate)).quantize(MICROS, rounding=ROUND_HALF_UP)


def derived_price(source_price: Decimal, discount_percentage: Decimal) -> Decimal:
    """Prijs (excl) van een afgeleide categorie, 6-decimal precisie.

    Single source of truth voor materialisatie en de reken-vangnetten in
    resolve_price. Op 6 decimalen, niet op centen: bij 0% korting is de
    afgeleide prijs exact de bronprijs (1,834862 blijft 1,834862, dus incl
    2,00 in plaats van 1,99). Zie ADR-0006.
    """
    return (source_price * (1 - discount_percentage / Decimal("100"))).quantize(
        MICROS, rounding=ROUND_HALF_UP
    )


def quantize_for_display(value: Decimal) -> Decimal:
    """Round Decimal to 2 places for display, ROUND_HALF_UP.

    Single source of truth voor de display-rand. Overal waar 6-decimal
    storage naar 2-decimal display gaat (UI, JSON-output, totalen,
    Mollie payment-amount) deze helper gebruiken. Zie ADR-0006.
    """
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)
