"""Nee-verkopen ("uitverkocht") registreren op de kassa.

Dag-teller: elke tik hoogt ``count`` van vandaag op (frictieloos, geen product- of
aantal-vraag). Voedt later de censored-demand-reconstructie van de vraagvoorspeller.
Elke muterende actie schrijft een ``log_activity``-regel (audit + support-snapshot).
"""

from __future__ import annotations

from datetime import date as date_cls
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from kassa.models import LostSale

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

_TARGET_TYPE = "lost_sale"


def register_lost_sale(
    *, tenant: Tenant, actor: AbstractBaseUser | None, on_date: date_cls | None = None
) -> int:
    """Hoog de nee-verkopen-teller van *on_date* (default vandaag) met 1 op. Retourneert de stand."""
    dag = on_date or timezone.localdate()
    with transaction.atomic():
        rij, _ = LostSale.objects.select_for_update().get_or_create(tenant=tenant, date=dag)
        LostSale.objects.filter(tenant=tenant, pk=rij.pk).update(count=F("count") + 1)
        rij.refresh_from_db(fields=["count"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="uitverkocht_getikt",
            target_type=_TARGET_TYPE,
            target_id=rij.pk,
            target_label=str(dag),
            changes={"count": rij.count},
        )
    return int(rij.count)


def undo_lost_sale(
    *, tenant: Tenant, actor: AbstractBaseUser | None, on_date: date_cls | None = None
) -> int:
    """Maak de laatste tik ongedaan (teller omlaag, nooit onder 0). Retourneert de stand."""
    dag = on_date or timezone.localdate()
    with transaction.atomic():
        rij = LostSale.objects.select_for_update().filter(tenant=tenant, date=dag).first()
        if rij is None or rij.count == 0:
            return 0
        LostSale.objects.filter(tenant=tenant, pk=rij.pk).update(count=F("count") - 1)
        rij.refresh_from_db(fields=["count"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="uitverkocht_ongedaan",
            target_type=_TARGET_TYPE,
            target_id=rij.pk,
            target_label=str(dag),
            changes={"count": rij.count},
        )
    return int(rij.count)
