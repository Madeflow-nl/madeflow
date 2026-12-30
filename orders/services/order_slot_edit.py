"""Transactionele wijziging van een expliciete afhaaltijd."""

from __future__ import annotations

from datetime import date, time
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.models.audit_log import ActorType
from orders.models import Order, PickupLocation

if TYPE_CHECKING:
    from core.models import Tenant


@transaction.atomic
def update_pickup_slot(
    order: Order,
    new_slot_start: time | None,
    *,
    tenant: Tenant,
    force: bool = False,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
) -> bool:
    """Wijzig het afhaal-tijdsblok (``pickup_time_start``) van een order.

    ``new_slot_start=None`` trekt de slotkeuze in (Geen voorkeur). Een niet-lege
    waarde moet bestaan als ``PickupSlot`` voor (locatie, weekdag van de huidige
    ``pickup_date``); zo niet faalt het fail-closed. De capaciteit-gate is de
    tweede laag (ADR-0002 Regel 2) en is overrulebaar met ``force=True`` (de
    bakker bevestigde een vol blok). Stuurt bewust GEEN aparte mail: een
    datum-wijziging mailt al via ``update_pickup_date``; de slot-regel in de mail
    volgt in een latere commit (besluit 3a).

    Returns True als ``pickup_time_start`` daadwerkelijk gewijzigd is.
    """
    from orders.services.order_edit import OrderEditNotAllowed
    from orders.services.order_pickup_edit import update_pickup_details
    from orders.services.slot_capacity import SlotFullError

    # audit: geen gebruikersactie - de gezamenlijke service logt deze mutatie.
    try:
        return update_pickup_details(
            order,
            tenant=tenant,
            new_slot_start=new_slot_start,
            force=force,
            actor_user=actor_user,
            actor_type=actor_type,
        )
    except SlotFullError:
        raise
    except ValueError as exc:
        raise OrderEditNotAllowed(str(exc)) from exc


def validate_pickup_destination(
    order: Order,
    *,
    tenant: Tenant,
    location: PickupLocation | None,
    pickup_date: date | None,
    slot_start: time | None,
    force: bool = False,
    lock: bool = False,
    check_open: bool = False,
) -> None:
    """Controleer het doelblok; de service lockt, formulieren lezen alleen.

    De eigen order telt niet tegen zichzelf. Force omzeilt alleen capaciteit.
    """
    # audit: geen gebruikersactie - alleen validatie, geen mutatie.
    from orders.models import PickupSlot
    from orders.services.slot_capacity import SlotFullError, get_effective_capacity

    if order.tenant_id != tenant.pk or (location and location.tenant_id != tenant.pk):
        raise ValueError("Bestelling of locatie hoort niet bij deze bakkerij.")
    if check_open and location and pickup_date and order.fulfilment_type != "delivery":
        if not location.is_open_on(pickup_date):
            raise ValueError("Deze locatie is niet open op de gekozen afhaaldatum.")
    if slot_start is None:
        return
    if location is None or pickup_date is None:
        raise ValueError("Een tijdsblok vereist een afhaallocatie en -datum.")
    slots = PickupSlot.objects.for_tenant(tenant)
    if lock:
        slots = slots.select_for_update()
    slot = slots.filter(
        location=location, weekday=pickup_date.isoweekday(), start_time=slot_start
    ).first()
    if slot is None:
        raise ValueError("Gekozen tijdsblok bestaat niet voor deze locatie en dag.")
    usage = (
        Order.objects.for_tenant(tenant)
        .filter(
            pickup_location=location,
            pickup_date=pickup_date,
            pickup_time_start=slot_start,
        )
        .exclude(status="cancelled")
        .exclude(pk=order.pk)
        .count()
    )
    capacity = get_effective_capacity(
        tenant.default_slot_capacity, location.slot_capacity_override, slot.capacity_override
    )
    if not force and usage >= capacity:
        raise SlotFullError(slot.start_time, slot.end_time)
