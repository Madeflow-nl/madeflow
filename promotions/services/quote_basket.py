"""Mandbedrag voor de actiecode-quote, met dezelfde regelberekening als het plaatsen.

Een procentkorting en de drempel rekenen over het incl-bedrag van de productregels. Het
plaatsen rekent die regels met opties en tekst-toeslag (``_price_product_line``); de quote
deed dat met kale prijzen, zodat getoond en gerekend uiteenliepen (koude blik 17 nov, 2e
ronde, punt 3). Hier dezelfde regelberekening (``_calculate_line_snapshot``) met de
basisprijs uit de prefetch: geen query per gewone regel, één per regel met opties.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from orders.services.order_line_pricing import (
    _calculate_line_snapshot,
    _resolve_selected_options,
)
from orders.services.verzendquote import _mandproducten
from pricing.services import apply_account_discount, resolve_price, tekst_toeslag

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from products.models import PriceCategory, Product


@dataclass(frozen=True)
class BasketLine:
    """Eén mandregel zoals de checkout hem bestelt; de tekst zelf hoeft de quote niet te zien."""

    product_id: int
    quantity: int
    option_ids: tuple[int, ...] = ()
    has_custom_text: bool = False
    # Keuzes met aantal (ADR-0025); None = oud protocol via ``option_ids``.
    keuzes: tuple[tuple[int, int], ...] | None = None


def _line_incl(
    product: Product,
    line: BasketLine,
    price_category: PriceCategory,
    account: CustomerAccount | None,
) -> Decimal:
    if product.is_digitaal:  # zoals ``_price_product_line``: een recept is altijd gratis
        return Decimal("0")
    price = apply_account_discount(resolve_price(product, price_category), account)
    if price is None or product.vat_category is None:
        return Decimal("0")  # het plaatsen weigert zo'n regel; de quote telt hem niet
    options_snapshot, options_total = _resolve_selected_options(
        product,
        list(line.option_ids),
        price_category,
        account,
        keuzes=line.keuzes,
        regels=line.keuzes is not None,
    )
    with_text = line.has_custom_text and product.allows_custom_text
    pricing = _calculate_line_snapshot(
        price=price,
        options_total=options_total,
        custom_text_fee=tekst_toeslag(product, account) if with_text else Decimal("0.00"),
        options_snapshot=options_snapshot,
        quantity=line.quantity,
        vat_rate=product.vat_category.rate,
        display_incl_vat=price_category.display_incl_vat,
    )
    return pricing.total_price + pricing.total_tax


def basket_subtotal_incl(
    tenant: Tenant,
    lines: Sequence[BasketLine],
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
) -> Decimal:
    """Som incl. btw van de mand zoals de order hem zou rekenen; ``ValueError`` bij een vreemd product."""
    # audit: geen gebruikersactie - readonly berekening voor de actiecode-quote
    products = _mandproducten(tenant, [(line.product_id, line.quantity) for line in lines])
    if price_category is None:
        return Decimal("0")
    return sum(
        (_line_incl(products[line.product_id], line, price_category, account) for line in lines),
        Decimal("0"),
    )
