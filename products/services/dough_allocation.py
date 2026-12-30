"""De kilo's van een venster verdelen over de leden van de pot.

De pot loopt niet op volgorde van binnenkomst leeg; elk product krijgt vooraf een
deel. Alleen met een verdeling kloppen de getallen in de webshop naast elkaar:
bij een gedeelde pot zou "nog 40 broden" en "nog 60 pistolets" tegelijk waar zijn
terwijl je ze niet allebei kunt kopen (beslissing 6).

**Naar verhouding van het weekgemiddelde.** Het aandeel van een lid is zijn
verwachte deeggewicht gedeeld door dat van alle leden samen, waarbij de
verwachting het gemiddelde is van wat er de afgelopen acht weken op dezelfde
weekdagen verkocht is. Acht weken is hetzelfde venster als de baseline-engine
(``RECENT_WINDOW_DAYS`` in ``forecasting/services/baseline.py``). Dezelfde
weekdagen, want een product dat vooral op zaterdag gaat, hoort geen groot deel
van de donderdagbak te krijgen.

**De volle pot wordt altijd uitgedeeld** (beslissing 10). Verwacht de historie
minder dan er in de pot zit, dan wordt er naar boven geschaald; verwacht hij
meer, naar beneden. Er is geen aparte buffer.

**Een lid zonder historie krijgt nul.** Dat is geen bug maar het ontwerp: zijn
eigen deel is per definitie op, dus hij mag meteen lenen van wat de anderen niet
gebruiken (de zachte schotten uit beslissing 8). Zo is een nieuw product gewoon
verkoopbaar zonder een tweede mechanisme ernaast. Heeft niemand historie, dan
krijgt iedereen nul en is de hele pot vrije ruimte; precies wat een nieuwe
bakkerij nodig heeft.

**Geen verbruik.** Wat er al besteld is hoort hier niet; dat telt de laag in de
engine. Deze module rekent alleen uit wie waar recht op heeft, en dat verandert
niet door binnenkomende bestellingen. Daarom mag het resultaat een dag bewaard
worden.

**Geen klok.** De historie hangt aan de afhaaldagen van het venster, niet aan
vandaag. Dezelfde pot en hetzelfde venster geven altijd dezelfde verdeling.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from django.core.cache import cache
from django.db.models import Q, Sum

from announcements.services import blocked_dates_for
from core.models import Tenant
from orders.models import OrderLine
from products.services.capacity_counting import COUNTABLE_STATUSES
from products.services.dough_stock import stock_pieces_per_pickup_date
from products.services.dough_weight import dough_grams_for_members

if TYPE_CHECKING:
    from collections.abc import Sequence

    from products.models import DoughPoolMember
    from products.services.dough_window import DoughWindow

HISTORY_WEEKS = 8
# Vangrail voor het doorschuiven langs gesloten weken: verder terug dan dit
# zoeken we niet naar open weekdagen. Ruim genoeg voor een lange vakantie,
# krap genoeg om niet in een ander seizoen te belanden.
MAX_HISTORY_LOOKBACK_WEEKS = 16
CACHE_TTL_SECONDS = 60 * 60 * 24  # een dag: de historie schuift per dag op
# Opgehoogd bij het meetellen van de extra-rij (sep 2026): de definitie van
# "verbruik" veranderde, dus een oude verdeling mag niet tot de TTL blijven staan.
_CACHE_PREFIX = "dough_alloc2"


class DoughAllocation(NamedTuple):
    """Het deel van de pot per product, in hele grammen.

    ``per_product`` bevat elk weegbaar lid, ook met een deel van nul. Een
    product-id in ``unweighable`` doet niet mee aan de verdeling: dat is een
    inrichtingsfout, geen deel van nul.
    """

    per_product: dict[int, int]
    total_grams: int
    unweighable: tuple[int, ...]


def _history_dates(window: DoughWindow, tenant_id: int) -> list[datetime.date]:
    """Dezelfde weekdagen als het venster, de afgelopen acht OPEN weken.

    Een tenant-brede sluiting (vakantie, feestdag met ``blocks_orders``) is geen
    nul-verkoopdag maar een dag die niet bestond: hij telt niet mee en het
    venster schuift een week verder terug, tot de vangrail. Zonder dit drukt een
    vakantie het venster van acht naar minder echte weken en rondt het startvak
    van een klein product af naar bijna niets.
    """
    earliest = min(window.pickup_dates) - datetime.timedelta(weeks=MAX_HISTORY_LOOKBACK_WEEKS)
    latest = max(window.pickup_dates) - datetime.timedelta(weeks=1)
    # Een ongeladen instantie volstaat: blocked_dates_for filtert alleen op de
    # pk. Scheelt een query in het webshop-lijst-budget.
    gesloten = blocked_dates_for(Tenant(pk=tenant_id), None, start=earliest, end=latest)
    dates: list[datetime.date] = []
    for day in window.pickup_dates:
        gevonden = 0
        for week in range(1, MAX_HISTORY_LOOKBACK_WEEKS + 1):
            if gevonden >= HISTORY_WEEKS:
                break
            kandidaat = day - datetime.timedelta(weeks=week)
            if kandidaat in gesloten:
                continue
            dates.append(kandidaat)
            gevonden += 1
    return dates


def _sold_per_product(
    product_ids: Sequence[int], dates: Sequence[datetime.date], tenant: Tenant
) -> dict[int, int]:
    """Verkochte stuks per product op *dates*, plus de extra-rijen van die dagen.

    Spiegelt de fulfilment-structuur van ``capacity_counting``: een order telt op
    ``pickup_date`` of op ``delivery_date`` en heeft er precies een van de twee
    (toonbank geen van beide, en die telt bewust niet mee uit de pot). Een OR en
    geen ``.exclude()``, want ``NOT (NULL IN (...))`` levert in SQL NULL op en
    zou bezorg-orders stil uit de telling laten vallen.

    Waarheids-contract: de uitkomst is verkocht PLUS de extra die de bakker die
    dagen voor de winkel bakte (``dough_stock``), dezelfde definitie van verbruik
    als de laag hanteert. Zonder de extra zou de winkelvoorraad het vak van een
    product opeten voordat er een klant is geweest.
    """
    if not product_ids or not dates:
        return {}
    rows = (
        OrderLine.objects.filter(
            Q(order__pickup_date__in=dates) | Q(order__delivery_date__in=dates),
            product_id__in=product_ids,
            order__tenant=tenant,
            order__status__in=COUNTABLE_STATUSES,
            # Een split-parent is audit-spoor, alleen zijn kinderen tellen
            # (docs/reference/ORDER_SPLIT_INVARIANTS.md).
            order__is_split_parent=False,
        )
        .values("product_id")
        .annotate(total=Sum("quantity"))
    )
    per_product = {row["product_id"]: row["total"] or 0 for row in rows}

    for (product_id, _dag), aantal in stock_pieces_per_pickup_date(
        tenant, product_ids, dates
    ).items():
        per_product[product_id] = per_product.get(product_id, 0) + aantal
    return per_product


def _largest_remainder(shares: dict[int, Decimal], total: int) -> dict[int, int]:
    """Verdeel *total* hele grammen naar rato van *shares*, som exact *total*.

    Eerst ieder zijn deel naar beneden afgerond, dan het restant een gram per
    lid weggeven, in volgorde van de grootste weggevallen fractie. Zo komt de
    som nooit boven de pot uit en gaat er ook geen gram verloren. Bij een gelijke
    fractie wint het laagste product-id, zodat dezelfde pot altijd dezelfde
    verdeling geeft.
    """
    if total <= 0 or not shares:
        return dict.fromkeys(shares, 0)

    weegschaal = sum(shares.values())
    if weegschaal <= 0:
        return dict.fromkeys(shares, 0)

    exact = {pk: (share / weegschaal) * total for pk, share in shares.items()}
    verdeeld = {pk: int(waarde) for pk, waarde in exact.items()}
    restant = total - sum(verdeeld.values())

    op_fractie = sorted(
        exact.items(),
        key=lambda paar: (-(paar[1] - int(paar[1])), paar[0]),
    )
    for pk, _fractie in op_fractie[:restant]:
        verdeeld[pk] += 1
    return verdeeld


def _fingerprint(window: DoughWindow, members: Sequence[DoughPoolMember]) -> str:
    """Sleutel-deel dat verandert zodra de inrichting verandert.

    Alles wat de verdeling bepaalt zit in de cache-sleutel, zodat een bakker die
    zijn pot bijstelt meteen de nieuwe verdeling ziet in plaats van tot morgen te
    wachten. Alleen de historie veroudert stil, en die vangt de dagelijkse TTL op.

    Bewust het BEREKENDE deeggewicht per lid en niet alleen het handmatige: dan
    tellen een gecorrigeerd stuksgewicht en een gewijzigd verliespercentage ook
    mee, en die veranderen de verdeling net zo goed. Het kost geen query (de
    caller levert de leden met hun relaties mee) en het onweegbare deel telt
    apart, want een lid dat weer weegbaar wordt verschuift alle andere delen.
    De afhaaldagen zitten erin omdat de historie daarop hangt: bedient dezelfde
    bak ineens andere dagen, dan is het een andere verdeling.
    """
    gewichten = dough_grams_for_members(members)
    leden = ";".join(f"{pid}:{grams}" for pid, grams in sorted(gewichten.grams.items()))
    onweegbaar = ",".join(str(pid) for pid in sorted(gewichten.unweighable))
    dagen = ",".join(dag.isoformat() for dag in window.pickup_dates)
    return f"{window.kilos}|{dagen}|{leden}|{onweegbaar}"


def allocation_for(
    window: DoughWindow,
    members: Sequence[DoughPoolMember],
    tenant: Tenant,
    *,
    use_cache: bool = True,
) -> DoughAllocation:
    """Het deel van de pot per product voor dit venster, in hele grammen.

    Roep dit met de leden van precies deze pot; ze worden niet opnieuw
    opgehaald, zodat de webshop-lijst zijn query-budget houdt. De tenant komt
    als object mee en niet als id: de extra-telling leest zijn leverdagen en de
    voorraad-vlag, en die opnieuw ophalen zou het budget van het publieke
    catalogus-endpoint per pot een query kosten.
    """
    key = (
        f"{_CACHE_PREFIX}:{tenant.pk}:{window.pool_id}:"
        f"{window.bake_date.isoformat()}:{_fingerprint(window, members)}"
    )
    if use_cache:
        gecacht: DoughAllocation | None = cache.get(key)
        if gecacht is not None:
            return gecacht

    allocatie = _compute_allocation(window, members, tenant)
    if use_cache:
        cache.set(key, allocatie, CACHE_TTL_SECONDS)
    return allocatie


def _compute_allocation(
    window: DoughWindow, members: Sequence[DoughPoolMember], tenant: Tenant
) -> DoughAllocation:
    """De verdeling zelf, zonder cache ertussen."""
    gewichten = dough_grams_for_members(members)
    if not gewichten.grams:
        return DoughAllocation(per_product={}, total_grams=0, unweighable=gewichten.unweighable)

    verkocht = _sold_per_product(
        list(gewichten.grams.keys()), _history_dates(window, tenant.pk), tenant
    )

    # Verwacht deeggewicht per lid: wat er gemiddeld verkocht is, maal wat een
    # stuk aan deeg kost. Delen door het aantal weken mag achterwege blijven,
    # want het gaat om de verhouding en die deler valt tegen elkaar weg.
    verwacht = {
        product_id: Decimal(verkocht.get(product_id, 0)) * grams
        for product_id, grams in gewichten.grams.items()
    }

    pot_grammen = int(window.grams)
    per_product = _largest_remainder(verwacht, pot_grammen)
    return DoughAllocation(
        per_product=per_product,
        total_grams=sum(per_product.values()),
        unweighable=gewichten.unweighable,
    )
