"""Capaciteit-cascade en availability-check voor afhaal-tijdsblokken.

``get_effective_capacity`` en ``is_slot_available`` zijn pure functies: geen DB
queries, alles via parameters. Dat maakt unit-tests triviaal en laat de caller de
resultaten cachen. Alleen ``count_slot_usage`` raakt de database (tenant-gescoped
COUNT van non-cancelled orders in een blok).

Holds (Redis) zitten bewust niet hier maar in ``orders/services/slot_hold.py``;
``is_slot_available`` krijgt het hold-aantal als parameter aangereikt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orders.models import Order, PickupSlot
from orders.services.slot_hold import active_holds_count, session_holds

if TYPE_CHECKING:
    from datetime import date as date_type
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import PickupLocation


def get_effective_capacity(
    tenant_default: int,
    location_override: int | None,
    slot_override: int | None,
) -> int:
    """Bepaal de effectieve capaciteit van een blok via cascade.

    Cascade van specifiek naar algemeen: ``slot_override`` -> ``location_override``
    -> ``tenant_default``. De tenant-default is verplicht (de bakkerij heeft altijd
    een waarde); valt alles weg dan is dat een programmeerfout en faalt de functie
    fail-closed met ``ValueError`` in plaats van stil 0 of None terug te geven.
    """
    for value in (slot_override, location_override, tenant_default):
        if value is not None:
            return value
    raise ValueError("tenant_default mag niet None zijn (capaciteit-cascade)")


def count_slot_usage(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
) -> int:
    """Tel non-cancelled orders die dit blok bezetten.

    Tenant-gescoped via ``for_tenant``; geannuleerde orders tellen niet mee en
    orders zonder ``pickup_time_start`` (delivery, geen voorkeur) vallen vanzelf
    buiten de filter. Fail-closed: zonder tenant kan niet veilig geteld worden.
    """
    if tenant is None:
        raise ValueError("tenant is verplicht voor count_slot_usage")
    return int(
        Order.objects.for_tenant(tenant)
        .filter(
            pickup_location=location,
            pickup_date=date,
            pickup_time_start=slot_start,
        )
        .exclude(status="cancelled")
        .count()
    )


def is_slot_available(capacity: int, usage_count: int, hold_count: int) -> bool:
    """Returnt of er nog ruimte is in het blok.

    Combineert bestaande bezetting (``usage_count``) met actieve Redis-holds
    (``hold_count``) tegen de effectieve capaciteit. Pure functie.
    """
    return usage_count + hold_count < capacity


class SlotFullError(ValueError):
    """Het gekozen tijdsblok zit vol (capaciteit bereikt).

    Draagt blok-start/eind zodat de view een gebruiksvriendelijke melding kan bouwen.
    """

    def __init__(self, start_time: time_type, end_time: time_type) -> None:
        self.start_time = start_time
        self.end_time = end_time
        super().__init__(f"Tijdsblok {start_time:%H:%M}-{end_time:%H:%M} is vol.")


def check_slot_capacity(
    tenant: Tenant,
    location: PickupLocation,
    pickup_date: date_type,
    slot_start: time_type,
    session_key: str | None,
) -> None:
    """Fail-closed capaciteit-gate, bedoeld binnen ``transaction.atomic`` (ADR-0002 R2).

    Lock de bestaande PickupSlot-rij voor het tellen, ook bij nul orders.
    De caller houdt deze lock tot orderinsert en commit vast. De eigen hold
    van de klant telt niet tegen z'n eigen order mee. Raised ``ValueError`` als het
    slot niet bestaat, ``SlotFullError`` als de capaciteit bereikt is.
    """
    slot = (
        PickupSlot.objects.for_tenant(tenant)
        .select_for_update()
        .filter(location=location, weekday=pickup_date.isoweekday(), start_time=slot_start)
        .first()
    )
    if slot is None:
        raise ValueError("Gekozen tijdsblok bestaat niet voor deze locatie en dag.")
    count = int(
        Order.objects.all()
        .filter(
            tenant=tenant,
            pickup_location=location,
            pickup_date=pickup_date,
            pickup_time_start=slot_start,
        )
        .exclude(status="cancelled")
        .count()
    )
    capacity = get_effective_capacity(
        tenant.default_slot_capacity, location.slot_capacity_override, slot.capacity_override
    )
    holds = active_holds_count(tenant, location, pickup_date, slot_start)
    if session_key and session_holds(tenant, location, pickup_date, slot_start, session_key):
        holds = max(0, holds - 1)
    if count + holds >= capacity:
        raise SlotFullError(slot.start_time, slot.end_time)
