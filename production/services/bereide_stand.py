"""Het baktotaal vastleggen op het vastlegmoment van een bereiding.

Op het vastlegmoment wordt per product en verkoopdatum besteld plus
winkel-extra als ``BereidStand`` geschreven. Dat gebeurt een keer per
bereiding: de marker ``BereidingVastlegging`` maakt elke latere run een
no-op. Zie ``docs/features/winkelpot.md``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Final

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.models import Tenant
from production.models import (
    BereidingsGroep,
    BereidingVastlegging,
    BereidStand,
    StockProduction,
)
from production.services.bereiding import Bereiding, groep_voor, verkoopdatums_rond
from production.services.bereiding_uit_deegpot import volg_deegpotten
from production.services.order_scope import relevant_production_order_lines
from products.models import DoughPoolMember, Product

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import date, datetime

# Kassaverkoop: komt uit het gebakken brood en claimt geen deeg vooraf.
KASSA: Final = "counter"


def bestelde_aantallen(
    tenant: Tenant, date_from: date, date_to: date
) -> dict[tuple[int, date], int]:
    """Bestelde stuks per product en verkoopdatum, zonder kassaverkoop.

    Zelfde bron als de productiecontext; kassaverkoop valt af omdat die uit
    het gebakken brood komt en geen deeg vooraf claimt.
    """
    rijen = (
        relevant_production_order_lines(tenant=tenant, date_from=date_from, date_to=date_to)
        .exclude(order__fulfilment_type=KASSA)
        .values("product_id", "order__production_date")
        .annotate(aantal=Sum("quantity"))
    )
    return {(r["product_id"], r["order__production_date"]): r["aantal"] for r in rijen}


def winkel_extra(tenant: Tenant, date_from: date, date_to: date) -> dict[tuple[int, date], int]:
    """Winkel-extra per product en verkoopdatum, met de filters van de baklijst."""
    rijen = (
        StockProduction.objects.filter(tenant=tenant, production_date__range=(date_from, date_to))
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        .values_list("product_id", "production_date", "quantity")
    )
    return {(product_id, dag): aantal for product_id, dag, aantal in rijen}


def leg_vast(tenant: Tenant, bereiding: Bereiding) -> bool:
    """Schrijf de standen voor een bereiding; ``False`` als dat al gebeurd was.

    De groepsrij wordt gelockt, zodat twee gelijktijdige runs niet allebei
    schrijven. De aanroeper bepaalt of het vastlegmoment is bereikt.
    """
    # audit: geen gebruikersactie - vastleggen gebeurt op de klok (cron of eerste lezer)
    if not bereiding.verkoopdatums:
        return False
    with transaction.atomic():
        BereidingsGroep.objects.select_for_update().get(tenant=tenant, pk=bereiding.groep.pk)
        _marker, nieuw = BereidingVastlegging.objects.get_or_create(
            tenant=tenant,
            groep=bereiding.groep,
            bereidingsdatum=bereiding.bereidingsdatum,
        )
        if not nieuw:
            return False
        van, tot = bereiding.verkoopdatums[0], bereiding.verkoopdatums[-1]
        totalen: dict[tuple[int, date], int] = defaultdict(int)
        for sleutel, aantal in bestelde_aantallen(tenant, van, tot).items():
            totalen[sleutel] += aantal
        for sleutel, aantal in winkel_extra(tenant, van, tot).items():
            totalen[sleutel] += aantal
        dagen = set(bereiding.verkoopdatums)
        uit_deeg = deegpot_producten(tenant)
        BereidStand.objects.bulk_create(
            BereidStand(tenant=tenant, product_id=product_id, verkoopdatum=dag, aantal=aantal)
            for (product_id, dag), aantal in totalen.items()
            if dag in dagen and aantal > 0 and product_id in uit_deeg
        )
        return True


def deegpot_producten(tenant: Tenant) -> set[int]:
    """Producten die uit een actieve deegpot komen: alleen die krijgen een stand.

    Een stand zegt "het deeg is op". Zoetwaren uit de vriezer en droogwaren uit
    de voorraad komen niet uit dat deeg; een stand zou ze na het vastleggen op
    uitverkocht zetten terwijl er gewoon genoeg is. Lidmaatschap staat op de
    root, dus een variant telt mee via zijn parent.
    """
    leden = set(
        DoughPoolMember.objects.filter(tenant=tenant, pool__is_active=True).values_list(
            "product_id", flat=True
        )
    )
    if not leden:
        return set()
    varianten = Product.objects.filter(tenant=tenant, parent_id__in=leden).values_list(
        "pk", flat=True
    )
    return leden | set(varianten)


def vastgelegde_bereiding(
    tenant: Tenant, verkoopdatum: date, nu: datetime | None = None
) -> Bereiding | None:
    """Geef de bereiding van ``verkoopdatum`` als haar deeg vastligt, anders ``None``.

    Is het vastlegmoment bereikt maar ontbreken de standen (gemiste taak), dan
    worden ze hier alsnog geschreven. Liggen ze er al, dan kost dit een leesquery
    en geen lock: deze functie zit op het leespad van de webshop.
    """
    bereiding = groep_voor(tenant, verkoopdatum)
    if bereiding is None or not bereiding.ligt_vast(nu or timezone.now()):
        return None
    al_vast = BereidingVastlegging.objects.filter(
        tenant=tenant, groep=bereiding.groep, bereidingsdatum=bereiding.bereidingsdatum
    ).exists()
    if not al_vast:
        leg_vast(tenant, bereiding)
    return bereiding


def leg_openstaande_vast(nu: datetime | None = None) -> int:
    """Leg voor elke bakkerij vast wat vast hoort te liggen; geef het aantal nieuwe.

    Bedoeld voor de periodieke taak. Kijkt per actieve groep naar de bereiding
    van deze week en slaat bereidingen over waarvan alle verkoopdagen voorbij zijn.
    """
    # audit: geen gebruikersactie - periodieke taak, schrijft alleen via leg_vast
    moment = nu or timezone.now()
    vandaag = timezone.localdate(moment)
    nieuw = 0
    # Bewust over alle bakkerijen: eerst de dagen gelijktrekken met de deegpotten.
    for tenant in Tenant.objects.filter(  # tenant-unscoped
        bereiding_actief=True, dough_pool_enabled=True
    ):
        volg_deegpotten(tenant)
    # Bewust over alle bakkerijen: de taak loopt elke bakkerij met een groep na.
    groepen = BereidingsGroep.objects.filter(
        actief=True, tenant__bereiding_actief=True
    ).select_related(
        "tenant"
    )  # tenant-unscoped
    for groep in groepen:
        for verkoopdatum in verkoopdatums_rond(groep, vandaag):
            bereiding = groep_voor(groep.tenant, verkoopdatum)
            if bereiding is None or not bereiding.ligt_vast(moment):
                continue
            if bereiding.verkoopdatums[-1] < vandaag:
                continue
            if leg_vast(groep.tenant, bereiding):
                nieuw += 1
    return nieuw


def winkel_na_vastleggen(
    tenant: Tenant, bakdag: date, producten: Sequence[Product]
) -> dict[int, int] | None:
    """De winkel-extra zoals de baklijst hem nu toont, voor een dag die vastligt.

    ``None`` als het deeg voor *bakdag* niet vastligt: de extra is dan gewoon de
    opgeslagen waarde. Anders per product met een stand: totaal min besteld.
    Grendelt eerst de rijen waarop een bestelling wacht, zodat het aanpassen
    van de extra en een gelijktijdige bestelling elkaar niet kruisen.
    """
    # audit: geen gebruikersactie - leest en grendelt voor zet_extra, die logt
    from core.constants import PRODUCTION_OVERVIEW_STATUSES
    from products.services.prepared_layer import bereide_ruimte, grendel_voor_schrijven

    if vastgelegde_bereiding(tenant, bakdag) is None:
        return None
    grendel_voor_schrijven(producten, tenant)
    ruimte = bereide_ruimte(
        [p.pk for p in producten], bakdag, tenant, statuses=PRODUCTION_OVERVIEW_STATUSES
    )
    return {pk: per_dag[bakdag].totaal - per_dag[bakdag].besteld for pk, per_dag in ruimte.items()}


def zet_winkel_na_vastleggen(
    tenant: Tenant, product: Product, bakdag: date, oud: int | None, nieuw: int
) -> None:
    """Verwerk een nieuwe winkel-extra in de stand van een dag die vastligt.

    Met een stand schuift die mee met het verschil: de bakker zegt hoeveel hij
    voor de winkel wil, het totaal volgt. Zonder stand (*oud* ``None``: er was op
    het vastlegmoment niets gepland) ontstaat er een van besteld plus de extra.
    """
    # audit: geen gebruikersactie - interne stap van zet_extra, die logt
    if oud is None:
        if nieuw <= 0:
            return
        besteld = bestelde_aantallen(tenant, bakdag, bakdag).get((product.pk, bakdag), 0)
        BereidStand.objects.update_or_create(
            tenant=tenant,
            product=product,
            verkoopdatum=bakdag,
            defaults={"aantal": besteld + nieuw},
        )
        return
    stand = BereidStand.objects.get(tenant=tenant, product=product, verkoopdatum=bakdag)
    stand.aantal = max(0, stand.aantal + nieuw - oud)
    stand.save(update_fields=["aantal", "updated_at"])
