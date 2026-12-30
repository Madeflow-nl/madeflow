"""Datum, locatie en tijd als één vergrendelde orderwijziging."""

from __future__ import annotations

from datetime import date, time
from enum import Enum
from functools import partial
from typing import Any

from django.db import transaction
from django.utils import timezone

from core.models import ActorType, Tenant
from orders.models import Order, PickupLocation


class Unchanged(Enum):
    TIME = "behoud bestaande tijd"


def _schedule_mails(
    order: Order,
    old_date: date | None,
    old_location: PickupLocation | None,
    *,
    date_changed: bool,
    location_changed: bool,
    send_customer_mail: bool,
    send_location_mail: bool,
) -> None:
    if order.tenant.is_demo:
        return
    from notifications.services import send_pickup_date_changed, send_pickup_location_changed

    if date_changed and send_customer_mail:
        updated = (
            Order.objects.for_tenant(order.tenant)
            .filter(
                pk=order.pk,
                pickup_date_changed_sent_at__isnull=True,
            )
            .update(pickup_date_changed_sent_at=timezone.now())
        )
        if updated:
            transaction.on_commit(partial(send_pickup_date_changed, order, old_date=old_date))
    if location_changed and send_location_mail:
        transaction.on_commit(
            partial(
                send_pickup_location_changed,
                order,
                old_location_name=old_location.name if old_location else "",
            )
        )


def _lock_editable_order(
    order: Order, tenant: Tenant, actor_type: str, cutoff_exempt: bool
) -> None:
    from orders.services.order_edit import OrderEditService

    OrderEditService._lock_order(order, tenant)
    OrderEditService._ensure_editable(
        order, action="update_pickup_details", cutoff_exempt=cutoff_exempt
    )
    if actor_type == ActorType.CUSTOMER:
        from orders.services.klant_deadline import ensure_klant_deadline

        ensure_klant_deadline(order)


def _capaciteit_overrulen(force_capacity: bool, actor_type: str) -> bool:
    """Alleen de backoffice mag de product- en deegpotcapaciteit overrulen."""
    return force_capacity and actor_type == ActorType.STAFF


@transaction.atomic
def update_pickup_details(
    order: Order,
    *,
    tenant: Tenant,
    new_date: date | None = None,
    new_location: PickupLocation | None = None,
    new_slot_start: time | None | Unchanged = Unchanged.TIME,
    force: bool = False,
    force_capacity: bool = False,
    cutoff_exempt: bool = False,
    send_customer_mail: bool = True,
    send_location_mail: bool = False,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
) -> bool:
    """Valideer het einddoel, wijzig atomair en mail pas na de buitenste commit.

    None voor datum/locatie betekent ongewijzigd; None voor tijd wist de keuze.
    Force is uitsluitend de bestaande vertrouwde backoffice-override voor een vol
    tijdsblok. ``force_capacity`` is een aparte, eigen keuze van de bakker: de
    product- en deegpotcapaciteit van de nieuwe datum overslaan (de knop "Toch
    verplaatsen" na een weigering). De twee overrulen elkaar bewust niet.
    """
    from orders.services.order_edit import (
        _apply_pickup_date,
        _apply_pickup_location,
    )
    from orders.services.order_slot_edit import validate_pickup_destination

    _lock_editable_order(order, tenant, actor_type, cutoff_exempt)
    old_date, old_location, old_slot = (
        order.fulfilment_date,
        order.pickup_location,
        order.pickup_time_start,
    )
    target_date = new_date if new_date is not None else old_date
    target_location = new_location if new_location is not None else old_location
    target_slot = old_slot if isinstance(new_slot_start, Unchanged) else new_slot_start
    date_changed = new_date is not None and new_date != old_date
    location_changed = new_location is not None and new_location != old_location
    if not (date_changed or location_changed or target_slot != old_slot):
        return False
    pickup_date = order.pickup_date if order.fulfilment_type == "delivery" else target_date
    pickup_changed = (pickup_date, target_location, target_slot) != (
        order.pickup_date,
        old_location,
        old_slot,
    )
    if location_changed:
        assert new_location is not None
        _apply_pickup_location(
            order,
            new_location,
            tenant,
            actor_user,
            actor_type,
            target_date=pickup_date,
            cutoff_exempt=cutoff_exempt,
            force_capacity=_capaciteit_overrulen(force_capacity, actor_type),
        )
    if date_changed:
        assert new_date is not None
        _apply_pickup_date(
            order,
            new_date,
            tenant,
            actor_user,
            actor_type,
            cutoff_exempt=cutoff_exempt,
            force_capacity=_capaciteit_overrulen(force_capacity, actor_type),
        )
    # Zelfde lockvolgorde als create: product-/deegpotcapaciteit vóór het slot.
    # Een slotweigering draait ook voorgaande veldwijzigingen en audits terug.
    if pickup_changed:
        validate_pickup_destination(
            order,
            tenant=tenant,
            location=target_location,
            pickup_date=pickup_date,
            slot_start=target_slot,
            force=force,
            lock=True,
            check_open=date_changed or location_changed,
        )
    if target_slot != old_slot or (force and target_slot is not None):
        from orders.services.audit import log_pickup_slot_changed

        order.pickup_time_start = target_slot
        order.save(update_fields=["pickup_time_start", "updated_at"])
        log_pickup_slot_changed(
            order,
            old_slot,
            target_slot,
            forced=force and target_slot is not None,
            actor_user=actor_user,
            actor_type=actor_type,
        )
    _schedule_mails(
        order,
        old_date,
        old_location,
        date_changed=date_changed,
        location_changed=location_changed,
        send_customer_mail=send_customer_mail,
        send_location_mail=send_location_mail,
    )
    return True


def update_pickup_date(
    order: Order,
    new_date: date,
    tenant: Tenant,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
    *,
    cutoff_exempt: bool = False,
    send_customer_mail: bool = True,
) -> bool:
    """Behoud het bestaande datumcontract via de gezamenlijke doelcontrole."""
    # audit: geen gebruikersactie - update_pickup_details logt de mutaties.
    return update_pickup_details(
        order,
        tenant=tenant,
        new_date=new_date,
        actor_user=actor_user,
        actor_type=actor_type,
        cutoff_exempt=cutoff_exempt,
        send_customer_mail=send_customer_mail,
    )


def update_pickup_location(
    order: Order,
    new_location: PickupLocation,
    tenant: Tenant,
    actor_user: Any = None,
    actor_type: str = ActorType.SYSTEM,
) -> bool:
    """Behoud het bestaande locatiecontract via de gezamenlijke doelcontrole."""
    # audit: geen gebruikersactie - update_pickup_details logt de mutaties.
    return update_pickup_details(
        order,
        tenant=tenant,
        new_location=new_location,
        actor_user=actor_user,
        actor_type=actor_type,
    )
