"""Availability service: single source of truth for product capacity logic.

Een product kan op vijf lagen beperkt zijn: per dag (``daily_capacity`` +
``DailyCapacityOverride``), per week (``weekly_capacity``, ma-zo), voor een
eenmalig datum-bereik (``PeriodCapacityLimit``), door de deegpot
(``dough_layer.py``) en door de voorraad (``stock_layer.py``). De laatste twee
zijn fysieke daken en leven in een eigen module; dit bestand hangt ze alleen in.

VOORRANGSREGEL (jul 2026): bestaat er voor de fulfilment-datum een
``DailyCapacityOverride``, dan is DAT de enige actieve laag; week en periode
gelden die dag niet. Bestaat die niet, dan is het effectief beschikbare aantal
het MINIMUM over alle lagen die een cap hebben. Lagen zonder cap tellen niet
mee; geen enkele cap -> onbeperkt (``None``).

De handmatige dag-instelling is praktijkwaarheid ("er staan er 30, het gaat
hard") en die hoort te winnen van planningswaarheid. Zie
``docs/features/voorraadlimiet-per-periode.md``.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from products.models import DailyCapacityOverride, DoughPool, PeriodCapacityLimit, Product
from products.services import leescache

# De `X as X`-vormen zijn expliciete re-exports: bestaande callers importeren ze
# al uit deze module (recurring_orders, products.services). Ruff/isort wil zulke
# re-exports in een eigen statement, vandaar de opgesplitste blokken.
from products.services.capacity_counting import (
    COUNTABLE_STATUSES as COUNTABLE_STATUSES,
)
from products.services.capacity_counting import (
    aggregate_ordered_per_root,
    aggregate_ordered_per_root_per_date,
    carve_override_days,
    ordered_excluding_override_days,
    override_dates_per_root,
)
from products.services.capacity_counting import (
    get_ordered_quantity as get_ordered_quantity,
)
from products.services.capacity_counting import (
    get_ordered_quantity_in_range as get_ordered_quantity_in_range,
)
from products.services.dough_layer import (
    LAYER_KIND,
    EigenBijdrage,
    PoolLayer,
    active_pool_id_for,
    bulk_dough_pool_layers,
    dough_pool_layer,
)
from products.services.prepared_layer import bulk_prepared_layers, prepared_layer
from products.services.stock_layer import LAYER_KIND as STOCK_LAYER_KIND
from products.services.stock_layer import bulk_stock_layers, houdt_voorraad_muur, stock_layer

# Lagen die een handmatige dag-instelling NIET wegdrukt: allebei een fysiek dak
# (kilo's deeg, stuks op de plank). Een dag-instelling kan daaronder alleen
# strenger zijn, nooit ruimer.
_FYSIEKE_LAGEN = frozenset({LAYER_KIND, STOCK_LAYER_KIND})

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class AvailabilityInfo:
    """Capaciteits-snapshot voor een product op een ophaaldatum.

    ``capacity`` en ``ordered`` horen bij de *bindende* laag: de dag-laag zodra
    er een handmatige dag-instelling staat, anders de laag met het laagste
    resterende aantal. Zo geldt altijd ``capacity - ordered == available``.
    ``binding_kind`` benoemt die laag ("day" | "week" | "period"); None alleen
    bij legacy-callers die zonder kinds construeren.
    """

    capacity: int
    ordered: int
    available: int
    low_stock: bool
    is_sold_out: bool
    binding_kind: str | None = None
    # Alleen gevuld voor een product uit een deegpot. De webshop heeft het nodig
    # om te kunnen rekenen wat er van de bak overblijft zodra de klant andere
    # producten uit diezelfde bak in zijn mandje legt; die producten delen een
    # plafond, dus het aantal van de een verlaagt dat van de ander.
    pool_id: int | None = None
    pool_grams_per_piece: Decimal | None = None
    pool_free_grams: Decimal | None = None


def week_bounds(d: datetime.date) -> tuple[datetime.date, datetime.date]:
    """Return ``(maandag, zondag)`` van de kalenderweek waarin *d* valt."""
    monday = d - datetime.timedelta(days=d.weekday())
    sunday = monday + datetime.timedelta(days=6)
    return monday, sunday


def _day_override_capacity(
    root: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
) -> int | None:
    """Return de handmatige dag-instelling voor *root* op *pickup_date*, of ``None``.

    ``None`` betekent "geen dag-instelling gezet", niet "onbeperkt": een override
    van 0 komt door als 0 (uitverkocht die dag). Dit is het signaal waar de
    voorrangsregel op draait, dus lees het nooit af aan de capaciteits-waarde
    alleen (``get_capacity`` geeft 20 terug of dat nu de vaste daglimiet of een
    override is).
    """
    cache = leescache.actief()
    if cache is not None and cache.dekt(tenant, (pickup_date,)):
        return cache.dag_instellingen(root.pk).get(pickup_date)
    override: int | None = (
        DailyCapacityOverride.objects.filter(product=root, date=pickup_date, tenant=tenant)
        .values_list("capacity", flat=True)
        .first()
    )
    return override


def get_capacity(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
) -> int | None:
    """Return effectieve DAG-capaciteit voor *product* op *pickup_date*.

    Override > product standaard. ``None`` = onbeperkt (op dag-niveau).
    """
    root = product.capacity_root
    override = _day_override_capacity(root, pickup_date, tenant)
    if override is not None:
        return override
    return root.daily_capacity


def _binding_layer(layers: list[tuple[str, int, int]]) -> tuple[str, int, int]:
    """Kies uit ``(kind, capacity, ordered)``-lagen die met het laagste available."""
    return min(layers, key=lambda layer: max(0, layer[1] - layer[2]))


def _availability_info(
    root: Product,
    layers: list[tuple[str, int, int]],
    pool_info: PoolLayer | None = None,
) -> AvailabilityInfo | None:
    """Bouw een snapshot uit de actieve ``(kind, capacity, ordered)``-lagen.

    ``None`` als er geen laag met een cap is (onbeperkt).
    """
    if not layers:
        return None
    kind, capacity, ordered = _binding_layer(layers)
    available = max(0, capacity - ordered)
    return AvailabilityInfo(
        capacity=capacity,
        ordered=ordered,
        available=available,
        low_stock=0 < available <= root.low_stock_threshold,
        is_sold_out=available == 0,
        binding_kind=kind,
        pool_id=pool_info.pool_id if pool_info else None,
        pool_grams_per_piece=pool_info.grams_per_piece if pool_info else None,
        pool_free_grams=pool_info.free_grams if pool_info else None,
    )


def _dekkende_periodes(
    root: Product, pickup_date: datetime.date, tenant: Tenant
) -> list[tuple[datetime.date, datetime.date, int]]:
    """De bereik-limieten van *root* die *pickup_date* dekken, als ``(start, eind, cap)``.

    In de voorspelling een query per root voor alle dagen samen (``leescache``),
    daarbuiten een query per aanroep zoals altijd.
    """
    if leescache.actief() is None:
        return list(
            PeriodCapacityLimit.objects.filter(
                product=root,
                start_date__lte=pickup_date,
                end_date__gte=pickup_date,
                tenant=tenant,
            ).values_list("start_date", "end_date", "capacity")
        )
    alle = leescache.onthouden(
        ("periodes", tenant.pk, root.pk),
        lambda: list(
            PeriodCapacityLimit.objects.filter(product=root, tenant=tenant).values_list(
                "start_date", "end_date", "capacity"
            )
        ),
    )
    return [(start, end, cap) for start, end, cap in alle if start <= pickup_date <= end]


def _layers_for_root(
    root: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    include_pool: bool = True,
    include_planning: bool = True,
    include_holds: bool = True,
    eigen: EigenBijdrage | None = None,
    vak_als_plafond: bool = True,
    voorraad_van: Product | None = None,
) -> list[tuple[str, int, int, datetime.date, datetime.date]]:
    """Per actieve laag ``(kind, capacity, ordered, venster_start, venster_eind)``.

    ``kind`` is "day" | "week" | "period" | "pool" | "stock". Het venster is nodig
    voor het edit-pad: de eigen order-bijdrage wordt alleen afgetrokken van een
    laag waarvan het venster de huidige order-datum bevat.

    Voorrangsregel: bestaat er een handmatige dag-instelling voor *pickup_date*,
    dan vallen de week- en periodelaag weg en blijft de dag-laag over. De twee
    FYSIEKE lagen blijven daar wel bij: de kilo's deeg en de stuks op de plank
    zijn het dak, en een plafond per product kan daaronder alleen strenger zijn,
    nooit ruimer (beslissing 3 in ``docs/features/deegcap-automatisch.md``).
    Zonder die uitzondering zou een bakker die een losse dag bijstelt de pot of
    de voorraad ongemerkt uitschakelen en meer verkopen dan er is.

    De voorraadlaag (van ``voorraad_van``, standaard de root) heeft een onbegrensd
    venster: stuks op de plank, elke order-datum hoort erbij. Zie ``stock_layer.py``.
    """
    layers: list[tuple[str, int, int, datetime.date, datetime.date]] = []
    voorraad = stock_layer(voorraad_van or root, tenant)
    bereid = prepared_layer(voorraad_van or root, pickup_date, tenant)
    if bereid is not None:  # het deeg ligt vast: dat vervangt planning en pot
        return [laag for laag in (bereid, voorraad) if laag is not None]

    if not include_planning:
        # Alleen de fysieke daken. Het edit-pad gebruikt dit voor een order van
        # vandaag of eerder: de PLANNING is dan niet meer aan de orde (het brood
        # ligt er al), maar wat er fysiek is blijft gelden.
        pool_only = (
            dough_pool_layer(
                root, pickup_date, tenant, session_key, include_holds=include_holds, eigen=eigen
            )
            if include_pool
            else None
        )
        return [laag for laag in (pool_only, voorraad) if laag is not None]

    override = _day_override_capacity(root, pickup_date, tenant)
    if override is not None:
        day_layer = (
            "day",
            override,
            get_ordered_quantity(root, pickup_date, tenant),
            pickup_date,
            pickup_date,
        )
        pool_only = (
            dough_pool_layer(
                root,
                pickup_date,
                tenant,
                session_key,
                include_holds=include_holds,
                eigen=eigen,
                vak_als_plafond=vak_als_plafond,
            )
            if include_pool
            else None
        )
        fysiek = [laag for laag in (pool_only, voorraad) if laag is not None]
        return [day_layer, *fysiek]

    if root.daily_capacity is not None:
        layers.append(
            (
                "day",
                root.daily_capacity,
                get_ordered_quantity(root, pickup_date, tenant),
                pickup_date,
                pickup_date,
            )
        )

    if root.weekly_capacity is not None:
        monday, sunday = week_bounds(pickup_date)
        layers.append(
            (
                "week",
                root.weekly_capacity,
                ordered_excluding_override_days(root, monday, sunday, tenant),
                monday,
                sunday,
            )
        )

    for start, end, cap in _dekkende_periodes(root, pickup_date, tenant):
        layers.append(
            (
                "period",
                cap,
                ordered_excluding_override_days(root, start, end, tenant),
                start,
                end,
            )
        )

    pool_layer = (
        dough_pool_layer(
            root,
            pickup_date,
            tenant,
            session_key,
            include_holds=include_holds,
            eigen=eigen,
            vak_als_plafond=vak_als_plafond,
        )
        if include_pool
        else None
    )
    if pool_layer is not None:
        layers.append(pool_layer)

    if voorraad is not None:
        layers.append(voorraad)
    return layers


def _min_available(
    layers: list[tuple[str, int, int, datetime.date, datetime.date]],
    exclude_qty: int = 0,
    exclude_date: datetime.date | None = None,
    exclude_date_is_override: bool = False,
) -> int | None:
    """Min available over de lagen. ``None`` als er geen laag met cap is.

    ``exclude_qty`` wordt afgetrokken van de telling van elke laag waarvan het
    venster ``exclude_date`` bevat (edit-pad: eigen order-bijdrage eenmalig
    wegnemen, ook over week/bereik wanneer de order in dat venster valt).

    ``exclude_date_is_override``: is ``exclude_date`` een dag met een eigen
    dag-instelling, dan is de eigen bijdrage al door de carve-out uit de week- en
    periodetelling (``ordered``) verwijderd. Op die lagen mag hij dan NIET nog een
    keer worden afgetrokken, anders laat het edit-pad een order die van een
    override-dag naar een andere dag in dezelfde week schuift over het weekplan
    heen (fail-open, gevonden bij de koude blik). De dag-laag zelf telt de eigen
    bijdrage wel gewoon mee, dus daar blijft de aftrek staan.

    Dat geldt uitsluitend voor week en periode, want alleen die twee kennen de
    carve-out. De POT telt zijn verbruik over de afhaaldagen van zijn eigen bak
    en streept daar geen override-dagen weg; zijn eigen bijdrage moet er dus wel
    af. Zonder dat onderscheid weigert een no-op-wijziging (zes broden blijven
    zes) op een dag met een handmatige instelling.
    """
    if not layers:
        return None
    values: list[int] = []
    for kind, cap, ordered, start, end in layers:
        in_window = exclude_date is not None and start <= exclude_date <= end
        # Alleen de POT heeft zijn aftrek al binnenin verwerkt, op de bak die het
        # deeg droeg; nog een keer aftrekken gaf kilo's terug uit een bak die deze
        # dag niet bedient (fail-open). De voorraadlaag telt platte stuks, dus zijn
        # eigen bijdrage moet hier gewoon van "besteld" af.
        already_carved = kind == LAYER_KIND or (
            exclude_date_is_override and kind in {"week", "period"}
        )
        excl = exclude_qty if (in_window and not already_carved) else 0
        values.append(max(0, cap - max(0, ordered - excl)))
    return min(values)


def _effective_availability(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
) -> AvailabilityInfo | None:
    """Effectief snapshot voor een enkel product: de lagen van zijn root plus zijn voorraad.

    Volgt de voorrangsregel via ``_layers_for_root``.
    """
    root = product.capacity_root
    layers = _layers_for_root(root, pickup_date, tenant, session_key, voorraad_van=product)
    return _availability_info(root, [(kind, cap, ordered) for kind, cap, ordered, _s, _e in layers])


def get_availability(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
) -> int | None:
    """Return effectief beschikbaar aantal. ``None`` = onbeperkt.

    Staat er een handmatige dag-instelling voor *pickup_date*, dan is dat de
    enige laag die telt; anders het minimum over de actieve lagen.
    """
    info = _effective_availability(product, pickup_date, tenant, session_key)
    return None if info is None else info.available


def get_effective_available(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    exclude_qty: int = 0,
    exclude_date: datetime.date | None = None,
    *,
    include_pool: bool = True,
    include_planning: bool = True,
    vak_als_plafond: bool = True,
) -> int | None:
    """Effectief beschikbaar voor het edit-pad, met eigen order-bijdrage eruit.

    ``exclude_qty`` (de huidige eigen order-regels op deze root) wordt afgetrokken
    van elke laag wiens venster ``exclude_date`` (de huidige order-datum) bevat.

    ``include_planning=False`` laat de drie instelbare lagen (dag, week, bereik)
    weg en houdt alleen de fysieke daken over. Voor een order van vandaag of
    eerder is de planning niet meer aan de orde, maar wat er fysiek ligt wel.

    ``include_pool=False`` laat de deegpot buiten beschouwing. Dat is geen gat:
    het bewerk-pad toetst de pot als groep, omdat daar ook het deeg van ANDERE
    regels uit dezelfde order vrijkomt. Een per-product-aftrek ziet dat niet en
    zou de bakker onterecht tegenhouden.
    Was ``exclude_date`` een override-dag, dan is die bijdrage al uit de week- en
    periodetelling gecarved en wordt hij daar niet nog eens afgetrokken.
    """
    root = product.capacity_root
    # De pot rekent zijn eigen aftrek zelf uit: alleen daar is bekend uit WELKE
    # bak het teruggegeven deeg komt, en of die bak de nieuwe dag wel bedient.
    eigen = (
        EigenBijdrage(date=exclude_date, qty_per_root={root.pk: exclude_qty})
        if exclude_date is not None and exclude_qty
        else None
    )
    layers = _layers_for_root(
        root,
        pickup_date,
        tenant,
        include_pool=include_pool,
        include_planning=include_planning,
        eigen=eigen,
        vak_als_plafond=vak_als_plafond,
        voorraad_van=product,
    )
    exclude_is_override = (
        exclude_date is not None and _day_override_capacity(root, exclude_date, tenant) is not None
    )
    return _min_available(layers, exclude_qty, exclude_date, exclude_is_override)


def _bulk_carved_window_totals(
    searchable_pks: list[int],
    root_pks: list[int],
    windows: list[tuple[datetime.date, datetime.date]],
    tenant: Tenant,
    root_id_for_product: dict[int, int],
) -> dict[tuple[datetime.date, datetime.date], dict[int, int]]:
    """Besteld per root per venster, met de override-dagen van die root weggestreept.

    Waarheids-contract: geeft per venster hetzelfde getal als
    ``ordered_excluding_override_days`` voor elke afzonderlijke root.

    Query-budget: 1 telling per uniek venster plus twee vaste queries voor de
    carve-out (de override-datums en de telling per ``(root, datum)``). Blijft
    dus O(1) in het aantal producten.
    """
    unique_windows = list(dict.fromkeys(windows))
    if not unique_windows:
        return {}
    span_start = min(start for start, _end in unique_windows)
    span_end = max(end for _start, end in unique_windows)
    dates_per_root = override_dates_per_root(root_pks, span_start, span_end, tenant)
    carve_dates = sorted({day for days in dates_per_root.values() for day in days})
    per_root_date = aggregate_ordered_per_root_per_date(
        searchable_pks, carve_dates, tenant, root_id_for_product
    )

    totals: dict[tuple[datetime.date, datetime.date], dict[int, int]] = {}
    for start, end in unique_windows:
        raw = aggregate_ordered_per_root(searchable_pks, start, end, tenant, root_id_for_product)
        totals[(start, end)] = carve_override_days(raw, start, end, dates_per_root, per_root_date)
    return totals


def _root_has_any_cap(
    root: Product,
    rpk: int,
    period_limits_per_root: dict[int, list[tuple[datetime.date, datetime.date, int]]],
    overrides: dict[int, int],
) -> bool:
    """True als de root op enige laag een cap heeft (dag, dag-override, week, bereik)."""
    return (
        root.daily_capacity is not None
        or root.weekly_capacity is not None
        or rpk in period_limits_per_root
        or rpk in overrides
    )


def _bulk_layers_for_root(
    root: Product,
    overrides: dict[int, int],
    day_ordered: dict[int, int],
    week_ordered: dict[int, int],
    period_limits_per_root: dict[int, list[tuple[datetime.date, datetime.date, int]]],
    window_ordered: dict[tuple[datetime.date, datetime.date], dict[int, int]],
    pool_layers: dict[int, PoolLayer] | None = None,
    voorraad_layer: tuple[str, int, int] | None = None,
    bereid_layer: tuple[str, int, int] | None = None,
) -> list[tuple[str, int, int]]:
    """Actieve ``(kind, capacity, ordered)``-lagen voor een root uit de bulk-aggregaten.

    Zelfde voorrangsregel als ``_layers_for_root``: staat de root in *overrides*,
    dan is de dag-laag de enige INSTELBARE laag; de fysieke lagen (pot, voorraad)
    blijven er altijd bij. ``rpk in overrides`` en niet ``overrides.get(rpk)``,
    want een override van 0 is een geldige instelling.

    *week_ordered* en *window_ordered* zijn al gecarved aangeleverd (override-dagen
    weggestreept). *voorraad_layer* is die van het gevraagde product zelf.
    """
    rpk = root.pk
    if bereid_layer is not None:  # het deeg ligt vast: alleen dat en de plank tellen
        return [laag for laag in (bereid_layer, voorraad_layer) if laag is not None]
    layers: list[tuple[str, int, int]] = []
    pool_info = (pool_layers or {}).get(rpk)
    pool_layer = pool_info.layer if pool_info is not None else None
    fysiek = [laag for laag in (pool_layer, voorraad_layer) if laag is not None]
    if rpk in overrides:
        # De fysieke lagen blijven er ook hier bij: de kilo's en de stuks op de
        # plank zijn het dak, een dag-instelling kan daaronder alleen strenger
        # zijn (beslissing 3, zie _layers_for_root).
        return [("day", overrides[rpk], day_ordered.get(rpk, 0)), *fysiek]
    if root.daily_capacity is not None:
        layers.append(("day", root.daily_capacity, day_ordered.get(rpk, 0)))
    if root.weekly_capacity is not None:
        layers.append(("week", root.weekly_capacity, week_ordered.get(rpk, 0)))
    for start, end, cap in period_limits_per_root.get(rpk, []):
        layers.append(("period", cap, window_ordered.get((start, end), {}).get(rpk, 0)))
    layers.extend(fysiek)
    return layers


def get_bulk_availability(
    product_ids: list[int],
    pickup_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    vak_als_plafond: bool = True,
) -> dict[int, AvailabilityInfo | None]:
    """Batch-availability per product, met dezelfde voorrangsregel als het single-pad.

    Query-budget is O(1) in het aantal producten: vaste aggregates voor dag,
    week en per dekkend bereik-venster, niet per product.
    """
    if not product_ids:
        return {}

    # Query 1: gevraagde producten + parents
    # tenant-unscoped: pk-lijst uit tenant-scoped queryset
    products = Product.objects.filter(pk__in=product_ids).select_related("parent")
    product_map: dict[int, Product] = {p.pk: p for p in products}

    root_map: dict[int, Product] = {}
    for pid in product_ids:
        prod = product_map.get(pid)
        if prod is not None:
            root = prod.capacity_root
            root_map[root.pk] = root

    if not root_map:
        return dict.fromkeys(product_ids)

    # Query 2: dekkende bereik-limieten voor alle roots (1 query)
    period_limits_per_root: dict[int, list[tuple[datetime.date, datetime.date, int]]] = {}
    distinct_windows: set[tuple[datetime.date, datetime.date]] = set()
    covering_rows = PeriodCapacityLimit.objects.filter(
        product_id__in=root_map.keys(),
        start_date__lte=pickup_date,
        end_date__gte=pickup_date,
        tenant=tenant,
    ).values_list("product_id", "start_date", "end_date", "capacity")
    for rpk, start, end, cap in covering_rows:
        period_limits_per_root.setdefault(rpk, []).append((start, end, cap))
        distinct_windows.add((start, end))

    # Query 3: dag-overrides voor ALLE roots (vóór de cap-bepaling: een override
    # zonder vaste limiet is óók een cap, anders veegt de matrix het cijfer weg)
    overrides = dict(
        DailyCapacityOverride.objects.filter(
            product_id__in=root_map.keys(), date=pickup_date, tenant=tenant
        ).values_list("product_id", "capacity")
    )

    # De pool-lagen voor de hele lijst in een vast aantal queries: een berekening
    # per product zou hier een N+1 op een publiek endpoint zijn.
    pool_layers = bulk_dough_pool_layers(
        list(root_map.values()), pickup_date, tenant, session_key, vak_als_plafond=vak_als_plafond
    )
    # Idem voor de voorraadlaag, per gevraagd product (een variant heeft een eigen pot).
    stock_layers = bulk_stock_layers(list(product_map.values()), tenant)
    bereid = bulk_prepared_layers(list(product_map.values()), pickup_date, tenant)
    roots_met_voorraad = {product_map[p].capacity_root.pk for p in (*stock_layers, *bereid)}

    # Roots met een cap op enige laag (dag, dag-override, week, bereik, pot of voorraad)
    roots_with_cap = {
        rpk: root
        for rpk, root in root_map.items()
        if rpk in pool_layers
        or rpk in roots_met_voorraad
        or _root_has_any_cap(root, rpk, period_limits_per_root, overrides)
    }
    if not roots_with_cap:
        return dict.fromkeys(product_ids)

    # Query 4: varianten van de roots-met-cap in 1 batch (geen per-root query)
    root_id_for_product: dict[int, int] = {rpk: rpk for rpk in roots_with_cap}
    # tenant-unscoped: varianten van tenant-scoped capacity-roots
    variant_rows = Product.objects.filter(
        parent_id__in=roots_with_cap.keys(), is_archived=False
    ).values_list("pk", "parent_id")
    for vpk, parent_id in variant_rows:
        root_id_for_product[vpk] = parent_id
    searchable_pks = list(root_id_for_product.keys())

    # Query 5: dag-telling. Hier NIET carven: de dag-laag is op een override-dag
    # juist de override zelf, dus die verkopen horen er wel degelijk vanaf.
    day_ordered = aggregate_ordered_per_root(
        searchable_pks, pickup_date, pickup_date, tenant, root_id_for_product
    )

    # Query 6..: week- en bereik-tellingen, met de override-dagen weggestreept.
    week_window = week_bounds(pickup_date)
    has_week_cap = any(root.weekly_capacity is not None for root in roots_with_cap.values())
    windows: list[tuple[datetime.date, datetime.date]] = []
    if has_week_cap:
        windows.append(week_window)
    windows.extend(sorted(distinct_windows))
    carved = _bulk_carved_window_totals(
        searchable_pks, list(roots_with_cap), windows, tenant, root_id_for_product
    )

    week_ordered: dict[int, int] = carved.get(week_window, {}) if has_week_cap else {}
    window_ordered = {window: carved.get(window, {}) for window in distinct_windows}

    result: dict[int, AvailabilityInfo | None] = {}
    for pid in product_ids:
        prod = product_map.get(pid)
        if prod is None:
            result[pid] = None
            continue
        root = prod.capacity_root
        rpk = root.pk
        if rpk not in roots_with_cap:
            result[pid] = None
            continue

        layers = _bulk_layers_for_root(
            root,
            overrides,
            day_ordered,
            week_ordered,
            period_limits_per_root,
            window_ordered,
            pool_layers,
            stock_layers.get(pid),
            bereid.get(pid),
        )
        result[pid] = _availability_info(root, layers, pool_layers.get(rpk))
    return result


def check_and_reserve(
    product: Product,
    pickup_date: datetime.date,
    tenant: Tenant,
    requested_qty: int,
    session_key: str | None = None,
    *,
    vak_als_plafond: bool = True,
    vergrendel: bool = True,
) -> tuple[bool, int | None]:
    """Check of *requested_qty* past binnen het effectief beschikbare; race-safe.

    De grendel zit op de rij die de voorraad draagt. Voor een product zonder pot
    is dat de ``capacity_root`` Product-rij (niet de per-dag override-rij): een
    week- of bereik-limiet deelt zijn pot over meerdere dagen, dus een
    per-dag-lock zou twee bestellingen op verschillende dagen binnen dezelfde
    week niet serialiseren.

    Voor een pool-lid volstaat die productrij niet, want de kilo's zijn van de
    pot en niet van het product: twee klanten die tegelijk verschillende
    producten uit dezelfde pot kopen, locken dan verschillende rijen, lezen
    allebei dezelfde vrije ruimte en gaan er samen overheen. Daarom valt de
    grendel bij een lidmaatschap op de ``DoughPool``-rij. Dat serialiseert alle
    leden van die ene pot met elkaar en laat andere potten en losse producten
    ongemoeid; een globale lock is het uitdrukkelijk niet.

    Vastgehouden deeg telt hier NIET mee: dit is de muur, en een hold is advies.
    De teller trekt hem wel af, zodat een klant geen getal ziet dat een ander op
    dat moment in handen heeft.

    ``vergrendel=False`` is de voorspelling (``orders/services/passende_dag.py``):
    dezelfde rekensom zonder transactie en zonder grendel, want er wordt niets
    geschreven. Het schrijfpad laat de vlag op de default staan.

    Returns ``(ok, available)``; ``available`` is ``None`` als er geen limiet is.
    """
    root = product.capacity_root
    pool_id = active_pool_id_for(root, tenant)

    # Snelpad: geen enkele cap-laag → altijd ok, geen lock nodig. Een pool-lid en
    # een artikel met voorraad-muur horen hier nooit langs: hun plafond hangt aan
    # de pot respectievelijk aan de plank, niet aan hun eigen cap-velden, en
    # zonder deze regels glipt precies dat product ongecontroleerd door.
    if (
        pool_id is None
        and not houdt_voorraad_muur(product, tenant)
        and prepared_layer(product, pickup_date, tenant) is None
        and root.daily_capacity is None
        and root.weekly_capacity is None
    ):
        if leescache.actief() is not None:
            # De voorspelling: zelfde vraag, uit de cache van dit verzoek.
            has_override = _day_override_capacity(root, pickup_date, tenant) is not None
            has_period = bool(_dekkende_periodes(root, pickup_date, tenant))
        else:
            has_override = DailyCapacityOverride.objects.filter(
                product=root, date=pickup_date, tenant=tenant
            ).exists()
            has_period = PeriodCapacityLimit.objects.filter(
                product=root,
                start_date__lte=pickup_date,
                end_date__gte=pickup_date,
                tenant=tenant,
            ).exists()
        if not has_override and not has_period:
            return (True, None)

    def _toets() -> tuple[bool, int | None]:
        # De muur telt alleen wat er echt besteld is. Vastgehouden deeg is advies
        # (zie dough_pool_layer): telde het hier mee, dan kon iemand die niets
        # koopt de verkoop stilleggen door deeg vast te houden.
        available = _min_available(
            _layers_for_root(
                root,
                pickup_date,
                tenant,
                session_key,
                include_holds=False,
                vak_als_plafond=vak_als_plafond,
                voorraad_van=product,
            )
        )
        if available is None:
            return (True, None)
        return (requested_qty <= available, available)

    if not vergrendel:
        return _toets()
    with transaction.atomic():
        _lock_capacity_row(root, pool_id)
        return _toets()


def _lock_capacity_row(root: Product, pool_id: int | None) -> DoughPool | Product:
    """Grendel de rij waarop gelijktijdige reserveringen moeten wachten.

    De pot als die er is, anders de capacity-root van het product; nooit allebei,
    zodat er maar een lock-volgorde bestaat en er geen deadlock tussen twee
    bestellingen kan ontstaan. Geeft de gegrendelde rij terug, zodat vast te
    leggen is waar de grendel viel: sqlite laat ``FOR UPDATE`` weg, dus uit de
    SQL alleen valt dat niet af te lezen.
    """
    if pool_id is not None:
        # tenant-unscoped: rij-lock op meegegeven capacity-root of tenant-gescoopte active_pool_id_for; geen ID uit verzoek.
        pot: DoughPool = DoughPool.objects.select_for_update().get(pk=pool_id)
        return pot
    # tenant-unscoped: rij-lock op meegegeven capacity-root of tenant-gescoopte active_pool_id_for; geen ID uit verzoek.
    locked_root: Product = Product.objects.select_for_update().get(pk=root.pk)
    return locked_root


# Her-export (LIM-0): de breakdown-symbolen wonen sinds de verhuizing in
# ``capacity_breakdown``, maar bestaande callers (``products.services``,
# ``api.views.product_mgmt``, tests) importeren ze uit deze module. De import
# staat onderaan, na ``week_bounds`` en ``_day_override_capacity``, zodat
# ``capacity_breakdown`` die twee helpers lazy kan gebruiken zonder een
# circulaire import op moduleniveau.
from products.services.capacity_breakdown import (  # noqa: E402
    CapacityBreakdown as CapacityBreakdown,
)
from products.services.capacity_breakdown import (  # noqa: E402
    CapacityLayerInfo as CapacityLayerInfo,
)
from products.services.capacity_breakdown import (  # noqa: E402
    get_capacity_breakdown as get_capacity_breakdown,
)
