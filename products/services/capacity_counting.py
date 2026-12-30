"""Tellingen achter de capaciteits-lagen: hoeveel is er geclaimd in een venster.

Afgesplitst van ``availability.py`` (ADR-0007, bestandsgroei): dat bestand houdt
de voorrangsregel, de snapshots en de race-veilige reservering, dit bestand telt.

Twee dingen gelden hier overal:

* **Fulfilment-datum.** Afhaal-orders tellen op ``pickup_date``, bezorg-orders op
  ``delivery_date``. Een order heeft precies een van beide (kassa/counter geen
  van beide en telt niet mee). Elke filter spiegelt daarom dezelfde OR-structuur.
* **Carve-out (jul 2026).** Een week- of periodetelling laat de dagen weg
  waarvoor een ``DailyCapacityOverride`` bestaat: die dagen worden door de
  voorrangsregel al uitsluitend door hun eigen dag-instelling begrensd, dus ze
  mogen de gedeelde pot niet ook nog leegtrekken. Zie
  ``docs/features/voorraadlimiet-per-periode.md``.
* **Geclaimd = besteld + extra (okt 2026).** Met ``tenant.extra_telt_in_limiet``
  aan telt de extra uit de productiematrix (``StockProduction``, winkelvoorraad)
  als verbruik mee, net als een bestelling: een limiet is alles wat er gebakken
  wordt. Afhaaldag = matrix-dag + leverdagen, voorraad-muur-artikelen tellen
  niet (``dough_stock.py``). Vlag uit: alleen bestellingen, geen extra query.
  Zie ``docs/features/productie-quickview.md``.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import DateField, Q, Sum
from django.db.models.functions import Coalesce

from orders.models import OrderLine
from products.models import DailyCapacityOverride, Product
from products.services import leescache
from products.services.dough_stock import (
    stock_pieces_per_pickup_date,
    stock_pieces_per_pickup_date_in_range,
)

if TYPE_CHECKING:
    from core.models import Tenant

# Statuses die meetellen als "besteld" voor capaciteitsberekening.
# Niet-meegerekend: cancelled, refunded, failed.
COUNTABLE_STATUSES = (
    "pending",
    "processing",
    "ready_pickup",
    "ready_shipping",
    "completed",
)


def _fulfilment_in_range(start: datetime.date, end: datetime.date) -> Q:
    """Orders waarvan de fulfilment-datum in ``[start, end]`` valt."""
    return Q(order__pickup_date__range=(start, end)) | Q(order__delivery_date__range=(start, end))


def _fulfilment_on_dates(dates: list[datetime.date]) -> Q:
    """Orders waarvan de fulfilment-datum exact een van *dates* is."""
    return Q(order__pickup_date__in=dates) | Q(order__delivery_date__in=dates)


def countable_product_ids(root: Product) -> list[int]:
    """De root plus zijn niet-gearchiveerde varianten: alles wat op de root-cap drukt."""
    return leescache.onthouden(
        ("varianten", root.pk),
        lambda: (
            [root.pk] + list(root.variants.filter(is_archived=False).values_list("pk", flat=True))
        ),
    )


def _sum_quantity(lookup: Q, product_ids: list[int], tenant: Tenant) -> int:
    """Som van ``quantity`` over de meetellende orderregels die aan *lookup* voldoen."""
    total = (
        OrderLine.objects.filter(
            lookup,
            product_id__in=product_ids,
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            # Een split-parent is audit-spoor, alleen zijn kinderen tellen
            # (docs/reference/ORDER_SPLIT_INVARIANTS.md).
            order__is_split_parent=False,
        )
        .aggregate(total=Sum("quantity"))
        .get("total")
    )
    return total or 0


def _besteld_in_range(
    start: datetime.date, end: datetime.date, product_ids: list[int], tenant: Tenant
) -> int:
    """``_sum_quantity`` over ``[start, end]``, uit de leescache als die het venster dekt."""
    cache = leescache.actief()
    if cache is None or not cache.dekt(tenant, (start, end)):
        # Buiten het venster (een lange periode): elke dag vraagt hetzelfde bereik.
        return leescache.onthouden(
            ("besteld", tenant.pk, start, end, tuple(sorted(product_ids))),
            lambda: _sum_quantity(_fulfilment_in_range(start, end), product_ids, tenant),
        )
    return sum(
        aantal
        for rijen in cache.bestel_rijen(product_ids).values()
        for afhaal, bezorg, aantal in rijen
        if (afhaal is not None and start <= afhaal <= end)
        or (bezorg is not None and start <= bezorg <= end)
    )


def _besteld_op_dagen(dates: list[datetime.date], product_ids: list[int], tenant: Tenant) -> int:
    """``_sum_quantity`` op precies *dates*, uit de leescache als die ze dekt."""
    cache = leescache.actief()
    if cache is None or not cache.dekt(tenant, dates):
        return leescache.onthouden(
            ("besteld_op", tenant.pk, tuple(sorted(dates)), tuple(sorted(product_ids))),
            lambda: _sum_quantity(_fulfilment_on_dates(dates), product_ids, tenant),
        )
    dagen = set(dates)
    return sum(
        aantal
        for rijen in cache.bestel_rijen(product_ids).values()
        for afhaal, bezorg, aantal in rijen
        if afhaal in dagen or bezorg in dagen
    )


@dataclass(frozen=True)
class Geclaimd:
    """Wat een venster claimt: bestellingen plus de extra uit de matrix.

    De lagen rekenen met ``totaal``; de breakdown toont ``extra`` apart, zodat de
    bakker "32 besteld + 10 winkel" ziet zonder zelf te tellen.
    """

    besteld: int
    extra: int

    @property
    def totaal(self) -> int:
        return self.besteld + self.extra


def _extra_in_range(
    product_ids: list[int], start: datetime.date, end: datetime.date, tenant: Tenant
) -> int:
    """Extra stuks op afhaaldagen in ``[start, end]``; 0 zonder query als de vlag uit staat."""
    if not tenant.extra_telt_in_limiet:
        return 0
    return sum(stock_pieces_per_pickup_date_in_range(tenant, product_ids, start, end).values())


def _extra_on_dates(product_ids: list[int], dates: list[datetime.date], tenant: Tenant) -> int:
    """Extra stuks op precies *dates* (afhaaldagen); 0 zonder query als de vlag uit staat."""
    if not tenant.extra_telt_in_limiet:
        return 0
    return sum(stock_pieces_per_pickup_date(tenant, product_ids, dates).values())


def get_ordered_quantity_in_range(
    product: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> int:
    """Return totaal geclaimd (besteld + extra) voor *product* (incl. varianten) in ``[start, end]``.

    Telt ALLE dagen in het venster, ook dagen met een eigen dag-instelling. Voor
    een week- of periodelaag wil je ``ordered_excluding_override_days``.
    """
    return geclaimd_in_range(product, start, end, tenant).totaal


def geclaimd_in_range(
    product: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> Geclaimd:
    """Als ``get_ordered_quantity_in_range``, met besteld en extra apart."""
    product_ids = countable_product_ids(product.capacity_root)
    return Geclaimd(
        besteld=_besteld_in_range(start, end, product_ids, tenant),
        extra=_extra_in_range(product_ids, start, end, tenant),
    )


def get_ordered_quantity(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
) -> int:
    """Return totaal geclaimd (besteld + extra) voor *product* (incl. varianten) op *pickup_date*."""
    return get_ordered_quantity_in_range(product, pickup_date, pickup_date, tenant)


def override_dates_in_range(
    root: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> list[datetime.date]:
    """Datums in ``[start, end]`` waarvoor *root* een eigen dag-instelling heeft."""
    cache = leescache.actief()
    if cache is not None and cache.dekt(tenant, (start, end)):
        return [dag for dag in cache.dag_instellingen(root.pk) if start <= dag <= end]
    return leescache.onthouden(
        ("dag_instellingen", tenant.pk, root.pk, start, end),
        lambda: list(
            DailyCapacityOverride.objects.filter(
                product=root, date__range=(start, end), tenant=tenant
            ).values_list("date", flat=True)
        ),
    )


def ordered_split_on_override_days(
    root: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> tuple[int, int]:
    """Return ``(begrenzend, werkelijk)`` geclaimd (besteld + extra) in ``[start, end]``.

    * *begrenzend*: alleen de dagen ZONDER eigen dag-instelling. Dit is het getal
      waar een week- of periodelaag op moet rekenen: "hoeveel van mijn weekplan is
      opgegaan aan dagen die ik niet handmatig heb gezet". Nooit negatief.
    * *werkelijk*: alles in het venster, inclusief de override-dagen. Dit getal
      begrenst niets; het informeert ("hiermee kom je deze week op 37").

    Beide in een keer, zodat de breakdown niet twee keer hoeft te tellen.
    """
    limiting, total = geclaimd_split_on_override_days(root, start, end, tenant)
    return limiting.totaal, total.totaal


def geclaimd_split_on_override_days(
    root: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> tuple[Geclaimd, Geclaimd]:
    """Als ``ordered_split_on_override_days``, met besteld en extra apart.

    Aftrekken en niet ``.exclude()``: een bezorg-order heeft ``pickup_date``
    NULL, en ``NOT (NULL IN (...) OR delivery_date IN (...))`` levert in SQL NULL
    op, waardoor bezorg-orders stil uit de telling zouden vallen.
    """
    product_ids = countable_product_ids(root)
    total = Geclaimd(
        besteld=_besteld_in_range(start, end, product_ids, tenant),
        extra=_extra_in_range(product_ids, start, end, tenant),
    )
    override_dates = override_dates_in_range(root, start, end, tenant)
    if not override_dates:
        return total, total
    besteld_weg = _besteld_op_dagen(override_dates, product_ids, tenant)
    extra_weg = _extra_on_dates(product_ids, override_dates, tenant)
    limiting = Geclaimd(
        besteld=max(0, total.besteld - besteld_weg), extra=max(0, total.extra - extra_weg)
    )
    return limiting, total


def ordered_excluding_override_days(
    root: Product,
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> int:
    """Return geclaimd in ``[start, end]`` op de dagen ZONDER eigen dag-instelling.

    De begrenzende helft van ``ordered_split_on_override_days``; gebruik die als
    je ook het werkelijke venstertotaal nodig hebt.
    """
    limiting, _total = ordered_split_on_override_days(root, start, end, tenant)
    return limiting


def aggregate_ordered_per_root(
    searchable_pks: list[int],
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
    root_id_for_product: dict[int, int],
) -> dict[int, int]:
    """Tel geclaimd in ``[start, end]`` en aggregeer per capacity_root.

    Een query voor de bestellingen, plus een voor de extra als
    ``tenant.extra_telt_in_limiet`` aan staat.
    """
    rows = (
        OrderLine.objects.filter(
            _fulfilment_in_range(start, end),
            product_id__in=searchable_pks,
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            order__is_split_parent=False,
        )
        .values("product_id")
        .annotate(total=Sum("quantity"))
    )
    per_root: dict[int, int] = {}
    for row in rows:
        root_pk = root_id_for_product.get(row["product_id"])
        if root_pk is not None:
            per_root[root_pk] = per_root.get(root_pk, 0) + (row["total"] or 0)
    if tenant.extra_telt_in_limiet:
        extra = stock_pieces_per_pickup_date_in_range(tenant, searchable_pks, start, end)
        for (product_id, _dag), aantal in extra.items():
            root_pk = root_id_for_product.get(product_id)
            if root_pk is not None:
                per_root[root_pk] = per_root.get(root_pk, 0) + aantal
    return per_root


def aggregate_ordered_per_root_per_date(
    searchable_pks: list[int],
    dates: list[datetime.date],
    tenant: Tenant,
    root_id_for_product: dict[int, int],
) -> dict[tuple[int, datetime.date], int]:
    """Tel geclaimd op precies *dates*, per ``(capacity_root, fulfilment-datum)``.

    De aftrek-kant van de carve-out in het bulk-pad: elke root heeft zijn eigen
    override-datums, dus per-root-per-datum is de fijnste korrel die nodig is om
    niet de dagen van een andere root weg te strepen. Een query voor de
    bestellingen, plus een voor de extra als ``tenant.extra_telt_in_limiet`` aan staat.
    """
    if not dates:
        return {}
    rows = (
        OrderLine.objects.filter(
            _fulfilment_on_dates(dates),
            product_id__in=searchable_pks,
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            order__is_split_parent=False,
        )
        .annotate(
            fulfilment_date=Coalesce(
                "order__pickup_date", "order__delivery_date", output_field=DateField()
            )
        )
        .values("product_id", "fulfilment_date")
        .annotate(total=Sum("quantity"))
    )
    per_root_date: dict[tuple[int, datetime.date], int] = {}
    for row in rows:
        root_pk = root_id_for_product.get(row["product_id"])
        if root_pk is None:
            continue
        key = (root_pk, row["fulfilment_date"])
        per_root_date[key] = per_root_date.get(key, 0) + (row["total"] or 0)
    if tenant.extra_telt_in_limiet:
        for (product_id, dag), aantal in stock_pieces_per_pickup_date(
            tenant, searchable_pks, dates
        ).items():
            root_pk = root_id_for_product.get(product_id)
            if root_pk is not None:
                per_root_date[(root_pk, dag)] = per_root_date.get((root_pk, dag), 0) + aantal
    return per_root_date


def override_dates_per_root(
    root_pks: list[int],
    start: datetime.date,
    end: datetime.date,
    tenant: Tenant,
) -> dict[int, list[datetime.date]]:
    """Override-datums in ``[start, end]`` per root (1 query, bulk-pad)."""
    per_root: dict[int, list[datetime.date]] = {}
    rows = DailyCapacityOverride.objects.filter(
        product_id__in=root_pks, date__range=(start, end), tenant=tenant
    ).values_list("product_id", "date")
    for rpk, day in rows:
        per_root.setdefault(rpk, []).append(day)
    return per_root


def carve_override_days(
    per_root_totals: dict[int, int],
    window_start: datetime.date,
    window_end: datetime.date,
    dates_per_root: dict[int, list[datetime.date]],
    per_root_date: dict[tuple[int, datetime.date], int],
) -> dict[int, int]:
    """Streep per root de override-dagen binnen het venster weg uit *per_root_totals*.

    Puur rekenwerk op al opgehaalde data, geen queries. Nooit negatief.
    """
    carved: dict[int, int] = {}
    for rpk, total in per_root_totals.items():
        subtract = sum(
            per_root_date.get((rpk, day), 0)
            for day in dates_per_root.get(rpk, ())
            if window_start <= day <= window_end
        )
        carved[rpk] = max(0, total - subtract)
    return carved
