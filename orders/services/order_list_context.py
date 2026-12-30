"""Laad gedeelde bestellijstgegevens eenmaal voor de geselecteerde pagina."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Q, QuerySet
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from integrations.services.verzendstap import (
    heen_zending_prefetch,
    per_post_orders,
    verzend_payloads,
)
from orders.models import Order
from orders.services.herroeping import open_herroeping_annotatie
from orders.services.order_zoeken import filter_op_zoekterm
from orders.services.pickup_reminder import count_for_tenant, overdue_cod_orders
from orders.services.slot_display import SlotLookup, build_slot_lookup
from recurring_orders.services.overgeslagen import zet_overgeslagen

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class OrderListContext:
    shipping: dict[int, dict[str, Any] | None]
    split_positions: dict[int, tuple[int, int]]
    custom_text: dict[int, str]
    slot_lookup: SlotLookup
    slots_enabled: bool


def _split_positions(page: list[Order], tenant: Tenant) -> dict[int, tuple[int, int]]:
    parents = [order for order in page if order.is_split_parent]
    present = {order.pk for order in parents}
    missing = {
        order.split_parent_id
        for order in page
        if order.split_parent_id and order.split_parent_id not in present
    }
    if missing:
        parents += list(
            Order.objects.for_tenant(tenant)
            .filter(pk__in=missing)
            .prefetch_related("split_children")
        )
    positions = {}
    for parent in parents:
        siblings = sorted(
            (child for child in parent.split_children.all() if child.tenant_id == tenant.pk),
            key=lambda child: child.pk,
        )
        for index, child in enumerate(siblings, start=1):
            positions[child.pk] = (index, len(siblings))
    return positions


def _custom_text_summaries(page: list[Order]) -> dict[int, str]:
    summaries = {}
    for order in page:
        texts = [
            line.custom_text.strip()
            for line in order.lines.all()
            if line.custom_text and line.custom_text.strip()
        ]
        if texts:
            summaries[order.pk] = " · ".join(texts[:5])
    return summaries


def build_order_list_context(page: list[Order], *, tenant: Tenant) -> OrderListContext:
    """Vereist geladen regels, splitkinderen en schedule_link__schedule; schrijft niets.

    Ontbrekende splitouders kosten twee queries voor de hele pagina. Slots,
    verzendinstellingen en overgeslagen herhaaldagen behouden hun eigen bulkbudget.
    """
    if any(order.tenant_id != tenant.pk for order in page):
        raise ValueError("De bestellijst bevat een bestelling van een andere tenant.")
    shipping = verzend_payloads(page, tenant)
    positions = _split_positions(page, tenant)
    custom_text = _custom_text_summaries(page)
    slot_lookup = build_slot_lookup(tenant)
    schedules = [
        order.schedule_link.schedule
        for order in page
        if getattr(order, "schedule_link", None) is not None and order.schedule_link.schedule_id
    ]
    zet_overgeslagen(schedules, tenant)
    return OrderListContext(
        shipping, positions, custom_text, slot_lookup, tenant.time_slots_enabled
    )


@dataclass(frozen=True)
class OrderListPage:
    orders: list[Order]
    counts: dict[str, Any]
    total: int


def _action_orders(
    orders: QuerySet[Order],
    *,
    tenant: Tenant,
    action_filter: str,
    per_post_step: str,
) -> tuple[QuerySet[Order], dict[str, int] | None]:
    orders = orders.filter(tenant=tenant)
    if action_filter == "action_required":
        orders = (
            orders.filter(
                Q(status="ready_shipping")
                | Q(payments__status__in=["failed", "expired"])
                | Q(
                    payment_method="on_account",
                    status="completed",
                    invoice_status__in=["", "open", "overdue"],
                )
                & ~Q(invoice__is_paid=True)
            )
            .exclude(status="cancelled")
            .distinct()
        )
    elif action_filter == "cod_ready_overdue":
        orders = overdue_cod_orders(orders)
    elif action_filter == "per_post":
        return per_post_orders(orders, per_post_step)
    elif action_filter == "vandaag_afhalen":
        # Interne bestellingen gaan mee met de laadlijst, niet over de toonbank.
        orders = (
            orders.filter(fulfilment_type="pickup", pickup_date=timezone.localdate())
            .exclude(status="cancelled")
            .exclude(created_via="intern")
        )
    elif action_filter == "geschiedenis":
        # Alleen deze lijst vervangt de bestaande sortering; period/show_all blijven bij de caller.
        orders = (
            orders.annotate(_event_date=Coalesce("pickup_date", TruncDate("order_date")))
            .filter(_event_date__gte=timezone.localdate() - timedelta(days=7))
            .filter(status__in=["completed", "refunded"])
            .filter(Q(created_via="kassa") | Q(fulfilment_type="pickup", status="completed"))
            .order_by("-_event_date", "-order_date")
        )
    return orders, None


def _loaded_page(
    orders: QuerySet[Order],
    *,
    tenant: Tenant,
    limit: int,
    offset: int,
) -> list[Order]:
    return list(
        orders.annotate(herroeping_open=open_herroeping_annotatie(tenant))
        .select_related(
            "customer",
            "customer__price_category",
            "pickup_location",
            "schedule_link__schedule",
            "split_parent",
        )
        .prefetch_related(
            "lines__product__parent",
            "split_children",
            "payments__refunds",
            # openstaand saldo telt linkbetalingen van aanvullende facturen mee
            "invoice__aanvullingen__payments",
            heen_zending_prefetch(tenant),
        )[offset : offset + limit]
    )


def select_order_list_page(
    orders: QuerySet[Order],
    *,
    tenant: Tenant,
    action_filter: str,
    per_post_step: str,
    tab: str,
    search: str,
    limit: int,
    offset: int,
) -> OrderListPage:
    """Behoud de fasen: actiekeuze, basistellers, tab/zoeken, totaal, geladen pagina.

    De caller levert de gedeelde datum/status/sorteerquery. De tenant is verplicht
    en wordt opnieuw begrensd; geen writes of gewijzigde sortering na de actiekeuze.
    """
    orders, per_post_counts = _action_orders(
        orders,
        tenant=tenant,
        action_filter=action_filter,
        per_post_step=per_post_step,
    )
    counts = orders.aggregate(
        all=Count("id"),
        new=Count("id", filter=Q(status="pending")),
        remarks=Count("id", filter=~Q(notes="") & Q(notes__isnull=False)),
    )
    # Deze teller is tenantbreed, ook bij een beperkte periode of tab.
    counts["cod_ready_overdue"] = count_for_tenant(tenant)
    if per_post_counts is not None:
        counts["per_post"] = per_post_counts
    if tab == "new":
        orders = orders.filter(status="pending")
    elif tab == "remarks":
        orders = orders.exclude(notes="").exclude(notes__isnull=True)
    orders = filter_op_zoekterm(orders, search)
    total = orders.count()
    page = _loaded_page(orders, tenant=tenant, limit=limit, offset=offset)
    return OrderListPage(page, counts, total)
