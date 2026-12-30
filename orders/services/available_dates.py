# orders/services/available_dates.py
"""
Available pickup dates service.

Generates a list of available pickup dates based on Tenant cutoff_time
plus a fail-closed check ``is_pickup_date_available`` voor de checkout-
flow (raakt orders-domeinkennis: tenant cutoff + vacation + locatie
open_days). Verhuisd uit ``api/views/webshop_order_helpers.py`` in
Tier 3.2.8 omdat het hier logisch thuishoort en orders-tests de helper
nu rechtstreeks kunnen importeren.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from django.utils import timezone

from core.models import Tenant
from orders.models import PickupLocation
from orders.services.cutoff import _earliest_pickup_date, is_pickup_date_too_early

if TYPE_CHECKING:
    from products.models import Product

MAX_LOOKAHEAD = 120  # Safety limit to prevent infinite loops


def get_available_dates(
    cutoff_time: time | None,
    days_ahead: int = 90,
    open_days: list[int] | None = None,
    order_cutoff_days: int = 1,
    blocked_dates: set[date] | None = None,
    location: PickupLocation | None = None,
) -> list[date]:
    """
    Return available pickup dates based on order_cutoff_days and cutoff_time.

    Rules:
    - order_cutoff_days bepaalt hoeveel dagen van tevoren besteld moet worden
      (0 = zelfde dag, 1 = morgen, 2 = overmorgen, etc.)
    - cutoff_time bepaalt tot hoe laat op de dag ervoor dat geldt.
      Als het nu na cutoff_time is, schuift de start een extra dag op.
    - ALS open_days is ingesteld (niet leeg): filter op die weekdagen
    - ALS blocked_dates is ingesteld: filter die datums uit het resultaat
      (gesloten dagen, zie ``announcements.services.blocked_dates_for``)
    - ALS location is meegegeven: de extra open dagen van die locatie
      (``extra_open_days``) komen erbij, ook op een weekdag die anders dicht is.
      Cutoff, sluitingen en periode gelden er gewoon voor.
    - ALS location is meegegeven: filter op ``location.is_within_period``. Datums
      buiten de beschikbaarheidsperiode vallen stil weg, net als niet-open
      weekdagen; het zijn geen sluitingen en ze komen dus niet in blocked_dates.
    - Retourneert days_ahead datums vanaf de eerste beschikbare dag

    Args:
        cutoff_time: Cutoff tijd (bijv. 18:00). None = geen restrictie.
        days_ahead: Aantal dagen vooruit (default 90).
        open_days: ISO weekdays (1=Monday, 7=Sunday) when location is open.
                   Empty list or None = all days.
        order_cutoff_days: Minimaal aantal dagen van tevoren bestellen (default 1).
        blocked_dates: Geblokkeerde (gesloten) datums die wegvallen. None = geen.
        location: Afhaallocatie waarvan de beschikbaarheidsperiode geldt. None = geen.

    Returns:
        Lijst van date objecten, chronologisch.
    """
    now = timezone.localtime()
    # DRY: deelt earliest-date-berekening met `cutoff.is_cutoff_passed`.
    start = _earliest_pickup_date(now, cutoff_time, order_cutoff_days)

    dates = _collect_dates(start, days_ahead, open_days)
    if location is not None:
        dates = _with_extra_open_days(dates, location, start)

    if blocked_dates:
        dates = [d for d in dates if d not in blocked_dates]

    if location is not None and location.is_temporary:
        dates = [d for d in dates if location.is_within_period(d)]

    return dates


def _with_extra_open_days(dates: list[date], location: PickupLocation, start: date) -> list[date]:
    """Voeg de extra open dagen van ``location`` in, chronologisch en zonder dubbelen.

    Venster: vanaf de eerst mogelijke besteldag tot en met de laatste gewone datum
    (zonder gewone datums: ``MAX_LOOKAHEAD`` dagen). Geen query: de extra dagen
    staan op de locatie zelf.
    """
    if not location.extra_open_days:
        return dates
    end = dates[-1] if dates else start + timedelta(days=MAX_LOOKAHEAD - 1)
    extra = location.extra_days_between(start, end)
    if not extra:
        return dates
    return sorted(set(dates) | set(extra))


def _open_days_for_pickup_location(location: PickupLocation | None) -> list[int] | None:
    """Get open_days from a PickupLocation instance, or None."""
    if location and location.open_days:
        return list(location.open_days)
    return None


def is_pickup_date_available(
    pickup_date: date,
    pickup_location: PickupLocation | None,
    tenant: Tenant,
    cutoff_time: time | None,
    order_cutoff_days: int,
) -> bool:
    """Check if a pickup date is in the list of available dates.

    De effectieve `cutoff_time`/`order_cutoff_days` komen van de caller (via
    `get_effective_cutoff`), niet uit de tenant. `tenant` blijft nodig voor de
    gesloten dagen via `blocked_dates_for` (geen onderdeel van de cutoff-cascade).

    Fail-closed defense-in-depth voor de checkout: ook als de webshop-
    frontend een ongeldige datum doorlaat, faalt het hier alsnog. Datums buiten
    de beschikbaarheidsperiode van de locatie tellen als niet beschikbaar.
    """
    from announcements.services import blocked_dates_for

    open_days = _open_days_for_pickup_location(pickup_location)
    blocked = blocked_dates_for(tenant, pickup_location)
    available = get_available_dates(
        cutoff_time=cutoff_time,
        order_cutoff_days=order_cutoff_days,
        open_days=open_days,
        blocked_dates=set(blocked),
        location=pickup_location,
    )
    return pickup_date in available


def _collect_dates(
    start: date,
    days_ahead: int,
    open_days: list[int] | None,
) -> list[date]:
    """Collect candidate dates, optionally filtered by open_days."""
    if not open_days:
        return [start + timedelta(days=i) for i in range(days_ahead)]

    results: list[date] = []
    for i in range(MAX_LOOKAHEAD):
        candidate = start + timedelta(days=i)
        if candidate.isoweekday() not in open_days:
            continue
        results.append(candidate)
        if len(results) >= days_ahead:
            break

    return results


@dataclass(frozen=True)
class ProductBlock:
    """Eén product dat een bepaalde datum blokkeert (reden voor de frontend)."""

    name: str
    available_days: list[int]
    available_from: date | None = None


@dataclass(frozen=True)
class ProductConflict:
    """Per-product samenvatting: botst dit product met de rest van de kar?"""

    product_id: int
    name: str
    available_days: list[int]
    conflicts: bool
    available_from: date | None = None


@dataclass(frozen=True)
class ProductDateAvailability:
    """Resultaat van `product_availability_for_dates`.

    - ``available_dates``: kandidaat-datums waarop ALLE producten kunnen.
    - ``blocks_by_date``: per geblokkeerde datum de blokkerende producten.
    - ``product_conflicts``: per product of het botst met de rest van de kar.
    - ``cart_conflict``: er waren kandidaat-datums maar geen enkele werkt voor
      de hele kar (onmogelijke kar).
    """

    available_dates: list[date]
    blocks_by_date: dict[date, list[ProductBlock]]
    product_conflicts: list[ProductConflict]
    cart_conflict: bool = field(default=False)


def _effective_available_days(product: Product) -> list[int]:
    """Weekdagen die de beschikbaarheid bepalen, met variant->parent-overerving.

    Spiegelt `is_available_on`: een variant zonder eigen beschikbaarheidsvelden
    (geen from/until/days) erft de weekdagen van de parent. Zo tonen agenda-reden,
    mandje-regel en hint voor een variant de geerfde dagen i.p.v. een lege lijst.
    """
    has_own = (
        product.available_from is not None
        or product.available_until is not None
        or len(product.available_days) > 0
    )
    if not has_own and product.parent_id and product.parent is not None:
        return list(product.parent.available_days)
    return list(product.available_days)


def _effective_available_from(product: Product) -> date | None:
    """Eerste besteldag met dezelfde variant->parent-overerving als de weekdagen.

    Laat de kalender zeggen "te bestellen vanaf 1 december" in plaats van een kale
    rode dag (kerststol, nieuwsbrief 15 nov 2026).
    """
    has_own = (
        product.available_from is not None
        or product.available_until is not None
        or len(product.available_days) > 0
    )
    if not has_own and product.parent_id and product.parent is not None:
        return product.parent.available_from
    return product.available_from


def _dates_product_available(
    product: Product,
    candidate_dates: list[date],
    cutoff_time: time | None,
    order_cutoff_days: int,
    now: datetime,
) -> set[date]:
    """Datums waarop dit product kan, spiegelt `order_create` exact.

    Een datum valt af als `is_available_on` False is OF (alleen als het product
    een eigen besteltijd-ondergrens heeft) `is_pickup_date_too_early` True is.
    """
    product_min = product.effective_min_order_cutoff_days()
    available: set[date] = set()
    for d in candidate_dates:
        if not product.is_available_on(d):
            continue
        if product_min is not None and is_pickup_date_too_early(
            d, now, cutoff_time, order_cutoff_days, product_min
        ):
            continue
        available.add(d)
    return available


def _product_conflicts(
    products: list[Product],
    available_by_product: dict[int, set[date]],
    candidate_dates: list[date],
) -> list[ProductConflict]:
    """Bepaal per product of het op geen enkele dag samen met de rest kan.

    "Botst" (keuze 2B) = het product heeft een beperking (kan niet op alle
    kandidaat-datums) EN de doorsnede van zijn dagen met de gezamenlijke dagen
    van de rest van de kar is leeg. Een product zonder beperking botst nooit.
    """
    full = set(candidate_dates)
    conflicts: list[ProductConflict] = []
    for p in products:
        own = available_by_product[p.pk]
        has_restriction = own != full
        if not has_restriction:
            botst = False
        else:
            rest_intersection = set(full)
            for other in products:
                if other.pk != p.pk:
                    rest_intersection &= available_by_product[other.pk]
            botst = not (own & rest_intersection)
        conflicts.append(
            ProductConflict(
                product_id=p.pk,
                name=p.name,
                available_days=_effective_available_days(p),
                conflicts=botst,
                available_from=_effective_available_from(p),
            )
        )
    return conflicts


def product_availability_for_dates(
    products: list[Product],
    candidate_dates: list[date],
    cutoff_time: time | None,
    order_cutoff_days: int,
    now: datetime,
) -> ProductDateAvailability:
    """Bereken per datum de blokkades en per product het kar-conflict.

    Fail-closed: rekent puur op de meegegeven (tenant-scoped) producten en
    spiegelt de beschikbaarheidsregels van `order_create`. Producten worden 1x
    in Python doorlopen per datum (geen per-datum queryset, geen N+1).
    """
    available_by_product: dict[int, set[date]] = {
        p.pk: _dates_product_available(p, candidate_dates, cutoff_time, order_cutoff_days, now)
        for p in products
    }

    available_dates = [
        d for d in candidate_dates if all(d in available_by_product[p.pk] for p in products)
    ]

    blocks_by_date: dict[date, list[ProductBlock]] = {}
    for d in candidate_dates:
        blockers = [
            ProductBlock(
                name=p.name,
                available_days=_effective_available_days(p),
                available_from=_effective_available_from(p),
            )
            for p in products
            if d not in available_by_product[p.pk]
        ]
        if blockers:
            blocks_by_date[d] = blockers

    product_conflicts = _product_conflicts(products, available_by_product, candidate_dates)
    cart_conflict = bool(candidate_dates) and not available_dates

    return ProductDateAvailability(
        available_dates=available_dates,
        blocks_by_date=blocks_by_date,
        product_conflicts=product_conflicts,
        cart_conflict=cart_conflict,
    )


def locaties_voor_boeking(
    locations: list[PickupLocation], products: list[Product]
) -> list[PickupLocation]:
    """Afhaallocaties waar een boeking kan (boekmodus, docs/features/boeking-product.md).

    Contract: bestaat het mandje alleen uit boekingen, dan vallen locaties weg
    waarvan geen open dag samenvalt met de weekdagen waarop elke boeking kan. Een
    lege ``open_days`` (elke dag open) of een boeking zonder weekdagen beperkt
    niets. Een leeg, gewoon of gemengd mandje geeft de lijst ongewijzigd terug.
    Alleen weergave: de order-validatie blijft de harde muur. Geen queries (de
    producten zijn al geladen met hun parent).
    """
    if not products or not all(p.boeking_effectief for p in products):
        return list(locations)
    dagen = set(range(1, 8))
    for product in products:
        eigen = _effective_available_days(product)
        if eigen:
            dagen &= set(eigen)
    return [loc for loc in locations if not loc.open_days or dagen & set(loc.open_days)]
