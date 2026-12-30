"""Display-helpers voor het afhaal-tijdslot in de backoffice (keuze 3B).

Geen property op het Order-model: de view bouwt eenmalig een ``slot_lookup``-dict
(1 query via ``build_slot_lookup``) en ``format_pickup_time_window`` leest daar
zonder DB-hit uit, zodat lijsten geen N+1 krijgen. Een verwijderd blok valt terug
op alleen de starttijd ("10:00").
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from orders.models import PickupSlot

if TYPE_CHECKING:
    from datetime import date as date_type
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import Order, PickupLocation

SlotLookup = dict[tuple[int, int, "time_type"], "time_type"]


def build_slot_lookup(tenant: Tenant) -> SlotLookup:
    """Bouw ``{(location_id, weekday, start_time): end_time}`` in 1 query.

    Lege dict als de feature tenant-breed uitstaat (geen weergave).
    """
    if not tenant.time_slots_enabled:
        return {}
    lookup: SlotLookup = {}
    for location_id, weekday, start, end in PickupSlot.objects.for_tenant(tenant).values_list(
        "location_id", "weekday", "start_time", "end_time"
    ):
        lookup[(location_id, weekday, start)] = end
    return lookup


def format_pickup_time_window(order: Order, slot_lookup: SlotLookup, sep: str = "–") -> str:
    """Geef het tijdsblok als string voor een order met tijdslot, of "" als er geen is.

    ``sep`` is de scheiding tussen start en eind. Default ``"–"`` (en-dash, geen
    spaties) is de backoffice-weergave uit de mockup (V3, lijst/quickview/detail).
    Klantgerichte plekken kiezen een eigen scheiding: pakbon ``" - "`` (koppelteken
    met spaties), mail ``" en "`` ("Tussen 10:00 en 11:00"). Valt terug op alleen de
    starttijd ("10:00") als het blok niet meer in de lookup zit (slot verwijderd na
    plaatsing). Pure functie: leest alleen uit ``slot_lookup``.
    """
    start = order.pickup_time_start
    if start is None:
        return ""
    if order.pickup_location_id is not None and order.pickup_date is not None:
        end = slot_lookup.get((order.pickup_location_id, order.pickup_date.isoweekday(), start))
        if end is not None:
            return f"{start:%H:%M}{sep}{end:%H:%M}"
    return f"{start:%H:%M}"


def build_slot_options(
    tenant: Tenant,
    location: PickupLocation,
    pickup_date: date_type,
    selected_start: time_type | None,
) -> list[dict[str, Any]]:
    """Bouw de keuze-opties voor het tijdsblok-select op de orderdetailpagina.

    Per blok voor (locatie, weekdag van ``pickup_date``): start/eind, bezetting,
    effectieve capaciteit, of het vol is en of het de huidige keuze is. Twee
    queries (blokken + usage-aggregaat), dus geen N+1. Lege lijst als de locatie
    geen blokken op die weekdag heeft.
    """
    from django.db.models import Count

    from orders.models import Order
    from orders.services.slot_capacity import get_effective_capacity

    slots = list(
        PickupSlot.objects.for_tenant(tenant)
        .filter(location=location, weekday=pickup_date.isoweekday())
        .order_by("start_time")
    )
    if not slots:
        return []

    usage: dict[time_type, int] = {}
    for row in (
        Order.objects.for_tenant(tenant)
        .filter(
            pickup_location=location,
            pickup_date=pickup_date,
            pickup_time_start__isnull=False,
        )
        .exclude(status="cancelled")
        .values("pickup_time_start")
        .annotate(count=Count("id"))
    ):
        usage[row["pickup_time_start"]] = row["count"]

    options: list[dict[str, Any]] = []
    for slot in slots:
        capacity = get_effective_capacity(
            tenant.default_slot_capacity,
            location.slot_capacity_override,
            slot.capacity_override,
        )
        used = usage.get(slot.start_time, 0)
        options.append(
            {
                "value": f"{slot.start_time:%H:%M}",
                "start": slot.start_time,
                "end": slot.end_time,
                "usage": used,
                "capacity": capacity,
                "is_full": used >= capacity,
                "is_selected": selected_start == slot.start_time,
            }
        )
    return options
