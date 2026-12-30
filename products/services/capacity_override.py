"""Dag-override schrijfpad: single source voor zetten en wissen (ADR-0002).

De matrix-dag-POST en het modal-endpoint schrijven BEIDE via
``set_daily_capacity_override``; er bestaat bewust geen tweede
update_or_create/delete-plek voor ``DailyCapacityOverride``.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from core.services.activity_log import log_activity
from products.models import DailyCapacityOverride, Product

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def set_daily_capacity_override(
    product: Product,
    pickup_date: datetime.date,
    capacity: int | None,
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> int | None:
    """Zet of wis de dag-override voor de capacity_root van *product*.

    Waarheids-contract: ``capacity`` None verwijdert de override-rij (de vaste
    daglimiet geldt weer); een int (ook 0: "nul is een aantal" = uitverkocht)
    schrijft update_or_create op (root, datum, tenant). ``pickup_date`` is
    ALTIJD de fulfilment-datum; een bakdag-omrekening (+lead) hoort bij de
    aanroeper (dag-POST), nooit hier. Elke echte wijziging landt in het
    activity-log met oud en nieuw. Retourneert de oude waarde (None = geen rij).
    """
    root = product.capacity_root
    old: int | None = (
        DailyCapacityOverride.objects.filter(product=root, date=pickup_date, tenant=tenant)
        .values_list("capacity", flat=True)
        .first()
    )
    if capacity is None:
        DailyCapacityOverride.objects.filter(product=root, date=pickup_date, tenant=tenant).delete()
    else:
        DailyCapacityOverride.objects.update_or_create(
            product=root, date=pickup_date, tenant=tenant, defaults={"capacity": capacity}
        )
    if old != capacity:
        log_activity(
            tenant=tenant,
            actor=user,
            action="capacity_limit_updated",
            target_type="product",
            target_id=root.pk,
            target_label=root.name,
            changes={
                "laag": "dag_override",
                "datum": pickup_date.isoformat(),
                "capacity": {"old": old, "new": capacity},
            },
            request=request,
        )
    return old
