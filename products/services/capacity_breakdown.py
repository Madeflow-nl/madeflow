"""Breakdown van de capaciteitslagen per product op een fulfilment-datum.

Verhuisd uit ``availability.py`` (ruimte onder de backstop), zonder gedrag. De
breakdown laat de bakker zien *waarom* een product op een getal staat: welke laag
bindt (dag, week, periode, pot, voorraad) en wat elke laag eraan bijdraagt.

Waarheids-contract: ``get_capacity_breakdown(...).effective_available`` is exact
het getal dat ``get_availability`` voor dezelfde input geeft. De twee kleine
helpers ``week_bounds`` en ``_day_override_capacity`` wonen in ``availability``;
om een circulaire import te vermijden importeert deze module ze lazy (de
her-export van de breakdown-symbolen gebeurt onderaan ``availability``).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING

from products.models import PeriodCapacityLimit, Product
from products.services.capacity_counting import (
    geclaimd_in_range,
    geclaimd_split_on_override_days,
)
from products.services.dough_breakdown import PoolDetail
from products.services.dough_layer import LAYER_KIND, pool_layer_with_detail
from products.services.prepared_layer import LAYER_KIND as PREPARED_KIND
from products.services.prepared_layer import prepared_layer
from products.services.stock_layer import LAYER_KIND as STOCK_LAYER_KIND
from products.services.stock_layer import stock_layer

# Lagen die een handmatige dag-instelling NIET wegdrukt: een fysiek dak (kilo's
# deeg, stuks op de plank) of de bereide stand. Een dag-instelling kan daaronder
# alleen strenger zijn, nooit ruimer; de bereide stand vervangt de planning zelfs
# helemaal (zie ``_binding_entry``).
_FYSIEKE_LAGEN = frozenset({LAYER_KIND, STOCK_LAYER_KIND, PREPARED_KIND})

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class CapacityLayerInfo:
    """Eén cap-laag in de breakdown; ``capacity`` None = laag niet ingesteld."""

    kind: str  # "day_fixed" | "day_override" | "week" | "period" | "pool" | "stock"
    window_start: datetime.date
    window_end: datetime.date
    capacity: int | None
    ordered: int
    available: int | None
    binding: bool
    # PK van de PeriodCapacityLimit-rij (alleen kind "period"); nodig voor het
    # bewerk-pad, dat de volledige period_limits-lijst op id merget.
    period_id: int | None = None
    # Alleen voor week- en periode-lagen; None op de twee dag-rijen, waar het
    # onderscheid betekenisloos is (een dag kan zichzelf niet wegstrepen).
    #
    # ``ordered`` BEGRENST en laat de override-dagen weg; ``ordered_total``
    # INFORMEERT en telt ze mee. Op een venster zonder override-dagen zijn ze
    # gelijk. Gebruik nooit ``ordered_total`` om beschikbaarheid te bepalen.
    ordered_total: int | None = None
    # Hoeveel het werkelijke venstertotaal boven de cap uitkomt (0 = past nog,
    # None = laag zonder cap). Voedt de melding "hiermee kom je deze week op 37
    # terwijl je weekplan 11 is".
    exceeds_by: int | None = None
    # Alleen op de pot-rij: welke pot, welke bakken, en wat erin zit (kilo's).
    # Op elke andere laag None; de modal maakt de rij ermee bewerkbaar.
    pool: PoolDetail | None = None
    # Welk deel van ``ordered`` de extra uit de matrix is (winkelvoorraad), op de
    # dag-, week- en periodelaag; None op pot en voorraad. 0 met de schakelaar uit.
    extra: int | None = None


@dataclass(frozen=True)
class CapacityBreakdown:
    """Alle cap-lagen voor een product op een fulfilment-datum."""

    layers: list[CapacityLayerInfo]
    effective_available: int | None
    # PK van de capacity_root (parent bij een variant): de lagen leven op de
    # root, dus het bewerk-pad moet DAARNAAR schrijven, niet naar een variant-id.
    root_id: int
    # Het moment waarop het deeg van de bakdag vastgelegd werd, alleen gevuld als
    # er een ``prepared``-laag is. De modal toont "het deeg ligt vast sinds <dag>
    # <tijd>"; None betekent dat het deeg nog niet vastligt.
    prepared_since: datetime.datetime | None = None


# (kind, venster_start, venster_eind, capacity, ordered, period_id, ordered_total,
#  pool_detail, extra)
# ``ordered`` begrenst (zonder override-dagen), ``ordered_total`` informeert
# (met); None op de dag-rijen. ``pool_detail`` staat alleen op de pot-rij, ``extra``
# (deel van ``ordered``) alleen op de planningslagen.
_RawEntry = tuple[
    str,
    datetime.date,
    datetime.date,
    int | None,
    int,
    int | None,
    int | None,
    PoolDetail | None,
    int | None,
]


def _breakdown_entries(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
) -> list[_RawEntry]:
    """Ruwe breakdown-rijen per laag, met de dag-laag gesplitst.

    ``day_fixed``, ``day_override`` en ``week`` zijn altijd aanwezig (ook met
    capacity None); periodes alleen als hun venster *pickup_date* dekt. De voorraad
    is van *product* zelf, de rest van zijn root.
    """
    # Lazy import: ``week_bounds`` en ``_day_override_capacity`` wonen in
    # ``availability``, dat deze module onderaan her-exporteert. Lokaal importeren
    # houdt de module-afhankelijkheid eenrichting en sluit een cycle uit.
    from products.services.availability import _day_override_capacity, week_bounds

    root = product.capacity_root
    dag = geclaimd_in_range(root, pickup_date, pickup_date, tenant)
    override = _day_override_capacity(root, pickup_date, tenant)
    monday, sunday = week_bounds(pickup_date)
    # Twee getallen per planningslaag: de eerste BEGRENST (override-dagen
    # weggestreept, zodat effective_available exact get_availability blijft), de
    # tweede INFORMEERT (wat er werkelijk in het venster staat).
    week, week_tot = geclaimd_split_on_override_days(root, monday, sunday, tenant)
    dag_venster = (pickup_date, pickup_date)
    entries: list[_RawEntry] = [
        ("day_fixed", *dag_venster, root.daily_capacity, dag.totaal, None, None, None, dag.extra),
        ("day_override", *dag_venster, override, dag.totaal, None, None, None, dag.extra),
        ("week", monday, sunday, root.weekly_capacity, week.totaal)
        + (None, week_tot.totaal, None, week.extra),
    ]
    covering = PeriodCapacityLimit.objects.filter(
        product=root,
        start_date__lte=pickup_date,
        end_date__gte=pickup_date,
        tenant=tenant,
    ).values_list("pk", "start_date", "end_date", "capacity")
    for pl_id, start, end, cap in covering:
        limiting, total = geclaimd_split_on_override_days(root, start, end, tenant)
        entries.append(
            ("period", start, end, cap, limiting.totaal, pl_id, total.totaal, None, limiting.extra)
        )

    # De bereide stand als rij: ligt het deeg van de bakdag vast, dan is DAT het
    # dak (besteld plus winkel-extra op het vastlegmoment), net als in
    # ``_layers_for_root``, dat dan alleen bereid + voorraad teruggeeft. De
    # planningslagen hierboven blijven als informatieve rijen staan (de modal dimt
    # ze), maar ``_binding_entry`` laat ze niet meer binden. De stand is van
    # *product* zelf, net als de voorraad.
    bereid = prepared_layer(product, pickup_date, tenant)
    if bereid is not None:
        _kind, cap, ordered, start, end = bereid
        entries.append((PREPARED_KIND, start, end, cap, ordered, None, None, None, None))

    # De pot als extra rij: de bakker moet kunnen zien dat een product op een
    # getal staat omdat het deeg op is en niet omdat iemand een limiet vergat.
    # Read-only in de modal; de kilo's staan op het pot-scherm (een knop, een
    # plek).
    pool = pool_layer_with_detail(root, pickup_date, tenant)
    if pool is not None:
        _kind, cap, ordered, start, end = pool.layer
        entries.append(("pool", start, end, cap, ordered, None, None, pool.detail, None))

    # En de voorraad als rij, om dezelfde reden: uitverkocht omdat de plank leeg
    # is leest anders als een vergeten limiet. De stand zelf wordt op het product
    # gezet (een plek), dus ook deze rij is read-only in de modal.
    voorraad = stock_layer(product, tenant)
    if voorraad is not None:
        _kind, cap, ordered, start, end = voorraad
        entries.append((STOCK_LAYER_KIND, start, end, cap, ordered, None, None, None, None))
    return entries


def _binding_entry(entries: list[_RawEntry]) -> tuple[int | None, int | None]:
    """Kies ``(bindende entry-index, effectief available)`` zoals de engine rekent.

    Hoogste voorrang: ligt het deeg vast (``prepared``-laag aanwezig), dan tellen
    alleen de bereide stand en de voorraad, net als ``_layers_for_root`` dat dan
    [bereid, voorraad] teruggeeft en planning en pot kortsluit. De overige rijen
    blijven in de breakdown staan maar binden niet (de modal dimt ze).

    Zonder bereide stand geldt de gewone voorrangsregel: bestaat de override-rij,
    dan verdringt die week en periode, maar niet de fysieke lagen (pot, voorraad);
    die blijven altijd meedoen (identiek aan ``_layers_for_root``). Van de
    overgebleven lagen wint de laagste ``max(0, capacity - ordered)`` in de
    volgorde dag, week, periode, pot, voorraad (identiek aan ``_binding_layer``).
    ``(None, None)`` als geen laag een cap heeft.
    """
    active: list[tuple[int, int, int]] = []  # (entry-index, capacity, ordered)
    if any(entry[0] == PREPARED_KIND and entry[3] is not None for entry in entries):
        # Deeg vast: alleen bereide stand en voorraad binden nog.
        active.extend(
            (idx, entry[3], entry[4])
            for idx, entry in enumerate(entries)
            if entry[0] in {PREPARED_KIND, STOCK_LAYER_KIND} and entry[3] is not None
        )
        if not active:
            return None, None
        availables = [max(0, cap - ordered) for _idx, cap, ordered in active]
        effective = min(availables)
        return active[availables.index(effective)][0], effective

    day_fixed, day_override = entries[0], entries[1]
    if day_override[3] is not None:
        # Voorrangsregel plus de uitzondering voor de pot: de dag-instelling
        # verdringt week en periode, maar nooit de kilo's (beslissing 3).
        active.append((1, day_override[3], day_override[4]))
        active.extend(
            (idx, entry[3], entry[4])
            for idx, entry in enumerate(entries)
            if entry[0] in _FYSIEKE_LAGEN and entry[3] is not None
        )
    else:
        if day_fixed[3] is not None:
            active.append((0, day_fixed[3], day_fixed[4]))
        active.extend(
            (idx, cap, ordered)
            for idx, (_kind, _s, _e, cap, ordered, *_rest) in enumerate(entries[2:], start=2)
            if cap is not None
        )
    if not active:
        return None, None
    availables = [max(0, cap - ordered) for _idx, cap, ordered in active]
    effective = min(availables)
    return active[availables.index(effective)][0], effective


def get_capacity_breakdown(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
) -> CapacityBreakdown:
    """Alle cap-lagen voor *product* op *pickup_date*, met de bindende laag gemarkeerd.

    Waarheids-contract: ``effective_available`` is exact het getal dat
    ``get_availability`` voor dezelfde input geeft (None = onbeperkt).
    ``binding`` staat op precies één laag zodra er een cap actief is, en op de
    override-rij (niet de vaste dag-rij) wanneer een override bestaat.
    Capacity 0 komt door als 0 (uitverkocht), nooit als None.

    Ligt het deeg van de bakdag vast, dan is er een rij kind ``prepared`` (de
    stand: gemaakt, besteld, vrij); die bindt (of de voorraad, als die lager is)
    en de planningslagen en de pot blijven informatief mee — net zoals de webshop
    en het dagpaneel rekenen (``_layers_for_root`` kort dan planning en pot kort).

    Week- en periode-lagen dragen naast ``ordered`` (begrenzend) ook
    ``ordered_total`` (werkelijk, inclusief override-dagen) en ``exceeds_by``,
    zodat de modal kan melden dat de bakker boven zijn plan uitkomt zonder zelf
    te tellen. ``available`` en ``effective_available`` blijven op ``ordered``
    gebaseerd; ``ordered_total`` begrenst nooit iets.
    """
    root = product.capacity_root
    entries = _breakdown_entries(product, pickup_date, tenant)
    binding_idx, effective = _binding_entry(entries)
    layers = [
        CapacityLayerInfo(
            kind=kind,
            window_start=start,
            window_end=end,
            capacity=cap,
            ordered=ordered,
            available=None if cap is None else max(0, cap - ordered),
            binding=idx == binding_idx,
            period_id=pl_id,
            ordered_total=total,
            exceeds_by=None if (cap is None or total is None) else max(0, total - cap),
            pool=pool,
            extra=extra,
        )
        for idx, (kind, start, end, cap, ordered, pl_id, total, pool, extra) in enumerate(entries)
    ]
    # Alleen als het deeg vastligt: het vastlegmoment voor de "deeg ligt vast
    # sinds"-melding. Eén leesquery, en alleen op dit pad (niet bij een gewone
    # breakdown zonder bereide stand). Lazy import: production hangt aan products.
    prepared_since = None
    if any(layer.kind == PREPARED_KIND for layer in layers):
        from production.services.bereide_stand import vastgelegde_bereiding

        bereiding = vastgelegde_bereiding(tenant, pickup_date)
        prepared_since = bereiding.vastlegmoment if bereiding is not None else None
    return CapacityBreakdown(
        layers=layers,
        effective_available=effective,
        root_id=root.pk,
        prepared_since=prepared_since,
    )
