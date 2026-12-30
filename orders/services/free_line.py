"""Gedeelde service voor een vrije regel (los bedrag zonder catalogusproduct).

WAARHEIDS-CONTRACT: het BTW-TARIEF komt ALTIJD server-side (uit een tenant-eigen
FreeLinePreset of een tenant-eigen VatCategory) - nooit een client-tarief. Het
BEDRAG is wel client-supplied (de bewuste doorbraak); daarom: ondergrens > 0,
optioneel plafond (kassa), en een log_activity-audit op elke vrije verkoop.
Prijs/BTW lopen via hetzelfde rekenpad als producten (`_calculate_line_prices`)
zodat order-totaal == factuurtotaal.

Eén service, twee buitendeuren: de kassa-serializer (COMMIT_6) en de backoffice-
form (COMMIT_8) voeden hem. Dit is de fail-closed onderlaag (ADR-0002 Regel 2).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from orders.models import FreeLinePreset, OrderLine
from pricing.utils import incl_to_excl, price_excl_to_incl
from products.models import VatCategory

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import Order
    from orders.services.order_create import OrderLineInput


@dataclass(frozen=True)
class FreeLineFields:
    """De gevalideerde, server-bepaalde velden voor een vrije OrderLine."""

    unit_price: Decimal
    unit_price_incl: Decimal | None
    total_price: Decimal
    total_tax: Decimal
    tax_rate: Decimal
    line_description: str
    ledger_category: str | None


def _resolve_rate_and_ledger(
    tenant: Tenant, preset_id: int | None, vat_category_id: int | None
) -> tuple[Decimal, str | None, str]:
    """Tarief + grootboek + label uit een preset OF een 'Overig'-VatCategory.

    Fail-closed: een onbekende/inactieve preset of een VatCategory die niet van
    deze tenant is, wordt hard geweigerd (nooit een stille 0%/vreemd tarief).
    """
    if preset_id is not None:
        try:
            preset = FreeLinePreset.objects.for_tenant(tenant).active().get(pk=preset_id)
        except FreeLinePreset.DoesNotExist:
            raise ValueError("Onbekende of inactieve vrije-verkoop preset.") from None
        return preset.vat_category.rate, preset.ledger_category, preset.name

    if vat_category_id is not None:
        try:
            vat = VatCategory.objects.for_tenant(tenant).get(pk=vat_category_id)
        except VatCategory.DoesNotExist:
            raise ValueError("Onbekende BTW-categorie voor deze tenant.") from None
        # 'Overig' zonder preset: geen grootboek-snapshot -> read-side valt terug op de default.
        return vat.rate, None, f"Diversen {vat.rate * 100:.0f}%"

    raise ValueError("Een vrije regel vereist een preset of een BTW-categorie.")


def resolve_free_line(
    *,
    tenant: Tenant,
    free_amount: Decimal | None,
    incl_vat: bool,
    quantity: int = 1,
    preset_id: int | None = None,
    vat_category_id: int | None = None,
    description: str = "",
    amount_cap: Decimal | None = None,
) -> FreeLineFields:
    """Valideer een vrije regel en bereken de OrderLine-velden (geen DB-schrijf).

    `free_amount` is het bedrag PER STUK; `quantity` (>= 1) maakt bv. 4x EUR 2,50.
    Fail-closed: bedrag <= 0 of (bij een meegegeven plafond) bedrag-per-stuk > plafond
    wordt geweigerd; het tarief/grootboek komen server-side via `_resolve_rate_and_ledger`.
    Prijs/BTW via `_calculate_line_prices` (HERGEBRUIK) zodat order-totaal == factuur.
    """
    if free_amount is None or not free_amount.is_finite() or free_amount <= 0:
        raise ValueError("Bedrag moet een positief eindig getal zijn.")
    if type(quantity) is not int or quantity < 1:
        raise ValueError("Aantal moet een positief geheel getal zijn.")
    if amount_cap is not None and free_amount > amount_cap:
        raise ValueError(f"Bedrag boven het toegestane maximum van € {amount_cap:.2f}.")

    vat_rate, ledger_category, label = _resolve_rate_and_ledger(tenant, preset_id, vat_category_id)

    # Hergebruik het product-rekenpad: incl-invoer eerst naar excl (canon, 6-dec).
    from orders.services.order_create import _calculate_line_prices

    price_excl = incl_to_excl(free_amount, vat_rate) if incl_vat else free_amount
    unit_price, total_price, total_tax = _calculate_line_prices(
        price=price_excl, quantity=quantity, vat_rate=vat_rate, display_incl_vat=incl_vat
    )
    unit_price_incl = price_excl_to_incl(price_excl, vat_rate) if incl_vat else None

    return FreeLineFields(
        unit_price=unit_price,
        unit_price_incl=unit_price_incl,
        total_price=total_price,
        total_tax=total_tax,
        tax_rate=vat_rate,
        line_description=description.strip() or label,
        ledger_category=ledger_category,
    )


def create_free_line(
    order: Order,
    line_input: OrderLineInput,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> OrderLine:
    """Maak een product-loze OrderLine voor een vrije verkoop + audit.

    De server-bepaalde velden komen uit `resolve_free_line`; elke vrije verkoop
    krijgt een `log_activity`-audit (de controle op misbruik van het vrije bedrag).
    """
    from core.services.activity_log import log_activity

    fields = resolve_free_line(
        tenant=order.tenant,
        free_amount=line_input.free_amount,
        incl_vat=line_input.incl_vat,
        quantity=line_input.quantity,
        preset_id=line_input.preset_id,
        vat_category_id=line_input.vat_category_id,
        description=line_input.description,
        amount_cap=line_input.amount_cap,
    )
    from orders.models.language_snapshot import LITERAL_FREE_LINE, SNAPSHOT_LITERAL

    line = OrderLine.objects.create(
        order=order,
        product=None,
        quantity=line_input.quantity,
        unit_price=fields.unit_price,
        unit_price_incl=fields.unit_price_incl,
        total_price=fields.total_price,
        total_tax=fields.total_tax,
        tax_rate=fields.tax_rate,
        line_description=fields.line_description,
        ledger_category=fields.ledger_category,
        # Vrije omschrijving blijft letterlijk; geen productbron, nooit vertaald (COMMIT_54).
        text_snapshot=dict(LITERAL_FREE_LINE),
        text_snapshot_status=SNAPSHOT_LITERAL,
    )
    if order.tenant.gift_vouchers_enabled:
        # Vangnet cadeaubon (docs/features/kassa-cadeaubon.md): geen bon met btw of korting.
        from vouchers.services.sale_guard import check_voucher_line

        check_voucher_line(line)
    amount_key = "amount_incl" if line_input.incl_vat else "amount_excl"
    log_activity(
        tenant=order.tenant,
        actor=actor,
        action="free_line_sold",
        target_type="order",
        target_id=order.id,
        target_label=fields.line_description,
        changes={
            amount_key: str(line_input.free_amount),
            "quantity": str(line_input.quantity),
            "tax_rate": str(fields.tax_rate),
            "ledger_category": fields.ledger_category or "",
        },
    )
    return line
