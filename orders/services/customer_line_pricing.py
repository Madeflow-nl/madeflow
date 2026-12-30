"""Prijsplan voor klantwijzigingen: dezelfde bedragen bij offerte en opslag."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from accounts.models import CustomerAccount
from accounts.utils import account_for_customer
from orders.models import Order, OrderLine
from orders.services.kleine_bestelling import toeslag_prijs_excl
from orders.services.order_create import _calculate_line_prices
from orders.services.order_vat import resolve_order_line_rate
from orders.services.vat_mode import lines_include_vat
from pricing.services import resolve_price, resolve_price_for_account
from pricing.utils import price_excl_to_incl
from pricing.vat import compute_totals
from products.models import PriceCategory, Product
from products.services.verzendproduct import TOESLAG_SOORT


def _line_totals(
    line: OrderLine | None, price: Decimal, qty: int, rate: Decimal, display_incl: bool
) -> tuple[Decimal, Decimal]:
    if line is not None and display_incl:
        # De volledige afgesproken incl-prijs bevat ook opties en teksttoeslag.
        # Terugrekenen via de afgeronde excl-unitprijs kan een cent verliezen.
        amount = (
            (line.total_price + (line.total_tax or Decimal("0"))) * qty / line.quantity
        ).quantize(Decimal("0.01"))
        total_price, total_tax, _ = compute_totals([(amount, rate)], prices_include_vat=True)
    else:
        _, total_price, total_tax = _calculate_line_prices(price, qty, rate, display_incl)
    return total_price, total_tax


def _nieuwe_prijs(
    product: Product,
    category: PriceCategory,
    account: CustomerAccount | None,
    korting_account: CustomerAccount | None,
) -> Decimal:
    """Excl-prijs van een product dat nieuw op de bestelling komt (fail-closed).

    De toeslag kleine bestelling kost het accountbedrag, nooit een klantprijs of korting:
    die leest de instelling van het echte *account*. Al het andere rekent met
    *korting_account* (``None`` als de accountkorting bij plaatsen niet gold); een
    verzendproduct de prijs zoals ``create_order`` hem rekent.
    """
    resolved: Decimal | None
    if product.is_shipping_fee and product.shipping_kind == TOESLAG_SOORT:
        resolved = toeslag_prijs_excl(product, account)
    elif product.is_shipping_fee:
        # Verzendregel die terugkomt (post onder de gratis-drempel): prijs zoals bij
        # plaatsen (``_get_product_price``: eigen prijs, verzendkorting alleen met toggle).
        from django.core.exceptions import ValidationError

        from orders.services.order_line_pricing import _get_product_price

        try:
            resolved = _get_product_price(product, category, korting_account)
        except ValidationError:
            resolved = None
    else:
        resolved = resolve_price_for_account(product, category, korting_account)
    if resolved is None:
        raise ValueError("Dit product heeft geen prijs voor deze klant.")
    return resolved


def _account_voor_nieuwe_regels(
    order: Order,
    account: CustomerAccount | None,
    current: list[OrderLine],
    category: PriceCategory | None,
) -> CustomerAccount | None:
    """Het account voor de korting op nieuwe regels: alleen als die bij plaatsen gold.

    Een klant met accountkorting kan ook als gast bestellen en de gewone prijs
    betalen; die bestelling hangt aan hetzelfde klantrecord. Wijzigt ze hem later
    ingelogd, dan krijgt een nieuw product anders alsnog de korting (Wilma,
    26 nov 2026: een extra Zondagsbrood op een betaalde bestelling kostte EUR 0).

    Sinds 26 nov 2026 legt ``create_order`` het vast in
    ``Order.accountkorting_bij_plaatsen``. Voor een oudere bestelling (leeg veld)
    lezen we het af aan de bestaande regels: lijkt hun stukprijs meer op de
    groepsprijs dan op de gekorte prijs, dan telt het account niet mee. Alleen
    kale regels tellen: geen cadeau, verzending, optie, teksttoeslag of
    nulprijs (recept), want die wijken om een andere reden af. Geen regel om te
    vergelijken of een gelijke stand: het account blijft gelden (oud gedrag).
    """
    korting = getattr(account, "discount_percentage", None) or Decimal("0")
    if account is None or korting <= 0:
        return account
    vastgelegd = getattr(order, "accountkorting_bij_plaatsen", None)
    if vastgelegd is not None:
        return account if vastgelegd else None
    if category is None:
        return account
    from gifts.services.order_policy import gift_line_ids

    cadeau = gift_line_ids(order)
    factor = 1 - korting / Decimal("100")
    met = zonder = 0
    for line in current:
        product = line.product
        if (
            product is None
            or line.pk in cadeau
            or product.is_shipping_fee
            or line.selected_options
            or (line.custom_text_fee or 0) > 0
            or line.unit_price <= 0
        ):
            continue
        basis = resolve_price(product, category)
        if not basis or basis <= 0:
            continue
        verhouding = line.unit_price / basis
        afstand_met, afstand_zonder = abs(verhouding - factor), abs(verhouding - 1)
        if afstand_met < afstand_zonder:
            met += 1
        elif afstand_zonder < afstand_met:
            zonder += 1
    return None if zonder > met else account


def account_voor_bestelling(
    order: Order, account: CustomerAccount | None
) -> CustomerAccount | None:
    """Het account waarmee nieuwe producten op *order* geprijsd worden (zie hierboven).

    Voor de productkiezer van het wijzigscherm, zodat die dezelfde prijs toont als
    ``price_customer_lines`` straks rekent.
    """
    category = getattr(order.customer, "price_category", None)
    if category is None:
        category = PriceCategory.objects.for_tenant(order.tenant).filter(is_default=True).first()
    current = list(order.lines.select_related("product"))
    return _account_voor_nieuwe_regels(order, account, current, category)


def price_customer_lines(order: Order, new_lines: list[tuple[int, int]]) -> dict[str, Any]:
    """Maak een JSON-bewaarbaar prijsplan op basis van snapshots en actuele nieuwe producten."""
    if len(dict(new_lines)) != len(new_lines) or any(qty < 1 for _, qty in new_lines):
        raise ValueError("Kies ieder product eenmaal met een positief aantal.")
    current = list(order.lines.select_related("product__vat_category"))
    by_product = {line.product_id: line for line in current}
    if len(by_product) != len(current):
        raise ValueError("Deze bestelling heeft productvarianten die de bakker moet wijzigen.")
    display_incl = lines_include_vat(order, current)
    category = getattr(order.customer, "price_category", None)
    if category is None:
        category = PriceCategory.objects.for_tenant(order.tenant).filter(is_default=True).first()
    # Het echte account voor de toeslag kleine bestelling (zoals normaliseer_klantregels);
    # de korting alleen als die bij plaatsen gold.
    account = account_for_customer(order.customer) if order.customer else None
    korting_account = _account_voor_nieuwe_regels(order, account, current, category)
    products = (
        Product.objects.for_tenant(order.tenant)
        .select_related("vat_category")
        .in_bulk([pk for pk, _ in new_lines if pk not in by_product])
    )
    plan = []
    vat_lines = []
    for product_id, qty in new_lines:
        line = by_product.get(product_id)
        if line is not None:
            price, rate, unit_incl = (
                line.unit_price,
                resolve_order_line_rate(line),
                line.unit_price_incl,
            )
        else:
            product = products.get(product_id)
            if product is None or category is None:
                raise ValueError("Product of prijscategorie ontbreekt voor deze bakkerij.")
            price = _nieuwe_prijs(product, category, account, korting_account)
            rate = product.vat_category.rate if product.vat_category else Decimal("0")
            unit_incl = price_excl_to_incl(price, rate) if display_incl else None
        total_price, total_tax = _line_totals(line, price, qty, rate, display_incl)
        plan.append(
            {
                "product_id": product_id,
                "quantity": qty,
                "unit_price": str(price),
                "unit_price_incl": str(unit_incl) if unit_incl is not None else None,
                "total_price": str(total_price),
                "total_tax": str(total_tax),
                "tax_rate": str(rate),
            }
        )
        vat_lines.append((total_price + total_tax if display_incl else total_price, rate))
    _, _, total = compute_totals(vat_lines, prices_include_vat=display_incl)
    return {"lines": plan, "total": str(total)}
