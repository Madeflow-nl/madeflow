"""Orderregelschrijver met dezelfde prijsberekening als een serverquote."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from accounts.models import CustomerAccount
from orders.models import Order, OrderLine
from orders.models.language_snapshot import SNAPSHOT_RECORDED, TextSnapshotError
from orders.services.order_line_pricing import LinePricing, _price_product_line, price_gift_unit
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from orders.services.order_create import OrderLineInput


def _create_order_line(
    order: Order,
    product: Product,
    quantity: int,
    price_category: PriceCategory,
    selected_option_ids: list[int] | None = None,
    custom_text: str | None = None,
    account: CustomerAccount | None = None,
    shown_options: Mapping[int, Any] | None = None,
    keuzes: list[tuple[int, int]] | None = None,
    keuzes_regels: bool = False,
) -> OrderLine:
    """Create a single order line with VAT calculation and optional options.

    `custom_text` (tekst-op-product): fee wordt gesnapshot op de OrderLine
    en meegerekend in unit_price/total_price/total_tax. Apart veld
    `custom_text_fee` op OrderLine houdt het fee-bedrag zichtbaar voor
    pakbon/CSV (transparantie); de daadwerkelijke som zit ook in
    total_price zodat recalculate_totals zonder extra logica klopt.
    """
    priced = _price_product_line(
        product,
        quantity,
        price_category,
        selected_option_ids,
        custom_text,
        account,
        keuzes=keuzes,
        keuzes_regels=keuzes_regels and keuzes is not None,
    )
    return _write_priced_line(
        order, product, quantity, priced, custom_text, shown_options, account=account
    )


def create_gift_order_line(
    order: Order, product: Product, price_category: PriceCategory, quantity: int = 1
) -> OrderLine:
    """Schrijf de cadeauregel (standaard één stuk) met dezelfde prijsfunctie als de quote."""
    return _write_priced_line(
        order, product, quantity, price_gift_unit(product, price_category, quantity), None
    )


def _text_snapshot(
    order: Order,
    product: Product,
    priced: LinePricing,
    shown_options: Mapping[int, Any] | None,
) -> dict[str, Any]:
    """Getoonde namen in de ordertaal via de ene maker (COMMIT_48/50); schrijft niets.

    Dezelfde opties als de prijs (``priced.selected_options``), in die volgorde. Met
    ``shown_options`` moet de getoonde versie nog kloppen, anders ``shown_text_changed``.
    """
    from orders.services.line_text_snapshot import build_line_text_snapshot
    from products.services.keuzes import keuzes_op_ids

    ids = [int(option["id"]) for option in priced.selected_options]
    by_id = {o.pk: o for o in keuzes_op_ids(order.tenant, product, ids, alleen_actief=False)}
    return build_line_text_snapshot(
        tenant=order.tenant,
        order_language=order.language,
        product=product,
        options=[by_id[pk] for pk in ids],
        shown_options=shown_options,
    )


def _write_priced_line(
    order: Order,
    product: Product,
    quantity: int,
    priced: LinePricing,
    custom_text: str | None,
    shown_options: Mapping[int, Any] | None = None,
    *,
    account: CustomerAccount | None = None,
) -> OrderLine:
    from orders.services.custom_text_pricing import apply_custom_text

    # Binnen dezelfde transactie als de bedragen; een afwijking rolt de hele order terug.
    snapshot = _text_snapshot(order, product, priced, shown_options)
    line = OrderLine.objects.create(
        order=order,
        product=product,
        quantity=quantity,
        unit_price=priced.unit_price,
        unit_price_incl=priced.unit_price_incl,
        total_price=priced.total_price,
        total_tax=priced.total_tax,
        tax_rate=priced.tax_rate,
        selected_options=priced.selected_options,
        custom_text_fee_incl=priced.custom_text_fee_incl,
        text_snapshot=snapshot,
        text_snapshot_status=SNAPSHOT_RECORDED,
    )
    # Apply custom_text snapshot via dedicated service (ADR-0002 Regel 2
    # fail-closed vangnet). Persisteer in tweede save -- houdt _create_order_line
    # zelf vrij van textuele business-rule-checks.
    apply_custom_text(line, product, custom_text, account=account)
    line.save(update_fields=["custom_text", "custom_text_fee"])
    if order.tenant.gift_vouchers_enabled:
        # Vangnet cadeaubon (docs/features/kassa-cadeaubon.md): geen bon met btw of korting.
        from vouchers.services.sale_guard import check_voucher_line

        check_voucher_line(line)
    return line


def _create_order_lines(
    order: Order,
    lines: list[OrderLineInput],
    products: dict[int, Product],
    price_category: PriceCategory,
    account: CustomerAccount | None,
    actor: AbstractBaseUser | AnonymousUser | None,
) -> None:
    """Maak alle OrderLines: een vrije regel via de gedeelde fail-closed service."""
    from orders.services.free_line import create_free_line

    for index, line in enumerate(lines):
        if line.product_id is None:
            create_free_line(order, line, actor=actor)
            continue
        try:
            _create_order_line(
                order,
                products[line.product_id],
                line.quantity,
                price_category,
                line.selected_option_ids,
                custom_text=line.custom_text,
                account=account,
                shown_options=line.shown_options,
                keuzes=line.keuzes,
                keuzes_regels=line.keuzes_regels,
            )
        except TextSnapshotError as exc:
            if exc.code != "shown_text_changed":
                raise
            from orders.services.checkout_content_version import ShownTextChanged

            # Tekst veranderde tussen controle en schrijven: hele order terug, opnieuw tonen.
            raise ShownTextChanged([index]) from exc


def _update_order_totals(order: Order) -> None:
    """Calculate and update order totals from lines."""
    order.recalculate_totals()
