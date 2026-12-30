"""Sidebar counts service — badge numbers for the backoffice sidebar."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, TypedDict, cast

from django.core.cache import cache
from django.db.models import Count, Q

from orders.models import Invoice, Order

if TYPE_CHECKING:
    from core.models import Tenant


def _invoice_aandacht_q(today: date | None = None) -> Q:
    """Facturen die aandacht vragen: verstuurd en verlopen, of nog niet verstuurd.

    Gelijk aan de tabs "Verlopen" en "Niet verstuurd" van de factuurlijst; een
    creditfactuur is geld naar de klant en telt nooit mee.
    """
    vandaag = today or date.today()
    verlopen = Q(sent_at__isnull=False, is_credit_note=False, is_paid=False, due_date__lt=vandaag)
    niet_verstuurd = Q(sent_at__isnull=True, is_credit_note=False)
    return verlopen | niet_verstuurd


class SidebarCounts(TypedDict):
    orders_open: int
    admin_tasks: int
    cod_overdue: int
    pin_unconfirmed: int
    post_te_doen: int


# TTL-only cache per tenant; geen save-invalidatie (besloten 2026-06-12).
_CACHE_TTL_SECONDS = 60


def get_sidebar_counts(tenant: Tenant | None) -> SidebarCounts:
    """Return counts for sidebar badges.

    Args:
        tenant: Current tenant. Returns zeros if None.

    Returns:
        Dict with ``orders_open`` (orders needing bakery action),
        ``admin_tasks`` (facturen die aandacht vragen: verlopen of niet verstuurd) en
        ``cod_overdue`` (bestellingen die na hun dag nog op klaar staan -
        de voltooi-herinnering, gedeelde bron met de bestellijst-balk) en
        ``post_te_doen`` (post-bestellingen die nog verzonden moeten worden, de
        teller op de tab Post).

    Gecachet per tenant (key ``sidebar_counts:<tenant_id>``, TTL 60s,
    TTL-only zonder save-invalidatie - besloten 2026-06-12). De badges mogen
    daardoor maximaal ~60 seconden achterlopen; doorklikken tussen pagina's
    kost geen herberekening (warme cache = 0 queries, koud = 2).
    """
    if not tenant:
        return {
            "orders_open": 0,
            "admin_tasks": 0,
            "cod_overdue": 0,
            "pin_unconfirmed": 0,
            "post_te_doen": 0,
        }

    cache_key = f"sidebar_counts:{tenant.id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cast(SidebarCounts, cached)

    counts = _compute_sidebar_counts(tenant)
    cache.set(cache_key, counts, _CACHE_TTL_SECONDS)
    return counts


def _compute_sidebar_counts(tenant: Tenant) -> SidebarCounts:
    """Bereken de zijbalk-tellers vers (1 aggregate + 1 cod-query)."""
    from integrations.services.verzendstap import post_te_doen_q

    base_qs = Order.objects.for_tenant(tenant)

    # Eén aggregate voor de order-tellers. pin_unconfirmed filtert op de
    # payments-relatie (LEFT JOIN die orders met meerdere betalingen dupliceert);
    # daarom telt ELKE count met distinct=True.
    agg = base_qs.aggregate(
        orders_open=Count(
            "id",
            distinct=True,
            filter=Q(status__in=["processing", "ready_pickup", "ready_shipping"]),
        ),
        # Post die nog weg moet (tab Post); zelfde Q als de stap te_doen in de lijst.
        post_te_doen=Count("id", distinct=True, filter=post_te_doen_q()),
        # Pinbetalingen waarvan de aanbieder de uitkomst niet weet (lijst voor de eigenaar).
        # Telt betalingen, niet bestellingen; in dezelfde aggregate, dus geen extra query.
        pin_unconfirmed=Count(
            "payments__id",
            distinct=True,
            filter=Q(
                payments__method="pointofsale",
                payments__status="pending",
                payments__pos_needs_human_at__isnull=False,
            ),
        ),
    )

    # Facturenteller: alleen facturen die aandacht vragen (verlopen of niet
    # verstuurd), exact de tabs "Verlopen" en "Niet verstuurd" van de factuurlijst
    # (orders/views/invoice_list_api.py). Eerder telde dit bestellingen op rekening
    # mee via Order.invoice_status, die na betaling "" bleef: de teller liep alleen op.
    admin_tasks = Invoice.objects.filter(tenant=tenant).filter(_invoice_aandacht_q()).count()

    # cod_overdue houdt een eigen query: datumvenster-filter (effective_date via
    # Coalesce), gedeelde bron met de bestellijst-balk (geen drift).
    from orders.services.pickup_reminder import count_for_tenant

    cod_overdue = count_for_tenant(tenant)

    return {
        "orders_open": agg["orders_open"],
        "admin_tasks": admin_tasks,
        "cod_overdue": cod_overdue,
        "pin_unconfirmed": agg["pin_unconfirmed"],
        "post_te_doen": agg["post_te_doen"],
    }
