"""Correctie- en herbereken-logica voor dagomzet (annulering/refund).

Verhuisd uit ``daily_revenue.py`` (ADR-0007: dat bestand stond boven de
400-regel-guidance). Pure verhuizing, geen gedragswijziging. De aggregatie-kern
(``_aggregate_revenue``, ``_format_breakdowns``) blijft in ``daily_revenue.py``
en wordt hier geimporteerd (eenrichtings-import, geen cykel).
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Sum
from django.utils import timezone

from orders.models import DailyRevenue, Order, OrderLine
from orders.services.daily_revenue import (
    _aggregate_revenue,
    _format_breakdowns,
    format_ledger_vat_breakdown,
    lines_excl_total,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

_ZERO = Decimal("0.00")


def handle_order_cancellation_for_daily_revenue(
    order: Order, *, deleting_order: bool = False
) -> DailyRevenue | None:
    """Afhandeling bij annulering/refund van een order die in een dagomzet zit.

    Scenario 1: dagomzet nog NIET gesyncet -> herbereken dagomzet
    Scenario 2: dagomzet WEL gesyncet -> maak correctie-DailyRevenue
    Returns: correctie-record als scenario 2, anders None
    """
    from orders.services.accounting_entries import HOLD_FIXED, HOLD_FREE, hold_daily_revenue

    linked = order.daily_revenue
    if linked is None:
        return None

    with hold_daily_revenue(linked.pk, linked.tenant_id) as hold:
        dr = hold.row
        if dr is None or not _still_linked(order, dr):
            # Onder het slot opnieuw gelezen: een gelijktijdige annulering was eerder.
            return None
        order.daily_revenue = dr
        if deleting_order and hold.state != HOLD_FREE:
            raise ValueError("De dagomzet ligt vast of de overdracht is al begonnen.")
        if hold.state == HOLD_FIXED:
            # Scenario 2: ligt vast (geboekt, of er is een verzendpoging): correctie-record
            correction = _create_daily_revenue_correction(order)
            logger.info(
                "Correctie-dagomzet aangemaakt voor order %s: %s",
                order.pk,
                correction,
            )
            return correction
        # Scenario 1: nog niet gesyncet, herbereken
        _recalculate_daily_revenue(dr, order)
        if not deleting_order:
            logger.info("Dagomzet %s herberekend na annulering order %s", dr, order.pk)
        return None


def _still_linked(order: Order, daily_revenue: DailyRevenue) -> bool:
    """Hangt de bestelling op dit moment (in de database) nog aan deze dagomzet?"""
    # tenant-unscoped: één bestelling op pk, al tenant-gebonden bij de aanroeper
    linked = Order.objects.filter(pk=order.pk).values_list("daily_revenue_id", flat=True).first()
    return bool(linked == daily_revenue.pk)


def _recalculate_daily_revenue(daily_revenue: DailyRevenue, excluded_order: Order) -> None:
    """Herbereken dagomzet zonder de uitgesloten order. Voor scenario 1."""
    # Ontkoppel de order
    excluded_order.daily_revenue = None
    excluded_order.save(update_fields=["daily_revenue"])

    # Resterende orders
    remaining_orders = list(
        # tenant-unscoped: gescoopt via tenant-gebonden DailyRevenue-FK
        Order.objects.filter(daily_revenue=daily_revenue).select_related("pickup_location")
    )

    if not remaining_orders:
        # Geen orders meer: verwijder het DailyRevenue record
        daily_revenue.delete()
        return

    # Herbereken aggregaties
    order_ids = [o.pk for o in remaining_orders]
    lines = list(
        OrderLine.objects.filter(order_id__in=order_ids)
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )

    total_excl, total_vat, total_incl, category_agg, base_by_rate, amount_by_rate, payment_split = (
        _aggregate_revenue(remaining_orders, lines)
    )
    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split
    )

    daily_revenue.order_count = len(remaining_orders)
    daily_revenue.total_excl_vat = total_excl
    daily_revenue.lines_excl_vat = lines_excl_total(lines)
    daily_revenue.incl_grondslag_betaald = True  # hele record opnieuw berekend
    daily_revenue.total_vat = total_vat
    daily_revenue.total_incl_vat = total_incl
    daily_revenue.category_breakdown = category_breakdown
    daily_revenue.vat_breakdown = vat_breakdown
    daily_revenue.payment_breakdown = payment_breakdown
    daily_revenue.ledger_vat_breakdown = format_ledger_vat_breakdown(
        category_agg, base_by_rate, amount_by_rate
    )
    daily_revenue.save()


def _correction_status(parent: DailyRevenue) -> str:
    """Een correctie volgt haar dag: boekt de bakker die zelf, dan ook de correctie (6f, 3a).

    Zo komt een late verkoop of terugbetaling op een dag "zelf boeken" op dezelfde lijst, in
    plaats van stil te verdwijnen of naar een later pakket te gaan.
    """
    return "self_booked" if parent.accounting_sync_status == "self_booked" else "pending"


def _create_daily_revenue_correction(order: Order) -> DailyRevenue:
    """Maak correctie-DailyRevenue met negatieve bedragen. Voor scenario 2."""
    dr = order.daily_revenue
    assert dr is not None  # noqa: S101

    lines = list(
        OrderLine.objects.filter(order=order)
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )

    # Spiegel de rekenwijze van de geboekte dagomzet: een boeking van vóór
    # PLAN_DAGOMZET_CENT telde de regelsom; dan draait de correctie precies dat terug.
    total_excl, total_vat, total_incl, category_agg, base_by_rate, amount_by_rate, payment_split = (
        _aggregate_revenue([order], lines, incl_grondslag_betaald=dr.incl_grondslag_betaald)
    )
    # Correctie = negatieve boeking.
    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split, sign=Decimal("-1")
    )

    correction = DailyRevenue.objects.create(
        tenant=dr.tenant,
        date=dr.date,
        location=dr.location,
        is_correction=True,
        booking_date=timezone.localdate(),
        correction_order=order,
        order_count=0,
        total_excl_vat=-total_excl,
        lines_excl_vat=-lines_excl_total(lines),
        incl_grondslag_betaald=dr.incl_grondslag_betaald,
        total_vat=-total_vat,
        total_incl_vat=-total_incl,
        category_breakdown=category_breakdown,
        vat_breakdown=vat_breakdown,
        payment_breakdown=payment_breakdown,
        ledger_vat_breakdown=format_ledger_vat_breakdown(
            category_agg, base_by_rate, amount_by_rate, sign=Decimal("-1")
        ),
        accounting_sync_status=_correction_status(dr),
    )

    # Ontkoppel de order van de originele dagomzet
    order.daily_revenue = None
    order.save(update_fields=["daily_revenue"])

    return correction


# --- Vastloper-vangnet: na-komende order op een bestaande dag ---


def _write_daily_revenue_from_orders(daily_revenue: DailyRevenue, orders: list[Order]) -> None:
    """Herbereken en sla totalen + breakdowns van een dagomzet op uit een orderlijst."""
    lines = list(
        OrderLine.objects.filter(order_id__in=[o.pk for o in orders])
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )
    total_excl, total_vat, total_incl, category_agg, base_by_rate, amount_by_rate, payment_split = (
        _aggregate_revenue(orders, lines)
    )
    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split
    )
    daily_revenue.order_count = len(orders)
    daily_revenue.total_excl_vat = total_excl
    daily_revenue.lines_excl_vat = lines_excl_total(lines)
    daily_revenue.incl_grondslag_betaald = True  # hele record opnieuw berekend
    daily_revenue.total_vat = total_vat
    daily_revenue.total_incl_vat = total_incl
    daily_revenue.category_breakdown = category_breakdown
    daily_revenue.vat_breakdown = vat_breakdown
    daily_revenue.payment_breakdown = payment_breakdown
    daily_revenue.ledger_vat_breakdown = format_ledger_vat_breakdown(
        category_agg, base_by_rate, amount_by_rate
    )
    daily_revenue.save()


def merge_orders_into_daily_revenue(
    daily_revenue: DailyRevenue, new_orders: list[Order]
) -> DailyRevenue:
    """Voeg na-komende orders toe aan een nog-niet-geboekte dagomzet en herbereken.

    Pad 'pending/failed' van het vastloper-vangnet: de DR is nog niet (succesvol)
    gepusht, dus de na-komende order mag er gewoon bij en de nachtcron pusht de
    bijgewerkte totalen.
    """
    new_ids = [o.pk for o in new_orders]
    # tenant-unscoped: ids uit tenant-gescoopte orders
    Order.objects.filter(pk__in=new_ids).update(daily_revenue=daily_revenue)
    linked = list(
        # tenant-unscoped: gescoopt via tenant-gebonden DailyRevenue-FK
        Order.objects.filter(daily_revenue=daily_revenue).select_related("pickup_location")
    )
    _write_daily_revenue_from_orders(daily_revenue, linked)
    return daily_revenue


def create_daily_revenue_plus_correction(
    daily_revenue: DailyRevenue, orders: list[Order]
) -> DailyRevenue:
    """Plus-correctie voor na-komende orders op een al-geboekte dag (spiegel van de min).

    Pad 'synced/failed_permanent': de originele DR is onaantastbaar, dus de
    na-komende omzet komt als aparte positieve correctie-DR (is_correction=True,
    default sign = positief, status pending -> nachtcron pusht). De orders worden
    aan het correctie-record gekoppeld zodat ze niet opnieuw geselecteerd worden.
    """
    order_ids = [o.pk for o in orders]
    lines = list(
        OrderLine.objects.filter(order_id__in=order_ids)
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )
    total_excl, total_vat, total_incl, category_agg, base_by_rate, amount_by_rate, payment_split = (
        _aggregate_revenue(orders, lines)
    )
    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split
    )

    correction = DailyRevenue.objects.create(
        tenant=daily_revenue.tenant,
        date=daily_revenue.date,
        location=daily_revenue.location,
        is_correction=True,
        booking_date=timezone.localdate(),
        order_count=len(orders),
        total_excl_vat=total_excl,
        lines_excl_vat=lines_excl_total(lines),
        total_vat=total_vat,
        total_incl_vat=total_incl,
        category_breakdown=category_breakdown,
        vat_breakdown=vat_breakdown,
        payment_breakdown=payment_breakdown,
        ledger_vat_breakdown=format_ledger_vat_breakdown(
            category_agg, base_by_rate, amount_by_rate
        ),
        accounting_sync_status=_correction_status(daily_revenue),
    )
    # Koppel de na-komende orders aan het correctie-record (niet opnieuw selecteren).
    # tenant-unscoped: ids uit tenant-gescoopte orders
    Order.objects.filter(pk__in=order_ids).update(daily_revenue=correction)
    return correction


# --- Reparatie bij toegevoegde regels (kassa-upsell) ---


def handle_order_lines_added_for_daily_revenue(
    order: Order, added_lines: Sequence[OrderLine]
) -> DailyRevenue | None:
    """Afhandeling bij regels die toegevoegd zijn aan een order in een dagomzet.

    Spiegel van :func:`handle_order_cancellation_for_daily_revenue`, maar voor
    extra regels op een order die AL aan een dagomzet gekoppeld is (de cron
    selecteert die order nooit opnieuw, dus zonder reparatie worden de regels
    nooit geboekt):

    - Order zit niet in een dagomzet -> niets doen (de eerstvolgende cron-run
      boekt de hele order inclusief nieuwe regels).
    - Scenario 1: dagomzet nog NIET gesyncet -> herbereken; de order blijft
      gekoppeld (anders dan bij annulering).
    - Scenario 2: dagomzet WEL gesyncet -> positieve correctie-DailyRevenue
      met alleen het verschil.
    - Fail-closed: tenant-mismatch of onbekende sync-status -> niets, warning.

    Contract: ``added_lines`` dragen ALLEEN de toegevoegde bedragen (bij een
    dedupe-merge een onbewaarde regel-kopie met de delta) en de orderregels
    zijn al opgeslagen voor de aanroep, anders ziet de idempotentie-guard ze
    niet. Returns: correctie-record bij scenario 2, anders None.
    """
    dr = order.daily_revenue
    if dr is None:
        return None

    if order.tenant_id != dr.tenant_id:
        logger.warning(
            "Order %s (tenant %s) hoort niet bij dagomzet %s (tenant %s); niets geboekt",
            order.pk,
            order.tenant_id,
            dr.pk,
            dr.tenant_id,
        )
        return None

    from orders.services.accounting_entries import HOLD_FIXED, HOLD_FREE, hold_daily_revenue

    with hold_daily_revenue(dr.pk, dr.tenant_id) as hold:
        dr = hold.row
        if dr is None or not _still_linked(order, dr):
            return None
        if hold.state == HOLD_FIXED:
            correction = _create_upsell_correction(dr, order, list(added_lines))
            if correction is not None:
                logger.info(
                    "Upsell-correctie-dagomzet aangemaakt voor order %s: %s",
                    order.pk,
                    correction,
                )
            return correction
        if hold.state == HOLD_FREE:
            _recalculate_daily_revenue_with_orders(dr)
            logger.info(
                "Dagomzet %s herberekend na toegevoegde regels op order %s",
                dr,
                order.pk,
            )
            return None

        logger.warning(
            "Dagomzet %s heeft onverwachte sync-status %r; niets geboekt voor order %s",
            dr,
            dr.accounting_sync_status,
            order.pk,
        )
        return None


# Teken-agnostische alias: de delta-correctie boekt het NETTO verschil, of dat nu
# positief is (upsell: regels erbij) of negatief (balie-edit: regels eraf/minder).
# `_create_upsell_correction` rekent `delta_excl = should - booked` (negatief bij
# een verlaging) en `_recalculate_daily_revenue_with_orders` herberekent puur uit
# de huidige stand - beide werken in beide richtingen. De caller geeft een signed
# delta (negatieve quantity/total voor verwijderde of verlaagde regels). Aparte
# naam zodat de balie-edit-call niet de upsell-naam hoeft te lenen; geen rename
# (bestaande naam zit in tests).
handle_order_lines_changed_for_daily_revenue = handle_order_lines_added_for_daily_revenue


def _recalculate_daily_revenue_with_orders(daily_revenue: DailyRevenue) -> None:
    """Herbereken dagomzet over alle gekoppelde orders. Voor scenario 1 (upsell).

    Pure functie van de huidige database-stand en daarmee idempotent; anders
    dan :func:`_recalculate_daily_revenue` (annulering) blijft elke order
    gekoppeld. Hergebruikt de herbereken-kern van het vastloper-vangnet.
    """
    orders = list(
        # tenant-unscoped: gescoopt via tenant-gebonden DailyRevenue-FK
        Order.objects.filter(daily_revenue=daily_revenue).select_related("pickup_location")
    )
    if not orders:
        return
    _write_daily_revenue_from_orders(daily_revenue, orders)


def _create_upsell_correction(
    daily_revenue: DailyRevenue, order: Order, added_lines: list[OrderLine]
) -> DailyRevenue | None:
    """Maak positieve correctie voor toegevoegde regels. Voor scenario 2.

    Idempotentie via de dag-delta-guard op de regelsom (``lines_excl_vat``: pure
    per-regel optelsom, geen btw-afronding; ``total_excl_vat`` kan in de incl-stand
    afrondingscenten afwijken en telt dus niet op). De guard kijkt naar de hele dag
    (tenant, datum, locatie), aan beide kanten even breed:

    - "hoort" = som van de regels van alle orders die aan een record van die dag
      gekoppeld zijn: de dagomzet zelf en de plus-correcties van na-komende orders
      (vastloper-vangnet, orders aan het correctie-record gekoppeld).
    - "geboekt" = som van ``lines_excl_vat`` over alle records van die dag: dagomzet,
      plus-correcties, en de annulering- en upsell-correcties (die hebben geen
      gekoppelde orders, alleen een ``correction_order``).

    Zo heffen de plus en de min van een geannuleerde na-komende order elkaar op;
    eerder telde de guard de min wel en de plus niet, en weigerde hij daarna elke
    upsell op die dag. Delta 0 -> al geboekt, no-op. Delta ongelijk aan de
    toegevoegde regels -> onverklaarde drift, fail-closed: niets boeken, warning.

    Geen bonaftrek: een enkelvoudige bon op deze order is al afgetrokken in de geboekte
    dagomzet, en een bon inwisselen na het boeken weigert. Zou de correctie hem nog eens
    van alleen de veranderde regels halen, dan valt een bijbetaling weg (en geeft een
    verlaging een vals "past niet"-alarm).
    """
    if not added_lines:
        return None

    day_records = DailyRevenue.objects.filter(
        tenant=daily_revenue.tenant,
        date=daily_revenue.date,
        location=daily_revenue.location,
    )
    should_excl = (
        # tenant-unscoped: gescoopt via tenant-gefilterde DailyRevenue-records
        OrderLine.objects.filter(order__daily_revenue__in=day_records).aggregate(
            total=Sum("total_price")
        )["total"]
        or _ZERO
    )
    booked_excl = day_records.aggregate(total=Sum("lines_excl_vat"))["total"] or _ZERO
    delta_excl = should_excl - booked_excl
    added_excl = lines_excl_total(added_lines)

    (
        total_excl,
        total_vat,
        total_incl,
        category_agg,
        base_by_rate,
        amount_by_rate,
        payment_split,
    ) = _aggregate_revenue([order], added_lines, zonder_bonaftrek=True)
    if delta_excl == _ZERO:
        logger.info(
            "Dagomzet %s: toevoeging op order %s al geboekt; geen actie",
            daily_revenue,
            order.pk,
        )
        return None
    if delta_excl != added_excl:
        logger.warning(
            "Dagomzet %s: dag-delta %s wijkt af van toegevoegde regels %s "
            "(order %s); fail-closed, niets geboekt",
            daily_revenue,
            delta_excl,
            added_excl,
            order.pk,
        )
        return None

    category_breakdown, vat_breakdown, payment_breakdown = _format_breakdowns(
        category_agg, base_by_rate, amount_by_rate, payment_split
    )
    return DailyRevenue.objects.create(
        tenant=daily_revenue.tenant,
        date=daily_revenue.date,
        location=daily_revenue.location,
        is_correction=True,
        booking_date=timezone.localdate(),
        correction_order=order,
        order_count=0,
        total_excl_vat=total_excl,
        lines_excl_vat=added_excl,
        total_vat=total_vat,
        total_incl_vat=total_incl,
        category_breakdown=category_breakdown,
        vat_breakdown=vat_breakdown,
        payment_breakdown=payment_breakdown,
        ledger_vat_breakdown=format_ledger_vat_breakdown(
            category_agg, base_by_rate, amount_by_rate
        ),
        accounting_sync_status=_correction_status(daily_revenue),
    )


def fill_missing_ledger_vat_breakdown(daily_revenue: DailyRevenue) -> bool:
    """Vul een lege ``ledger_vat_breakdown`` van een nog niet geboekt dagomzet-record aan.

    Alleen voor records van vóór het veld: status ``pending``/``failed``, geen correctie
    en een leeg veld. Herbouwt de snapshot uit de gekoppelde orders via hetzelfde
    aggregatiepad en slaat alleen dit veld op. Een geboekt record (``synced``,
    ``failed_permanent``) of een correctie (bron-orders ontkoppeld) wordt nooit
    aangeraakt; de push faalt dan dicht. Returnt of er gevuld is.
    """
    # audit: geen gebruikersactie - systeemaanvulling van een snapshot in de nachtrun
    if (
        daily_revenue.ledger_vat_breakdown
        or daily_revenue.is_correction
        or daily_revenue.accounting_sync_status not in ("pending", "failed")
    ):
        return False
    orders = list(Order.objects.filter(tenant=daily_revenue.tenant, daily_revenue=daily_revenue))
    if not orders:
        return False
    lines = list(
        OrderLine.objects.filter(order_id__in=[o.pk for o in orders])
        .select_related("product", "product__vat_category")
        .prefetch_related("product__categories")
    )
    # Rekenwijze van het record zelf, zodat de snapshot past bij de opgeslagen breakdowns.
    _, _, _, category_agg, base_by_rate, amount_by_rate, _ = _aggregate_revenue(
        orders, lines, incl_grondslag_betaald=daily_revenue.incl_grondslag_betaald
    )
    daily_revenue.ledger_vat_breakdown = format_ledger_vat_breakdown(
        category_agg, base_by_rate, amount_by_rate
    )
    daily_revenue.save(update_fields=["ledger_vat_breakdown", "updated_at"])
    return True
