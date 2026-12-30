"""Bezettingsoverzicht per locatie voor de bakker (COMMIT_7c).

Voor de eerstvolgende dagen: per blok hoeveel bevestigde afhalingen er staan
tegenover de effectieve capaciteit, met een status (ruim / bijna vol / vol).
Twee queries per locatie (slots + usage-aggregaat). Holds tellen niet mee: dit is
een planningsoverzicht voor de bakker, gebaseerd op bevestigde orders.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.db.models import Count
from django.utils.formats import date_format

from orders.models import Order, PickupSlot
from orders.services.slot_capacity import get_effective_capacity

if TYPE_CHECKING:
    from datetime import date as date_type
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import PickupLocation

WINDOW_DAYS = 14


def _status(usage: int, capacity: int) -> str:
    if usage >= capacity:
        return "full"
    if usage >= capacity * 0.8:
        return "warn"
    return "ok"


def upcoming_occupancy(
    tenant: Tenant,
    location: PickupLocation,
    today: date_type,
) -> dict[str, Any]:
    """Geef de bezetting van de blokken voor de komende ``WINDOW_DAYS`` dagen.

    Returnt ``{"slot_times": [...], "rows": [...]}``; lege ``rows`` als de feature
    uitstaat of de locatie geen blokken heeft. Per rij (dag met blokken) een cel per
    blok-tijd: ``{"usage", "capacity", "status"}`` of ``None`` als dat blok die
    weekdag niet bestaat.
    """
    if not tenant.time_slots_enabled or not location.time_slots_enabled:
        return {"slot_times": [], "rows": []}

    # Blokken per weekdag + capaciteit, en de unieke blok-tijden (kolommen).
    slots_by_weekday: dict[int, dict[time_type, int]] = defaultdict(dict)
    slot_times: set[time_type] = set()
    for slot in PickupSlot.objects.for_tenant(tenant).filter(location=location):
        capacity = get_effective_capacity(
            tenant.default_slot_capacity, location.slot_capacity_override, slot.capacity_override
        )
        slots_by_weekday[slot.weekday][slot.start_time] = capacity
        slot_times.add(slot.start_time)
    if not slot_times:
        return {"slot_times": [], "rows": []}

    window = [today + timedelta(days=i) for i in range(WINDOW_DAYS)]

    # Usage-aggregaat voor het hele venster in 1 query.
    usage: dict[tuple[date_type, time_type], int] = {}
    rows_qs = (
        Order.objects.for_tenant(tenant)
        .filter(pickup_location=location, pickup_date__in=window, pickup_time_start__isnull=False)
        .exclude(status="cancelled")
        .values("pickup_date", "pickup_time_start")
        .annotate(count=Count("id"))
    )
    for row in rows_qs:
        usage[(row["pickup_date"], row["pickup_time_start"])] = row["count"]

    ordered_times = sorted(slot_times)
    rows: list[dict[str, Any]] = []
    for day in window:
        day_slots = slots_by_weekday.get(day.isoweekday())
        if not day_slots:
            continue  # geen blokken op deze weekdag
        cells: list[dict[str, Any] | None] = []
        for start in ordered_times:
            cap = day_slots.get(start)
            if cap is None:
                cells.append(None)
                continue
            used = usage.get((day, start), 0)
            cells.append({"usage": used, "capacity": cap, "status": _status(used, cap)})
        rows.append(
            {
                "label": date_format(day, "D j M").lower(),
                "is_today": day == today,
                "cells": cells,
            }
        )

    return {"slot_times": [f"{t:%H:%M}" for t in ordered_times], "rows": rows}
