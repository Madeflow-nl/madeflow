"""Cutoff-helper voor order-edit en checkout: pure functies, geen DB.

`is_cutoff_passed(pickup_date, now, cutoff_time, order_cutoff_days)` is de
single-source-of-truth voor "mag deze pickup_date nog gewijzigd worden gegeven
de bestelgrens". De effectieve cutoff wordt door de caller geresolved via
`pricing.services.get_effective_cutoff` en doorgegeven; deze functie leest geen
tenant meer direct. Wordt gebruikt door:

- `OrderEditService.can_edit()` (zie `orders/services/order_edit.py`)
- `available_dates.get_available_dates()` (via `_earliest_pickup_date`)

Fail-closed: zonder `cutoff_time` (None) is er geen tijd-grens; dan returnt
`is_cutoff_passed` `False` (alleen status-check telt elders).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta


def _earliest_pickup_date(now: datetime, cutoff_time: time | None, order_cutoff_days: int) -> date:
    """Bepaal de eerste pickup-datum die nog beschikbaar is op moment `now`.

    Pure functie: gegeven huidige tijd, cutoff-tijd en aantal dagen vooraf,
    return de vroegste datum waarop een nieuwe pickup nog kan worden ingepland.

    Volgorde:
    1. Start = vandaag + `order_cutoff_days`
    2. Als nu na `cutoff_time` is op de dag van het bestellen, schuif een dag op
       (de cutoff voor die dag is verstreken).
    """
    earliest = now.date() + timedelta(days=order_cutoff_days)
    if cutoff_time is not None and now.time() >= cutoff_time:
        earliest += timedelta(days=1)
    return earliest


def is_cutoff_passed(
    pickup_date: date | None,
    now: datetime,
    cutoff_time: time | None,
    order_cutoff_days: int,
) -> bool:
    """Return True als de bestel-cutoff verstreken is voor deze pickup_date.

    De effectieve `cutoff_time`/`order_cutoff_days` komen van de caller (via
    `get_effective_cutoff`), niet uit de tenant. Fail-closed: zonder
    `cutoff_time` (None) is er geen tijd-grens; deze functie returnt dan altijd
    `False`. De status-check in `OrderEditService.can_edit` blijft dan de enige rem.

    Zonder `pickup_date` (None, bv. een bezorgorder) is er geen ophaal-cutoff om
    te toetsen; deze functie returnt dan `False`, net als bij een ontbrekende
    `cutoff_time`. De status-check blijft de enige rem.
    """
    if pickup_date is None:
        return False
    if cutoff_time is None:
        return False
    earliest = _earliest_pickup_date(now, cutoff_time, order_cutoff_days)
    return pickup_date < earliest


def is_pickup_date_too_early(
    pickup_date: date | None,
    now: datetime,
    cutoff_time: time | None,
    order_cutoff_days: int,
    product_min_days: int | None,
) -> bool:
    """Return True als `pickup_date` te vroeg is gegeven de product-ondergrens.

    De effectieve besteltijd voor dit product is `max(order_cutoff_days,
    product_min_days)`: de product-ondergrens verlengt de context-besteltijd,
    maar verkort hem nooit (None = geen ondergrens). De "te-vroeg"-berekening
    deelt `_earliest_pickup_date` met `is_cutoff_passed`, zodat het cutoff_time-
    gedrag (na cutoff = een dag opschuiven) identiek is.

    Fail-closed: een hogere `order_cutoff_days` of `product_min_days` laat juist
    minder datums door; ontbrekende ondergrens valt terug op de context-dagen.

    Zonder `pickup_date` (None, bv. een bezorgorder) is er geen ophaal-floor om
    te toetsen; deze functie returnt dan `False`, consistent met `is_cutoff_passed`.
    """
    if pickup_date is None:
        return False
    effective_days = max(order_cutoff_days, product_min_days or 0)
    earliest = _earliest_pickup_date(now, cutoff_time, effective_days)
    return pickup_date < earliest
