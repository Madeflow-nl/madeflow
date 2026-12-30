"""Lees-service voor slot-beschikbaarheid in checkout.

Combineert de configuratie (PickupSlot, COMMIT_1), de capaciteit-cascade
(``slot_capacity``, COMMIT_2) en de actieve Redis-holds (``slot_hold``, COMMIT_3)
tot een lijst die de checkout-frontend rendert. Respecteert de tenant- en
locatie-feature-flag: staat een ervan uit, dan is er geen slot-rij (lege lijst).
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from django.db.models import Count

from orders.models import Order, PickupSlot
from orders.services.slot_capacity import (
    count_slot_usage,
    get_effective_capacity,
    is_slot_available,
)
from orders.services.slot_hold import active_holds_count

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date as date_type
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import PickupLocation


def list_slots_for(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
) -> list[dict[str, Any]]:
    """Geef de beschikbare tijdsblokken voor (locatie, datum).

    Returnt een lege lijst als de feature uitstaat op tenant- of locatie-niveau.
    Per blok: ``start``/``end`` (time), ``available_count`` (>= 0) en ``is_full``.
    """
    if not tenant.time_slots_enabled or not location.time_slots_enabled:
        return []

    weekday = date.isoweekday()
    slots = (
        PickupSlot.objects.for_tenant(tenant)
        .filter(location=location, weekday=weekday)
        .order_by("start_time")
    )

    result: list[dict[str, Any]] = []
    for slot in slots:
        capacity = get_effective_capacity(
            tenant.default_slot_capacity,
            location.slot_capacity_override,
            slot.capacity_override,
        )
        usage = count_slot_usage(tenant, location, date, slot.start_time)
        holds = active_holds_count(tenant, location, date, slot.start_time)
        available_count = max(0, capacity - usage - holds)
        result.append(
            {
                "start": slot.start_time,
                "end": slot.end_time,
                "available_count": available_count,
                "is_full": not is_slot_available(capacity, usage, holds),
            }
        )
    return result


def full_booked_dates(
    tenant: Tenant,
    location: PickupLocation,
    dates: Iterable[date_type],
) -> dict[date_type, str]:
    """Geef de datums waarop ALLE tijdsblokken vol zitten (voor de kalender-grey-out).

    Een dag telt als vol wanneer de locatie blokken heeft op die weekdag en elk blok
    de capaciteit heeft bereikt door bevestigde (non-cancelled) orders. Holds tellen
    NIET mee: die zijn vluchtig (10 min) en zouden de kalender laten flikkeren; de
    hold-aware "vol"-markering per blok zit in ``list_slots_for`` en de harde gate in
    ``slot_capacity.check_slot_capacity`` bij submit.

    Twee queries (slots + usage-aggregaat), onafhankelijk van het aantal datums.
    Lege dict als de feature uitstaat op tenant- of locatie-niveau.
    """
    date_list = list(dates)
    if not date_list or not tenant.time_slots_enabled or not location.time_slots_enabled:
        return {}

    slots_by_weekday: dict[int, list[tuple[time_type, int]]] = defaultdict(list)
    for slot in PickupSlot.objects.for_tenant(tenant).filter(location=location):
        capacity = get_effective_capacity(
            tenant.default_slot_capacity, location.slot_capacity_override, slot.capacity_override
        )
        slots_by_weekday[slot.weekday].append((slot.start_time, capacity))
    if not slots_by_weekday:
        return {}

    usage: dict[tuple[date_type, time_type], int] = {}
    rows = (
        Order.objects.for_tenant(tenant)
        .filter(
            pickup_location=location, pickup_date__in=date_list, pickup_time_start__isnull=False
        )
        .exclude(status="cancelled")
        .values("pickup_date", "pickup_time_start")
        .annotate(count=Count("id"))
    )
    for row in rows:
        usage[(row["pickup_date"], row["pickup_time_start"])] = row["count"]

    full: dict[date_type, str] = {}
    for day in date_list:
        day_slots = slots_by_weekday.get(day.isoweekday())
        if day_slots and all(
            usage.get((day, start), 0) >= capacity for start, capacity in day_slots
        ):
            full[day] = "Volgeboekt"
    return full
