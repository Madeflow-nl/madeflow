"""Hoeveel er gebakken is, per product: de productiekant van de massabalans en de trace.

Per product per productiedag: **bestellingen + het grootste van toonbankverkoop en
winkelvoorraad**. Een brood uit de winkelvoorraad dat aan de toonbank verkocht wordt, is één
brood; tot 23 nov 2026 telde het twee keer (``StockProduction`` en de kassa-orderregel). Zo
blijft onverkocht winkelbrood verbruik (er ging meel in) en telt een toonbankverkoop zonder
ingeplande voorraad ook (dan is er meer gebakken). Dagafsluiten in de kassa gebruikt hetzelfde
model (``kassa/services/dagafsluiten.py``). Een toonbankverkoop telt op de Nederlandse dag van
afrekenen (``order_date``), niet op ``production_date``: een offline kassaverkoop die na middernacht
binnenkomt krijgt de sync-dag als ``production_date``, maar ``zet_offline_tijdstip`` zet
``order_date`` terug op het afrekenmoment (koude blik 23 nov 2026). Plan: ``PLAN_MASSABALANS_TOONBANK_NIET_DUBBEL.md``.

Verkochte grondstof (een zak meel, product zonder recept) telt niet op de productiedag maar op de
dag dat hij het huis uit gaat: de klik op Ingepakt (post), anders de eerste keer Klaar voor
afhaal (``OrderStatusLog``), anders het afronden. Zonder een van die momenten staat hij nog in
huis en telt hij niet (besluit productowner 23 nov 2026: "verkochte meel gaat via moment van inpakken
klikken want dan gaat het uit de voorraad").
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import OuterRef, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from core.constants import REVENUE_STATUSES
from core.models import Tenant
from orders.models import OrderLine, OrderStatusLog
from production.models import StockProduction
from production.services.batch_planning import plan_batches

TOONBANK = "counter"
KLAAR_VOOR_AFHAAL = "ready_pickup"


def _omzet(tenant: Tenant) -> QuerySet[OrderLine]:
    return (
        OrderLine.objects.filter(order__tenant=tenant, order__status__in=REVENUE_STATUSES)
        .exclude(order__is_split_parent=True)
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
    )


def omzetregels(tenant: Tenant, start: date, end: date) -> QuerySet[OrderLine]:
    """Orderregels met omzetstatus op ``production_date`` in de periode (ook de kassa)."""
    return _omzet(tenant).filter(order__production_date__range=(start, end))


def gebakken_aantallen(tenant: Tenant, start: date, end: date) -> dict[int, int]:
    """Gebakken stuks per product: per dag bestellingen + max(toonbank, winkelvoorraad)."""
    per_product: dict[int, int] = {}
    for (product_id, _dag), aantal in gebakken_per_dag(tenant, start, end).items():
        per_product[product_id] = per_product.get(product_id, 0) + aantal
    return per_product


def gebakken_per_dag(tenant: Tenant, start: date, end: date) -> dict[tuple[int, date], int]:
    """Gebakken stuks per (product, dag): bestellingen + max(toonbank, winkelvoorraad)."""
    return {
        sleutel: dag.gebakken for sleutel, dag in gebakken_per_dag_delen(tenant, start, end).items()
    }


@dataclass(frozen=True)
class Dagdelen:
    """Wat een product op één dag kreeg: bestellingen, toonbankverkoop en winkelvoorraad."""

    besteld: int = 0
    toonbank: int = 0
    voorraad: int = 0
    # Een al uitgerekende extra bestelling (toonbank boven voorraad en restjes, over de hele
    # periode; ``over_de_periode``): telt als eigen eenheid in ``hele_eenheden``.
    extra: int = 0

    @property
    def werkvel(self) -> int:
        """Wat het werkvel van die dag afweegt: bestellingen + winkelvoorraad."""
        return self.besteld + self.voorraad

    @property
    def gebakken(self) -> int:
        return self.besteld + max(self.toonbank, self.voorraad) + self.extra


def hele_eenheden(dagen: list[Dagdelen], batch_grootte: int | None) -> list[int]:
    """De bestellingen voor een product in hele batches over een periode.

    Elke dag met een werkvel (bestellingen + winkelvoorraad) weegt zijn eigen hele batches af,
    zoals het werkvel van die dag. Toonbankverkoop komt uit de winkelvoorraad en uit wat die
    batches overlieten, ook van een eerdere dag (Boterkoek gaat dagen mee); alleen wat daarboven
    verkocht is, is één extra bestelling over de periode (koude blik dff5e9997 M1: 1 plaat en 5
    dagen toonbank waren 6 platen). Zonder geldige batchgrootte elke dag apart, zoals voorheen (de
    motor weigert dan zelf).
    """
    if not batch_grootte or batch_grootte < 1:
        return [d.gebakken for d in dagen if d.gebakken]
    if any(d.extra for d in dagen):
        # Over de periode al uitgerekend (``over_de_periode``): werk per dag plus de extra.
        return [d.werkvel for d in dagen if d.werkvel > 0] + [d.extra for d in dagen if d.extra]
    werk = [d.werkvel for d in dagen if d.werkvel > 0]
    over = sum(
        plan_batches(required_quantity=w, batch_size=batch_grootte).planned_quantity - w
        for w in werk
    )
    extra = sum(d.toonbank for d in dagen) - sum(d.voorraad for d in dagen) - over
    return werk + [extra] if extra > 0 else werk


def over_de_periode(
    dagen: list[tuple[date, Dagdelen]],
    batch_grootte: int | None | Callable[[date], int | None],
) -> list[tuple[date, Dagdelen]]:
    """De dagen van één product in hele batches, met de toonbank over de hele periode verrekend.

    Elke dag houdt zijn werkvel (bestellingen + winkelvoorraad). Wat er aan de toonbank boven de
    voorraad en de restjes van de platen verkocht is, wordt één extra bestelling op de laatste dag
    met toonbankverkoop. Zo telt de massabalans hetzelfde als ``hele_eenheden`` over de periode,
    ook als de dagen in groepen met verschillende receptversies rekenen (koude blik 9453906d4,
    middel 6: 1 plaat en 5 toonbankdagen werden 2 platen zodra een ander recept wisselde).

    *batch_grootte*: één grootte, of per dag (de receptversie van die dag; de restjes van een plaat
    van 10 blijven restjes, ook als de plaat later 8 wordt).
    """
    grootte = batch_grootte if callable(batch_grootte) else (lambda _dag: batch_grootte)
    groottes: dict[date, int] = {}
    for dag, _ in dagen:
        g = grootte(dag)
        if not g or g < 1:
            return dagen
        groottes[dag] = g
    if not dagen:
        return dagen
    over = 0
    for dag, d in dagen:
        if d.werkvel > 0:
            plan = plan_batches(required_quantity=d.werkvel, batch_size=groottes[dag])
            over += plan.planned_quantity - d.werkvel
    extra = sum(d.toonbank for _, d in dagen) - sum(d.voorraad for _, d in dagen) - over
    met_toonbank = [dag for dag, d in dagen if d.toonbank > 0]
    laatste = met_toonbank[-1] if met_toonbank else dagen[-1][0]
    uit: list[tuple[date, Dagdelen]] = []
    for dag, d in dagen:
        plus = extra if extra > 0 and dag == laatste else 0
        if d.werkvel or plus:
            uit.append((dag, Dagdelen(besteld=d.werkvel, extra=plus)))
    return uit


def gebakken_per_dag_delen(
    tenant: Tenant, start: date, end: date
) -> dict[tuple[int, date], Dagdelen]:
    """Per (product, dag) de bestellingen, toonbankverkoop en winkelvoorraad (``Dagdelen``).

    Per dag, omdat een product in hele batches per dag zijn batches afweegt (R8b2, zoals het
    werkvel; ``hele_eenheden``). Drie gegroepeerde queries (bestellingen per product en
    productiedag, toonbank per product en afrekendag, winkelvoorraad per product en dag), ongeacht
    het aantal producten of dagen.
    """
    besteld: dict[tuple[int, date], int] = {}
    for rij in (
        omzetregels(tenant, start, end)
        .exclude(order__fulfilment_type=TOONBANK)
        .values("product_id", "order__production_date")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    ):
        if rij["product_id"] is not None:
            besteld[(rij["product_id"], rij["order__production_date"])] = rij["qty"]

    toonbank: dict[tuple[int, date], int] = {}
    for rij in (
        _omzet(tenant)
        .filter(
            order__fulfilment_type=TOONBANK,
            order__order_date__date__range=(start - timedelta(days=1), end + timedelta(days=1)),
        )
        .annotate(dag=TruncDate("order__order_date", tzinfo=timezone.get_default_timezone()))
        .filter(dag__range=(start, end))
        .values("product_id", "dag")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    ):
        if rij["product_id"] is not None:
            toonbank[(rij["product_id"], rij["dag"])] = rij["qty"]

    voorraad: dict[tuple[int, date], int] = {}
    stock_rows = (
        StockProduction.objects.filter(tenant=tenant, production_date__range=(start, end))
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        .values("product_id", "production_date")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    )
    for rij in stock_rows:
        sleutel = (rij["product_id"], rij["production_date"])
        voorraad[sleutel] = voorraad.get(sleutel, 0) + rij["qty"]

    per_dag: dict[tuple[int, date], Dagdelen] = {}
    for sleutel in besteld.keys() | toonbank.keys() | voorraad.keys():
        dag = Dagdelen(besteld.get(sleutel, 0), toonbank.get(sleutel, 0), voorraad.get(sleutel, 0))
        if dag.gebakken:
            per_dag[sleutel] = dag
    return per_dag


def vertrokken_grondstof(tenant: Tenant, start: date, end: date) -> dict[int, int]:
    """Verkochte stuks per product zonder recept (ook niet via de ouder), op de lokale dag dat ze
    het huis uit gingen.

    Moment per bestelling: ``ingepakt_op``, anders de eerste overgang naar Klaar voor afhaal,
    anders ``completed_at``. De Nederlandse datum van dat moment moet in [start, end] liggen. Een
    bestelling zonder omzetstatus (geannuleerd, mislukt) telt nooit. Eén query.
    """
    klaar = (
        OrderStatusLog.objects.filter(order=OuterRef("order"), new_status=KLAAR_VOOR_AFHAAL)
        .order_by("created_at")
        .values("created_at")[:1]
    )
    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            product__tenant=tenant,
            product__recipe__isnull=True,
            order__status__in=REVENUE_STATUSES,
            # Een bestelling bestaat voor hij vertrekt: houdt de query klein.
            order__order_date__date__lte=end + timedelta(days=1),
        )
        .exclude(order__is_split_parent=True)
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        # Een variant zonder eigen recept bakt met het recept van zijn ouder (R8b2): geen grondstof.
        .exclude(product__parent__recipe__isnull=False)
        .annotate(
            vertrek=TruncDate(
                Coalesce("order__ingepakt_op", Subquery(klaar), "order__completed_at"),
                tzinfo=timezone.get_default_timezone(),
            )
        )
        .filter(vertrek__range=(start, end))
        .values("product_id")
        .annotate(qty=Coalesce(Sum("quantity"), Value(0)))
    )
    return {rij["product_id"]: rij["qty"] for rij in rijen if rij["qty"]}
