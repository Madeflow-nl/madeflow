"""Verbind gevalideerde baliewijzigingen met de gezamenlijke doelcontrole."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

from django.contrib.auth.models import User

from core.models import Tenant
from core.models.audit_log import ActorType
from orders.models import Order, PickupLocation
from orders.services.capacity_error import CapacityError, bakker_tekst
from orders.services.slot_capacity import SlotFullError


@dataclass(frozen=True)
class OrderDetailChanges:
    """Form-waarden; afwezig slotveld verschilt van expliciet leegmaken."""

    pickup_date: date | None = None
    pickup_location_id: int | None = None
    slot_present: bool = False
    pickup_time_start: time | None = None
    force_capacity_override: bool = False
    force_date_capacity: bool = False
    notify_customer: bool = True


@dataclass
class OrderDetailEditResult:
    changed: bool = False
    date_mail_sent: bool = False
    location_mail_sent: bool = False
    date_mail_suppressed: bool = False
    error: str | None = None
    # Gezet als een datumwijziging op capaciteit strandde: de bakker mag dan
    # bewust doorzetten naar deze datum (knop op de afhaalkaart).
    capacity_date: date | None = None


def _apply_destination(
    order: Order,
    changes: OrderDetailChanges,
    location: PickupLocation | None,
    *,
    tenant: Tenant,
    actor_user: User | None,
) -> OrderDetailEditResult:
    from orders.services.order_pickup_edit import Unchanged, update_pickup_details

    date_changed = changes.pickup_date is not None and changes.pickup_date != order.fulfilment_date
    location_changed = location is not None and location != order.pickup_location
    changed = update_pickup_details(
        order,
        tenant=tenant,
        new_date=changes.pickup_date,
        new_location=location,
        new_slot_start=changes.pickup_time_start if changes.slot_present else Unchanged.TIME,
        force=changes.force_capacity_override,
        force_capacity=changes.force_date_capacity,
        cutoff_exempt=date_changed or location_changed,
        send_customer_mail=changes.notify_customer,
        send_location_mail=True,
        actor_user=actor_user,
        actor_type=ActorType.STAFF,
    )
    return OrderDetailEditResult(
        changed=changed,
        date_mail_sent=date_changed and changes.notify_customer and not tenant.is_demo,
        location_mail_sent=location_changed and not tenant.is_demo,
        date_mail_suppressed=date_changed and not changes.notify_customer,
    )


def apply_order_detail_changes(
    order: Order, changes: OrderDetailChanges, *, tenant: Tenant, actor_user: User | None
) -> OrderDetailEditResult:
    """Wijzig het complete einddoel via de bestaande atomic en mail-na-commit.

    De caller heeft de order geautoriseerd en Form-/datumvalidatie uitgevoerd.
    De gezamenlijke service bewaakt locks, capaciteit, audit en rollback; hier
    worden alleen tenantgebonden locatie-invoer en HTTP-resultaatdata verbonden.
    """
    # audit: geen gebruikersactie - update_pickup_details logt de mutaties.
    if order.tenant_id != tenant.pk:
        raise ValueError("Order hoort niet bij deze tenant.")
    location = None
    if changes.pickup_location_id:
        location = (
            PickupLocation.objects.for_tenant(tenant)
            .filter(pk=changes.pickup_location_id, is_active=True)
            .first()
        )
        if location is None:
            return OrderDetailEditResult(error="Ongeldige afhaallocatie.")
    try:
        return _apply_destination(order, changes, location, tenant=tenant, actor_user=actor_user)
    except SlotFullError:
        return OrderDetailEditResult(
            error="Dit tijdsblok is vol. Bevestig in het venster om toch op te slaan."
        )
    except CapacityError as error:
        doorzetbaar = (
            changes.pickup_date is not None
            and changes.pickup_date != order.fulfilment_date
            and not changes.force_date_capacity
        )
        return OrderDetailEditResult(
            error=bakker_tekst(error),
            capacity_date=changes.pickup_date if doorzetbaar else None,
        )
    except ValueError as error:
        return OrderDetailEditResult(error=bakker_tekst(error))
