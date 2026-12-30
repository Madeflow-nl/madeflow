"""Pakbonnen in bulk opbouwen en de orders van een dag selecteren.

Verhuisd uit ``orders/views/pdf_views.py`` zodat de batch-pakbon zonder HTTP
te bouwen is (print-agent, cron). De view houdt alleen form, messages en de
response. Leest alleen; schrijft niets.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Q, QuerySet
from django.db.models.functions import Coalesce

from branding.services_packbon import get_packbon_sort_settings
from core.logging import get_logger
from orders.models import Order, OrderLine
from orders.packing_slip_context import build_packing_slip_context
from orders.services.packing_slip_sort import get_sort_label, sort_packing_slip_lines
from orders.utils import get_pakbon_number

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.models import Tenant

logger = get_logger(__name__)

# Statussen waarvoor nooit een pakbon wordt gedrukt. "pending" (wacht op
# betaling) hoort erbij: de orderlijst verbergt die standaard (koude blik 18
# sep 2026, akkoord), dus de automatische ronde spiegelt de lijst.
PAKBON_UITGESLOTEN_STATUSSEN: tuple[str, ...] = ("pending", "cancelled", "refunded", "failed")


def apply_sort_settings(
    lines: list[OrderLine], sort_settings: dict[str, Any]
) -> tuple[list[OrderLine], str]:
    """Sorteer regels en bepaal het footer-label, fail-closed naar sku/asc.

    BrandKit kan via Django shell of een buggy migratie corrupt raken (bv.
    ``packbon_sort_strategy="bogus"``). De Form-buitendeur (PrintForm) dekt geldige
    invoer; ``sort_packing_slip_lines`` faalt gesloten met ``ValueError``. Een
    pakbon mag daar niet op 500'en: fallback naar de default-sortering met een
    warning-log (ADR-0002 regel 2).
    """
    try:
        strategy = sort_settings["strategy"]
        direction = sort_settings["direction"]
        sorted_lines = sort_packing_slip_lines(lines, strategy, direction)
        label = get_sort_label(strategy, direction) if sort_settings["show_sort_info"] else ""
    except ValueError as exc:
        logger.warning(
            f"Invalid pakbon sort settings {sort_settings!r}, falling back to sku/asc: {exc}"
        )
        sorted_lines = sort_packing_slip_lines(lines, "sku", "asc")
        label = get_sort_label("sku", "asc") if sort_settings.get("show_sort_info", True) else ""
    return sorted_lines, label


def _overslaan_reden(order: Order) -> str | None:
    """Geef de reden waarom een order geen pakbon krijgt, of ``None``."""
    nummer = order.order_number or order.id
    if not order.fulfilment_date:
        return f"Order #{nummer} (missing date)"
    if not order.customer:
        return f"Order #{nummer} (missing customer)"
    if order.is_split_parent:
        return f"Order #{nummer} (split parent, use child orders)"
    return None


def _pakbon_context(order: Order, sort_settings: dict[str, Any]) -> dict[str, Any]:
    """Bouw de pakbon-context van een order op de al geprefetchte regels."""
    order_lines, sort_label = apply_sort_settings(list(order.lines.all()), sort_settings)

    total_quantity = 0
    total_amount_incl_vat = Decimal("0.00")
    for line in order_lines:
        total_quantity += line.quantity or 0
        line_total_excl = line.total_price or Decimal("0.00")
        line_tax = line.total_tax or Decimal("0.00")
        total_amount_incl_vat += line_total_excl + line_tax

    return build_packing_slip_context(
        order=order,
        order_lines=order_lines,
        pakbon_number=get_pakbon_number(order),
        pickup_date=order.fulfilment_date,
        notes=order.notes or "",
        total_quantity=total_quantity,
        total_amount=total_amount_incl_vat,
        sort_label=sort_label,
    )


def verzamel_pakbonnen(
    tenant: Tenant, orders: Iterable[Order]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Bouw per order een pakbon-context; geef ook de overgeslagen orders terug.

    Contract: ``orders`` is al tenant-gescoopt en geprefetcht met
    ``prefetch_related("lines__product")``; de regels worden via
    ``order.lines.all()`` uit die prefetch gelezen (geen query per order). De
    sort-instellingen van ``tenant`` worden een keer gelezen. Overgeslagen:
    geen fulfilment-datum, geen klant, split-parent (tekst ongewijzigd t.o.v.
    de oude view). Volgorde van ``orders`` blijft behouden.
    """
    sort_settings = get_packbon_sort_settings(tenant)
    packing_slips: list[dict[str, Any]] = []
    skipped: list[str] = []
    for order in orders:
        reden = _overslaan_reden(order)
        if reden is not None:
            skipped.append(reden)
            continue
        packing_slips.append(_pakbon_context(order, sort_settings))
    return packing_slips, skipped


def pakbon_orders_voor_dag(tenant: Tenant | None, datum: date) -> QuerySet[Order]:
    """Selecteer de orders die op ``datum`` een pakbon nodig hebben.

    Contract: afhaalorders met ``pickup_date`` en bezorgorders met
    ``delivery_date`` op ``datum``; toonbank valt buiten de selectie. Statussen
    in ``PAKBON_UITGESLOTEN_STATUSSEN`` (ook wacht op betaling) en split-parents vallen af (een order
    heeft altijd een klant: het veld is verplicht). Volgorde: effective_date, klantnaam, id. Geprefetcht voor
    ``verzamel_pakbonnen``. Fail-closed: ``tenant=None`` geeft een lege queryset.
    """
    if tenant is None:
        return Order.objects.none()
    op_de_dag = Q(fulfilment_type="delivery", delivery_date=datum) | Q(
        fulfilment_type="pickup", pickup_date=datum
    )
    orders: QuerySet[Order] = (
        Order.objects.for_tenant(tenant)
        .filter(op_de_dag, is_split_parent=False)
        .exclude(status__in=PAKBON_UITGESLOTEN_STATUSSEN)
        .select_related("tenant", "customer", "pickup_location")
        .prefetch_related("lines__product")
        .annotate(effective_date=Coalesce("pickup_date", "delivery_date"))
        .order_by("effective_date", "customer__name", "id")
    )
    return orders
