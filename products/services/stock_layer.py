"""De voorraad als extra plafond-laag in de beschikbaarheids-engine.

De vier bestaande lagen (dag, week, bereik, deegpot) tellen per tijdvenster op de
fulfilment-datum. Deze laag telt iets anders: hoeveel stuks er fysiek liggen. Een
broodmes op de plank is er maar een keer, of de klant hem nu voor vandaag of voor
volgende week bestelt.

**Twee vragen, een telkern.** De productie-matrix vraagt "wat ligt er nu" en telt
tot vandaag met ``REVENUE_STATUSES``. Deze laag vraagt "wat is er nog vrij" en
telt door tot in de toekomst met ``COUNTABLE_STATUSES``. Allebei lopen ze door
``bulk_voorraad_delen`` (``production/services/stock_estimate.py``), met de
statussen en de horizon als parameters. Een tweede telling ernaast zou binnen een
half jaar een tweede waarheid zijn.

Waarom die twee verschillen:

- **Horizon tot ver in de toekomst.** Een bestelling voor volgende week claimt het
  mes nu al; telde de laag alleen tot vandaag, dan verkocht de winkel hetzelfde
  mes twee keer.
- **Wacht-op-betaling telt mee**, net als bij de andere cap-lagen. Zo'n
  bestelling houdt het artikel vast zolang hij leeft; vervalt hij, dan geeft
  ``orders/management/commands/cancel_expired_orders.py`` het mes vanzelf terug.

**Het anker blijft bij vandaag.** De stand ankert op de laatste telling t/m
vandaag, niet t/m de horizon: een correctie die in de toekomst staat mag de stand
van nu niet bepalen.

**De muur hangt aan de PRODUCT-opt-in** (``Product.houd_voorraad``), niet aan de
recept-opt-in. Anders zouden alle bestaande maak-artikelen er van de ene op de
andere dag een verkoopblokkade bij krijgen die niemand gevraagd heeft: recept-
opt-in blijft inzicht, product-opt-in is inzicht plus muur.

**De pot hangt aan het product zelf**, bij een variant dus aan de variant (sinds
28 sep 2026, zie ``docs/features/voorraad-ingekochte-artikelen.md`` "Voorraad per
variant"). Een kilozak en een zakje van 250 g zijn fysiek andere dingen; een
gedeelde pot zonder weging telde vier kilozakken plus tien zakjes als 14 en
verkocht dan een vijfde kilozak. Een product = een pot = een ijkpunt. De andere
cap-lagen (deeg, dag, productie) blijven op de ``capacity_root``.

**Onbegrensd venster in het laag-tuple.** Het edit-pad van ``_min_available``
trekt de eigen order-bijdrage alleen af van een laag waarvan het venster de
order-datum bevat. Voor deze laag is elke datum die van hemzelf, dus het venster
loopt van ``date.min`` tot ``date.max``. Zou het venster begrensd zijn, dan kwam
een wijziging van vijf naar vijf zichzelf tegen.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, NamedTuple

from django.utils import timezone

from production.services.stock_estimate import Voorraaddelen, bulk_voorraad_delen
from products.services.capacity_counting import COUNTABLE_STATUSES

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from core.models import Tenant
    from products.models import Product
    from products.services.availability import AvailabilityInfo

LAYER_KIND = "stock"

# Het venster van deze laag: elke order-datum valt erbinnen, zodat het edit-pad
# de eigen bijdrage altijd terugkrijgt.
_WINDOW_START = datetime.date.min
_WINDOW_END = datetime.date.max


def houdt_voorraad_muur(product: Product, tenant: Tenant) -> bool:
    """Of dit artikel een voorraad-MUUR heeft: bakkerij-vlag aan en product-opt-in aan.

    Bewust twee schakelaars. ``Tenant.voorraad_actief`` is de bakkerij-brede
    keuze om uberhaupt voorraad bij te houden; ``Product.houd_voorraad`` is de
    keuze per artikel. Staat een van beide uit, dan is er geen plafond uit de
    voorraad, en dus ook geen plafond van nul. De vlag staat op het product zelf,
    ook bij een variant.
    """
    return bool(getattr(tenant, "voorraad_actief", False)) and product.houd_voorraad


def _delen_voor(
    product_pks: Sequence[int], tenant: Tenant, vandaag: datetime.date
) -> dict[int, Voorraaddelen]:
    """De stand per product, met de twee knoppen die de muur van de matrix scheiden.

    Elk product is zijn eigen pot (``{pk: [pk]}``): een variant telt alleen zijn
    eigen inleg, verkoop en ijkpunt.

    ``statuses``: wacht-op-betaling telt mee, want zo'n bestelling houdt het
    artikel vast zolang hij leeft. ``tot``: de horizon loopt door tot in de
    toekomst, want een bestelling voor volgende week claimt het mes nu al.
    ``tel_openstaand_op_teldag``: ook wat op de teldag al besteld was maar nog
    niet is afgehaald, is niet meer vrij; het ligt er nog, dus de matrix telt het
    juist niet af, maar de muur wel.
    """
    return bulk_voorraad_delen(
        tenant,
        {pk: [pk] for pk in product_pks},
        vandaag,
        tot=_WINDOW_END,
        statuses=COUNTABLE_STATUSES,
        tel_openstaand_op_teldag=True,
    )


def _laag(delen: Voorraaddelen) -> tuple[str, int, int]:
    """Het engine-contract ``(kind, capaciteit, besteld)`` uit de twee helften.

    Bewust niet het verschil alvast uitrekenen: de engine trekt zelf af en het
    edit-pad mag ``besteld`` verlagen met de eigen bijdrage van de order die
    bewerkt wordt.
    """
    return (LAYER_KIND, delen.beschikbaar_gemaakt, delen.geclaimd)


def voorraad_delen(
    product: Product, tenant: Tenant, vandaag: datetime.date | None = None
) -> Voorraaddelen:
    """De stand van dit artikel als FEIT, los van de vraag of er een muur aan hangt.

    ``stock_layer`` geeft None zodra de bakkerij-vlag uit staat, want dan is er
    geen plafond. Maar "hoeveel ligt er" blijft dan gewoon beantwoordbaar, en
    schrijfpaden hebben dat antwoord nodig: hing hun vergelijking aan de laag, dan
    zou elke opslag met de vlag uit denken dat er niets ligt en de voorraad nullen.
    """
    return _delen_voor([product.pk], tenant, vandaag or timezone.localdate())[product.pk]


def stock_layer(
    product: Product,
    tenant: Tenant,
    vandaag: datetime.date | None = None,
) -> tuple[str, int, int, datetime.date, datetime.date] | None:
    """De voorraad-laag voor dit product, of None als de voorraad niet meedoet.

    None betekent geen plafond uit de voorraad: de bakkerij-vlag staat uit of dit
    artikel houdt geen voorraad bij. In beide gevallen blijven de bestaande lagen
    precies wat ze waren.

    Een negatieve stand (de kassa mag doorverkopen) komt hier als een capaciteit
    die lager ligt dan het geclaimde aantal; ``_min_available`` kapt dat af op
    nul, zodat de webshop nooit onder nul belooft.
    """
    if not houdt_voorraad_muur(product, tenant):
        return None
    kind, capaciteit, besteld = _laag(voorraad_delen(product, tenant, vandaag))
    return (kind, capaciteit, besteld, _WINDOW_START, _WINDOW_END)


def bulk_stock_layers(
    products: Sequence[Product],
    tenant: Tenant,
    vandaag: datetime.date | None = None,
) -> dict[int, tuple[str, int, int]]:
    """De voorraad-laag per product voor een hele lijst, in een begrensd aantal queries.

    Waarheids-contract: dezelfde laag als ``stock_layer`` per product, maar het
    query-budget hangt af van het aantal verschillende telrondes en niet van het
    aantal producten. De webshop-catalogus kan anders niet zonder N+1 op een
    publiek endpoint (Tripwire query-budget). Producten zonder muur ontbreken in
    de uitkomst; dat betekent geen plafond uit de voorraad.
    """
    meedoeners = [product.pk for product in products if houdt_voorraad_muur(product, tenant)]
    if not meedoeners:
        return {}
    delen = _delen_voor(meedoeners, tenant, vandaag or timezone.localdate())
    return {pk: _laag(deel) for pk, deel in delen.items()}


def bulk_stock_availability(
    products: Sequence[Product], tenant: Tenant
) -> dict[int, AvailabilityInfo]:
    """Voorraadstatus zonder datum per product, voor een webshop die geen dag vraagt.

    Dunne vertaling van ``bulk_stock_layers`` naar ``AvailabilityInfo`` met dezelfde
    rekenregel als de catalogus met datum (``_availability_info``): beschikbaar =
    max(0, voorraad - besteld), uitverkocht bij 0, laag onder de drempel van het
    product. Geen tweede telling. Producten zonder voorraadmuur ontbreken (geen
    plafond uit de voorraad). Dag-, week- en deegpotlagen tellen hier niet; die
    toetst ``create_order`` op de verzenddag (docs/features/verzenden-per-post.md).
    """
    # audit: geen gebruikersactie - readonly berekening voor de catalogus
    from products.services.availability import _availability_info

    lagen = bulk_stock_layers(products, tenant)
    per_pk = {product.pk: product for product in products}
    uitkomst: dict[int, AvailabilityInfo] = {}
    for pk, laag in lagen.items():
        info = _availability_info(per_pk[pk], [laag])
        if info is not None:
            uitkomst[pk] = info
    return uitkomst


def aantallen_per_pot(regels: Iterable[tuple[Product, int]]) -> dict[int, tuple[Product, int]]:
    """Tel gevraagde aantallen op per voorraadpot: het product zelf, ook bij een variant.

    De tegenhanger van de per-root-optelling die de andere cap-lagen gebruiken.
    Een kilozak en een zakje van dezelfde koffie tellen hier dus apart.
    """
    per_pot: dict[int, tuple[Product, int]] = {}
    for product, aantal in regels:
        _product, eerder = per_pot.get(product.pk, (product, 0))
        per_pot[product.pk] = (product, eerder + aantal)
    return per_pot


class Voorraadtekort(NamedTuple):
    """Een pot waar meer uit gevraagd wordt dan er vrij is."""

    product: Product
    naam: str
    gevraagd: int
    beschikbaar: int


def weergavenaam(product: Product) -> str:
    """Naam met variant erbij ("Colombia 1 kg"), zodat een melding de juiste zak noemt."""
    if product.parent_id is not None and product.parent is not None and product.variant_name:
        return f"{product.parent.name} {product.variant_name}"
    return product.name


def voorraad_tekorten(
    per_pot: dict[int, tuple[Product, int]],
    tenant: Tenant,
    *,
    eigen: dict[int, int] | None = None,
    ook_roots: bool = False,
) -> list[Voorraadtekort]:
    """De potten uit ``per_pot`` waar het gevraagde aantal niet meer vrij is.

    Waarheids-contract: dezelfde rekensom als de engine (``_min_available``) voor
    de voorraad-laag, met ``eigen`` als de eigen order-bijdrage per pot die het
    edit-pad terugkrijgt. Het venster van deze laag is onbegrensd, dus die
    bijdrage komt altijd terug, ook bij een datum-verschuiving.

    Standaard alleen de potten die NIET hun eigen capacity-root zijn (varianten):
    voor een root toetst de engine de voorraad al samen met de andere lagen
    (``stock_layer`` in ``_layers_for_root``). Twee keer toetsen gaf een dubbele
    melding. ``ook_roots=True`` voor paden zonder engine-toets (alleen-fysiek).

    Query-budget: die van ``bulk_stock_layers``, ongeacht het aantal potten.
    """
    potten = [p for p, _q in per_pot.values() if ook_roots or p.parent_id is not None]
    lagen = bulk_stock_layers(potten, tenant)
    tekorten: list[Voorraadtekort] = []
    for pk, (product, gevraagd) in sorted(per_pot.items()):
        laag = lagen.get(pk)
        if laag is None:
            continue
        _kind, capaciteit, geclaimd = laag
        beschikbaar = max(0, capaciteit - max(0, geclaimd - (eigen or {}).get(pk, 0)))
        if gevraagd > beschikbaar:
            tekorten.append(Voorraadtekort(product, weergavenaam(product), gevraagd, beschikbaar))
    return tekorten
