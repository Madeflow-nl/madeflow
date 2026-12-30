"""Actiekorting: het eurobedrag per soort, verdeeld en bevroren in de productregels.

Besluiten 4-6 van ``docs/plans/PLAN_ACTIECODE_KORTING.md``: de korting gaat alleen over
productregels (geen verzending, geen kleine-bestellingtoeslag, geen regels van € 0) en
nooit over meer dan hun bedrag. Hij wordt naar rato van het incl-regelbedrag verdeeld
(``pricing.vat.allocate_pro_rata``) en bevriest in ``total_price``/``total_tax``; de
stukprijs blijft de catalogusprijs en ``promo_discount`` houdt het kortingsdeel zichtbaar.
Zo rekenen order-totaal, factuur, creditnota, herroeping, retour en split zonder eigen
kortingslogica goed. Afronden gebeurt alleen in ``pricing/``.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.translation import gettext_noop

from orders.services.order_vat import resolve_order_line_rate
from orders.services.vat_mode import lines_include_vat
from pricing.vat import allocate_pro_rata, percentage_of, sats_to_eur, vat_from_incl, vat_on_excl
from promotions.models import PromoCode
from promotions.services.redemption import PromoError

if TYPE_CHECKING:
    from orders.models import Order, OrderLine

PROMO_RATE_UNAVAILABLE = gettext_noop("Bitcoin-korting is nu niet beschikbaar, probeer het later.")

_ZERO = Decimal("0.00")


def _line_incl(line: OrderLine) -> Decimal:
    return (line.total_price or _ZERO) + (line.total_tax or _ZERO)


def is_discountable(line: OrderLine) -> bool:
    """Productregel met een bedrag: geen verzending of toeslag, geen gratis regel."""
    if line.product is not None and line.product.is_shipping_fee:
        return False
    return _line_incl(line) > 0


def discountable_subtotal_incl(lines: Iterable[OrderLine]) -> Decimal:
    """Het bedrag waarover korting kan: som incl. btw van de kortbare productregels."""
    return sum((_line_incl(line) for line in lines if is_discountable(line)), _ZERO)


def discount_eur(
    promo: PromoCode, subtotal_incl: Decimal, eur_per_btc: Decimal | None = None
) -> Decimal:
    """Korting in euro (incl. btw) voor dit productbedrag; nooit meer dan het bedrag zelf.

    Sats zonder koers: ``PromoError`` (fail-closed, besluit 10). Een cadeaucode heeft geen
    korting: ``ValueError``.
    """
    # audit: geen gebruikersactie - berekening
    if promo.kind == PromoCode.KIND_EUR and promo.discount_amount is not None:
        amount = promo.discount_amount
    elif promo.kind == PromoCode.KIND_PCT and promo.discount_percentage is not None:
        amount = percentage_of(subtotal_incl, promo.discount_percentage)
    elif promo.kind == PromoCode.KIND_SATS and promo.discount_sats is not None:
        if eur_per_btc is None:
            raise PromoError(PROMO_RATE_UNAVAILABLE)
        amount = sats_to_eur(promo.discount_sats, eur_per_btc)
    else:
        raise ValueError("Deze actiecode geeft geen korting.")
    return max(min(amount, subtotal_incl), _ZERO)


def _discount_line(line: OrderLine, share: Decimal, include_vat: bool) -> Decimal:
    """Kort één regel met ``share`` (incl.); geeft de daling van het incl-regelbedrag."""
    rate = resolve_order_line_rate(line)
    old_incl = _line_incl(line)
    if include_vat:
        new_incl = max(old_incl - share, _ZERO)  # restcent van de verdeling nooit onder 0
        line.total_tax = vat_from_incl(new_incl, rate)
        line.total_price = new_incl - line.total_tax
    else:
        share_excl = share - vat_from_incl(share, rate)
        line.total_price = max((line.total_price or _ZERO) - share_excl, _ZERO)
        line.total_tax = vat_on_excl(line.total_price, rate)
    drop = old_incl - _line_incl(line)
    line.promo_discount = (line.promo_discount or _ZERO) + drop
    line.save(update_fields=["total_price", "total_tax", "promo_discount", "updated_at"])
    return drop


def apply_discount_to_lines(order: Order, amount: Decimal) -> Decimal:
    """Verdeel ``amount`` (incl.) over de productregels van ``order``; geeft het toegepaste bedrag.

    Alleen binnen een transactie (de regels worden gelockt). In de incl-stand daalt het
    order-totaal exact met het toegepaste bedrag; in de excl-stand daalt de grondslag en
    volgt de btw (hooguit een cent afrondverschil per regel). De aanroeper doet daarna
    ``order.recalculate_totals()``.
    """
    # audit: geen gebruikersactie - onderdeel van het plaatsen, de verzilvering logt
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Korting verdelen kan alleen binnen de ordertransactie.")
    if amount <= 0:
        return _ZERO
    lines = list(
        order.lines.select_for_update(of=("self",))
        .select_related("product__vat_category")
        .order_by("pk")
    )
    eligible = [line for line in lines if is_discountable(line)]
    if not eligible:
        return _ZERO
    include_vat = lines_include_vat(order, lines)
    weights = [_line_incl(line) for line in eligible]
    amount = min(amount, sum(weights, _ZERO))
    applied = _ZERO
    for line, share in zip(eligible, allocate_pro_rata(amount, weights), strict=True):
        if share > 0:
            applied += _discount_line(line, share, include_vat)
    return applied
