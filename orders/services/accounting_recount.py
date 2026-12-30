"""Natelling van de dagomzet: wat geboekt is naast de bestelregels. Alleen lezen.

Per omzetdag en per btw-tarief twee sommen van het bedrag inclusief btw (ADR-0021,
regel 6). De geboekte kant komt uit ``vat_breakdown`` van alle dagomzet-rijen met
die omzetdag, dagomzet en correcties samen. De bestelkant komt uit de regels van de
bestellingen die nu aan zo'n rij hangen. Die kant is apart geschreven en gebruikt de
optelcode van de dagomzet niet; wel dezelfde bepaling van het tarief van een regel
en van de stand inclusief of exclusief btw, want dat is invoer en geen rekenwerk.

Alleen rijen met de huidige rekenwijze (``incl_grondslag_betaald``); oudere rijen
sluiten per ontwerp niet op de regels. Zie docs/features/boekingenlijst.md.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby
from typing import TYPE_CHECKING, Any

from django.db.models import Q, QuerySet

from core.constants import TERMINAL_STATUSES
from orders.services.order_vat import resolve_order_line_rate
from orders.services.vat_mode import lines_include_vat
from pricing.vat import vat_on_excl

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant
    from orders.models import OrderLine

_ZERO = Decimal("0.00")
Cells = dict[tuple["date", Decimal], Decimal]


@dataclass(frozen=True)
class Difference:
    """Eén omzetdag en tarief waar geboekt en bestelregels niet gelijk zijn."""

    day: date
    rate: Decimal
    booked: Decimal
    from_orders: Decimal

    @property
    def delta(self) -> Decimal:
        return self.booked - self.from_orders


@dataclass(frozen=True)
class Recount:
    """Uitkomst voor één bakkerij: getelde dagen, verschillen en misplaatste bestellingen."""

    days: int
    differences: list[Difference]
    misplaced: QuerySet[Any]


def _revenue_rows(
    tenant: Tenant,
    since: date | None,
    until: date | None,
    include_legacy: bool,
    booked_from: date | None = None,
) -> QuerySet[Any]:
    from orders.models import DailyRevenue

    rows = DailyRevenue.objects.filter(tenant=tenant)
    if not include_legacy:
        rows = rows.filter(incl_grondslag_betaald=True)
    if since is not None:
        rows = rows.filter(date__gte=since)
    if until is not None:
        rows = rows.filter(date__lte=until)
    if booked_from is not None:
        # De boekdatum van een rij is ``booking_date``, of anders de omzetdag.
        rows = rows.filter(
            Q(booking_date__gte=booked_from) | Q(booking_date__isnull=True, date__gte=booked_from)
        )
    return rows


def booked_per_day_rate(
    tenant: Tenant,
    since: date | None = None,
    until: date | None = None,
    *,
    include_legacy: bool = False,
) -> Cells:
    """Geboekt bedrag inclusief btw per omzetdag en tarief: grondslag plus btw."""
    cells: Cells = defaultdict(Decimal)
    rows = _revenue_rows(tenant, since, until, include_legacy)
    for day, breakdown in rows.values_list("date", "vat_breakdown"):
        for entry in breakdown or []:
            # Decimal als sleutel: "0.09" en "0.0900" zijn hetzelfde tarief.
            cells[(day, Decimal(entry["rate"]))] += Decimal(entry["base"]) + Decimal(
                entry["amount"]
            )
    return dict(cells)


def _order_incl_per_rate(lines: list[OrderLine]) -> dict[Decimal, Decimal]:
    """Bedrag inclusief btw van één bestelling per tarief, volgens de telregel."""
    excl: dict[Decimal, Decimal] = defaultdict(Decimal)
    tax: dict[Decimal, Decimal] = defaultdict(Decimal)
    for line in lines:
        rate = resolve_order_line_rate(line)
        excl[rate] += line.total_price or _ZERO
        tax[rate] += line.total_tax or _ZERO
    if lines_include_vat(lines[0].order, lines):
        return {rate: excl[rate] + tax[rate] for rate in excl}
    return {rate: excl[rate] + vat_on_excl(excl[rate], rate) for rate in excl}


def orders_per_day_rate(
    tenant: Tenant,
    since: date | None = None,
    until: date | None = None,
    *,
    include_legacy: bool = False,
    booked_from: date | None = None,
) -> Cells:
    """Bedrag inclusief btw per omzetdag en tarief uit de regels van de gekoppelde bestellingen."""
    from orders.models import OrderLine

    rows = _revenue_rows(tenant, since, until, include_legacy, booked_from)
    lines = (
        OrderLine.objects.filter(order__tenant=tenant, order__daily_revenue__in=rows)
        .select_related(
            "order__daily_revenue", "order__customer__price_category", "product__vat_category"
        )
        .order_by("order_id", "pk")
    )
    # Per bestelling verwerken en niets vasthouden: de periode groeit elke nacht.
    cells: Cells = defaultdict(Decimal)
    for _order_id, group in groupby(lines.iterator(chunk_size=2000), key=lambda ln: ln.order_id):
        order_lines = list(group)
        row = order_lines[0].order.daily_revenue
        if row is None:  # het filter hierboven sluit dit uit
            continue
        for rate, amount in _order_incl_per_rate(order_lines).items():
            cells[(row.date, rate)] += amount
    return dict(cells)


def misplaced_orders(
    tenant: Tenant,
    since: date | None = None,
    until: date | None = None,
    *,
    include_legacy: bool = False,
    booked_from: date | None = None,
) -> QuerySet[Any]:
    """Hangt aan een dagomzet maar hoort er niet: geannuleerd, terugbetaald of met factuur.

    Zo'n bestelling telt aan beide kanten mee en geeft dus geen verschil, terwijl de
    omzet te hoog staat.
    """
    from orders.models import Order

    rows = _revenue_rows(tenant, since, until, include_legacy, booked_from)
    return Order.objects.filter(tenant=tenant, daily_revenue__in=rows).filter(
        Q(status__in=TERMINAL_STATUSES)
        | Q(refunded_at__isnull=False)
        | Q(invoice__isnull=False, invoice__via_dagomzet=False)
    )


def _differences(booked: Cells, from_orders: Cells) -> tuple[int, list[Difference]]:
    keys = sorted(set(booked) | set(from_orders))
    differences = [
        Difference(day, rate, booked.get((day, rate), _ZERO), from_orders.get((day, rate), _ZERO))
        for day, rate in keys
        if booked.get((day, rate), _ZERO) != from_orders.get((day, rate), _ZERO)
    ]
    return len({day for day, _rate in keys}), differences


def recount(
    tenant: Tenant,
    since: date | None = None,
    until: date | None = None,
    *,
    include_legacy: bool = False,
) -> Recount:
    """Tel één bakkerij na op de dagomzet-rijen, over ``since`` tot en met ``until``.

    De versie voor de kopie van productie; de nachtketen gebruikt :func:`recount_list`.
    """
    days, differences = _differences(
        booked_per_day_rate(tenant, since, until, include_legacy=include_legacy),
        orders_per_day_rate(tenant, since, until, include_legacy=include_legacy),
    )
    return Recount(
        days=days,
        differences=differences,
        misplaced=misplaced_orders(tenant, since, until, include_legacy=include_legacy),
    )


def list_per_day_rate(
    tenant: Tenant, since: date | None = None, until: date | None = None
) -> Cells:
    """Bedrag inclusief btw per omzetdag en tarief uit de geldende, niet ingetrokken regels."""
    from orders.models import AccountingEntry

    entries = AccountingEntry.objects.dagomzet().filter(tenant=tenant)
    if since is not None:
        entries = entries.filter(revenue_date__gte=since)
    if until is not None:
        entries = entries.filter(revenue_date__lte=until)
    current = {entry.source: entry for entry in entries.order_by("source", "sequence")}
    cells: Cells = defaultdict(Decimal)
    for entry in current.values():
        if entry.withdrawn:
            continue
        for line in entry.content["lines"]:
            cells[(entry.revenue_date, Decimal(line["rate"]))] += Decimal(line["incl"])
    return dict(cells)


def _explained_cents(tenant: Tenant, day: date) -> Decimal:
    """Eén cent per correctie op toegevoegde regels bij prijzen exclusief btw (ADR-0021, regel 6).

    Zo'n correctie rondt de btw af over een deel van de bestelling, de telregel over het
    geheel. Te herkennen aan een correctie waarvan de bestelling nog aan een dagomzet hangt.
    """
    from orders.models import DailyRevenue

    rows = DailyRevenue.objects.filter(
        tenant=tenant,
        date=day,
        is_correction=True,
        correction_order__isnull=False,
        correction_order__daily_revenue__isnull=False,
    ).select_related("correction_order__customer__price_category")
    count = sum(
        1
        for row in rows
        if not lines_include_vat(row.correction_order, list(row.correction_order.lines.all()))
    )
    return Decimal("0.01") * count


def recount_list(tenant: Tenant, list_from: date, until: date) -> Recount:
    """Tel de boekingenlijst na: omzetdagen vanaf de ingangsdatum tot en met ``until``.

    Bestelkant: alles wat aan een dagomzet-rij hangt met een boekdatum vanaf de
    ingangsdatum, ook als die rij geen regel heeft; zo'n rij komt dus als verschil boven.
    """
    days, differences = _differences(
        list_per_day_rate(tenant, list_from, until),
        orders_per_day_rate(tenant, list_from, until, include_legacy=True, booked_from=list_from),
    )
    return Recount(
        days=days,
        differences=[
            diff for diff in differences if abs(diff.delta) > _explained_cents(tenant, diff.day)
        ],
        misplaced=misplaced_orders(
            tenant, list_from, until, include_legacy=True, booked_from=list_from
        ),
    )
