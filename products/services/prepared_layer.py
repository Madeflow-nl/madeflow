"""Het bereide deeg als plafond-laag in de beschikbaarheids-engine.

Ligt het deeg van een bereidingsdag vast, dan is er voor elke verkoopdag een
vast aantal deegstukken (``BereidStand``: besteld plus winkel-extra op het
vastlegmoment). Een bestelling daarna kan alleen nog uit wat er over is:

- uit de winkel-extra van haar eigen dag;
- en, alleen voor een latere dag, uit de winkel-extra van eerdere dagen van
  dezelfde bereiding, zolang die dag haar bodem voor de winkel houdt
  (``WinkelBodem``; zonder bodem wordt er niet geleend).

Een eerdere dag put nooit uit een latere. Zie ``docs/features/winkelpot.md``.

**Deze laag vervangt de planning.** Heeft een product op de bakdag een stand,
dan vallen dag-, week- en bereiklimiet en de deegpot weg: die tellen de
winkel-extra als verbruik en zouden een dag dichtzetten waar de extra juist
voor late bestellingen is. Alleen de voorraad op de plank blijft ernaast gelden.

**Alles is afgeleid.** Er is geen teller die bijgehouden wordt: de ruimte volgt
uit de standen en de bestellingen van dat moment. Annuleren of wijzigen geeft
de ruimte dus vanzelf terug.

**Bakdag, niet afhaaldag.** Standen staan op de productiedatum; de laag rekent
de gevraagde datum terug met ``Tenant.production_lead_days``.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Sum

from production.models import BereidStand, WinkelBodem
from production.services.bereide_stand import KASSA, vastgelegde_bereiding
from products.services.capacity_counting import COUNTABLE_STATUSES

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.models import Tenant
    from products.models import Product

LAYER_KIND = "prepared"


@dataclass(frozen=True)
class DagRuimte:
    """De stand van een verkoopdag nadat lenen is verrekend."""

    totaal: int  # wat deze dag bakt: de stand, min uitgeleend, plus geleend
    besteld: int
    vrij: int  # wat een nieuwe bestelling voor deze dag nog mag nemen
    # Besteld boven wat het deeg (met lenen) geeft: dit bakt de bakker er zelf bij.
    buiten_deeg: int = 0


def verdeel(standen: Sequence[int], besteld: Sequence[int], bodem: int | None) -> list[DagRuimte]:
    """Verreken per verkoopdag (oplopend) wat er vrij is, met lenen tot de bodem.

    Een dag waar meer besteld is dan haar stand, haalt het tekort bij eerdere
    dagen, de dichtstbijzijnde eerst, tot die dag ``bodem`` voor de winkel
    overhoudt. ``bodem`` ``None`` betekent: niet lenen. Een tekort dat nergens
    te halen is (een bestelling die de bakker er zelf doorheen zette) blijft
    staan als nul vrij; het totaal volgt dan wat er besteld is, en dat tekort
    staat in ``buiten_deeg``.
    """
    over = [stand - vraag for stand, vraag in zip(standen, besteld, strict=True)]
    totaal = list(standen)
    buiten = [0] * len(standen)
    for dag in range(len(over)):
        tekort = -over[dag]
        if tekort <= 0:
            continue
        if bodem is not None:
            for eerder in range(dag - 1, -1, -1):
                neem = min(tekort, max(0, over[eerder] - bodem))
                over[eerder] -= neem
                totaal[eerder] -= neem
                totaal[dag] += neem
                tekort -= neem
                if tekort == 0:
                    break
        totaal[dag] += tekort
        buiten[dag] = tekort
        over[dag] = 0
    ruimte: list[DagRuimte] = []
    for dag, vraag in enumerate(besteld):
        leenbaar = 0 if bodem is None else sum(max(0, o - bodem) for o in over[:dag])
        ruimte.append(
            DagRuimte(
                totaal=totaal[dag],
                besteld=vraag,
                vrij=over[dag] + leenbaar,
                buiten_deeg=buiten[dag],
            )
        )
    return ruimte


def _besteld(
    tenant: Tenant,
    product_pks: Sequence[int],
    dagen: Sequence[datetime.date],
    statuses: Sequence[str],
) -> dict[tuple[int, datetime.date], int]:
    """Besteld per product en bakdag: alles wat deeg claimt, dus zonder kassaverkoop."""
    from orders.models import OrderLine

    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date__in=dagen,
            order__status__in=statuses,
            order__is_split_parent=False,
            product_id__in=product_pks,
        )
        .exclude(order__fulfilment_type=KASSA)
        .values("product_id", "order__production_date")
        .annotate(aantal=Sum("quantity"))
    )
    return {(r["product_id"], r["order__production_date"]): r["aantal"] for r in rijen}


def bereide_ruimte(
    product_pks: Sequence[int],
    bakdag: datetime.date,
    tenant: Tenant,
    nu: datetime.datetime | None = None,
    *,
    statuses: Sequence[str] = COUNTABLE_STATUSES,
) -> dict[int, dict[datetime.date, DagRuimte]]:
    """Per product met een stand: de ruimte op elke verkoopdag van de bereiding.

    Leeg als het deeg voor *bakdag* niet vastligt. Producten zonder stand op
    *bakdag* ontbreken: zij vallen buiten de laag. Query-budget: vast, los van
    het aantal producten.

    ``statuses`` bepaalt wat als besteld telt. De muur telt wacht-op-betaling
    mee (de standaard); de baklijst geeft de productiestatussen mee, want een
    onbetaalde bestelling wordt nog niet gebakken.
    """
    if not product_pks:
        return {}
    bereiding = vastgelegde_bereiding(tenant, bakdag, nu)
    if bereiding is None:
        return {}
    dagen = bereiding.verkoopdatums
    standen: dict[int, dict[datetime.date, int]] = {}
    for pk, dag, aantal in BereidStand.objects.filter(
        tenant=tenant, product_id__in=product_pks, verkoopdatum__in=dagen
    ).values_list("product_id", "verkoopdatum", "aantal"):
        standen.setdefault(pk, {})[dag] = aantal
    meedoeners = [pk for pk, per_dag in standen.items() if bakdag in per_dag]
    if not meedoeners:
        return {}
    besteld = _besteld(tenant, meedoeners, dagen, statuses)
    bodems = dict(
        WinkelBodem.objects.filter(tenant=tenant, product_id__in=meedoeners).values_list(
            "product_id", "minimum"
        )
    )
    uitkomst: dict[int, dict[datetime.date, DagRuimte]] = {}
    for pk in meedoeners:
        ruimte = verdeel(
            [standen[pk].get(dag, 0) for dag in dagen],
            [besteld.get((pk, dag), 0) for dag in dagen],
            bodems.get(pk),
        )
        uitkomst[pk] = dict(zip(dagen, ruimte, strict=True))
    return uitkomst


def _bakdag(pickup_date: datetime.date, tenant: Tenant) -> datetime.date:
    return pickup_date - datetime.timedelta(days=tenant.production_lead_days)


def _laag(ruimte: DagRuimte) -> tuple[str, int, int]:
    """Het engine-contract ``(kind, capaciteit, besteld)``: capaciteit min besteld is vrij."""
    return (LAYER_KIND, ruimte.besteld + ruimte.vrij, ruimte.besteld)


def bulk_prepared_layers(
    products: Sequence[Product],
    pickup_date: datetime.date,
    tenant: Tenant,
    nu: datetime.datetime | None = None,
) -> dict[int, tuple[str, int, int]]:
    """De bereide laag per product voor een hele lijst; producten zonder stand ontbreken."""
    bakdag = _bakdag(pickup_date, tenant)
    ruimte = bereide_ruimte([product.pk for product in products], bakdag, tenant, nu)
    return {pk: _laag(per_dag[bakdag]) for pk, per_dag in ruimte.items()}


def prepared_layer(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    nu: datetime.datetime | None = None,
) -> tuple[str, int, int, datetime.date, datetime.date] | None:
    """De bereide laag voor dit product, of ``None`` als het deeg niet vastligt.

    Het venster is de afhaaldag zelf: het edit-pad krijgt de eigen bijdrage
    alleen terug voor een bestelling die op deze dag blijft staan.
    """
    laag = bulk_prepared_layers([product], pickup_date, tenant, nu).get(product.pk)
    if laag is None:
        return None
    return (*laag, pickup_date, pickup_date)


def bereide_dagtotalen(
    tenant: Tenant,
    product_pks: Sequence[int],
    dagen: Sequence[datetime.date],
    nu: datetime.datetime | None = None,
) -> dict[tuple[int, datetime.date], DagRuimte]:
    """Voor de baklijst: per product en bakdag wat er na het vastleggen gebakken wordt.

    Alleen dagen waarvan het deeg vastligt en producten met een stand komen
    terug; al het andere rekent de baklijst zoals voorheen. Staat de
    bakkerij-schakelaar uit, dan kost dit geen query.
    """
    from core.constants import PRODUCTION_OVERVIEW_STATUSES

    uitkomst: dict[tuple[int, datetime.date], DagRuimte] = {}
    gedaan: set[datetime.date] = set()
    for dag in dagen:
        if dag in gedaan:
            continue
        ruimte = bereide_ruimte(product_pks, dag, tenant, nu, statuses=PRODUCTION_OVERVIEW_STATUSES)
        for pk, per_dag in ruimte.items():
            for verkoopdag, stand in per_dag.items():
                gedaan.add(verkoopdag)
                uitkomst[(pk, verkoopdag)] = stand
    return uitkomst


def grendel_voor_schrijven(products: Sequence[Product], tenant: Tenant) -> None:
    """Grendel dezelfde rijen als ``check_and_reserve``, in een vaste volgorde.

    Voor wie de stand van een vastgelegde dag wijzigt terwijl er besteld kan
    worden. De pot als het product er lid van is, anders de capacity-root;
    potten eerst en alles op oplopend id, zodat twee schrijvers nooit in
    omgekeerde volgorde op elkaar wachten. Aanroepen binnen een transactie.
    """
    from products.models import DoughPool
    from products.models import Product as ProductModel
    from products.services.dough_layer import active_pool_id_for

    potten: set[int] = set()
    roots: set[int] = set()
    for product in products:
        root = product.capacity_root
        pot = active_pool_id_for(root, tenant)
        if pot is not None:
            potten.add(pot)
        else:
            roots.add(root.pk)
    # tenant-unscoped: ids komen uit tenant-gescoopte producten en active_pool_id_for
    list(DoughPool.objects.select_for_update().filter(pk__in=potten).order_by("pk"))
    # tenant-unscoped: ids komen uit tenant-gescoopte producten
    list(ProductModel.objects.select_for_update().filter(pk__in=roots).order_by("pk"))
