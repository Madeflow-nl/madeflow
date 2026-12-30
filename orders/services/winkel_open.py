"""De winkel van de bakkerij: welke afhaallocatie het is en of ze nu open is.

Een bakkerij wijst hooguit een afhaallocatie aan als winkel
(``PickupLocation.is_winkel``). Daaruit volgt, met de gestructureerde
openingstijden van die locatie, of de winkel op dit moment open is en tot hoe
laat. Zonder aangewezen winkel is het antwoord altijd dicht (fail-closed).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from orders.models import PickupLocation

if TYPE_CHECKING:
    from datetime import datetime

    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


@dataclass(frozen=True)
class WinkelStatus:
    """Of de winkel nu open is; ``opent_om`` en ``sluit_om`` gelden voor vandaag."""

    open: bool
    opent_om: time | None = None
    sluit_om: time | None = None
    locatie: PickupLocation | None = None


def winkellocatie(tenant: Tenant) -> PickupLocation | None:
    """De afhaallocatie die als winkel is aangewezen, of ``None``."""
    return PickupLocation.objects.filter(tenant=tenant, is_winkel=True, is_active=True).first()


def _tijd(waarde: object) -> time | None:
    try:
        uur, minuut = str(waarde).split(":")
        return time(int(uur), int(minuut))
    except (ValueError, TypeError):
        return None


def winkel_status(tenant: Tenant, nu: datetime | None = None) -> WinkelStatus:
    """Is de winkel op dit moment open, in de lokale tijd van de bakkerij."""
    locatie = winkellocatie(tenant)
    if locatie is None:
        return WinkelStatus(open=False)
    moment = timezone.localtime(nu or timezone.now())
    dag = (locatie.opening_schedule or {}).get(str(moment.isoweekday())) or {}
    extra = (locatie.extra_open_days or {}).get(moment.date().isoformat())
    if extra and not dag.get("open") and locatie.is_within_period(moment.date()):
        # Extra open dag (docs/features/extra-openingsdag.md): de tijden van die dag gelden.
        dag = {"open": True, "from": extra["from"], "until": extra["until"]}
    van, tot = _tijd(dag.get("from")), _tijd(dag.get("until"))
    if not dag.get("open") or van is None or tot is None:
        return WinkelStatus(open=False, locatie=locatie)
    is_open = van <= moment.time() < tot
    return WinkelStatus(open=is_open, opent_om=van, sluit_om=tot, locatie=locatie)


@transaction.atomic
def zet_winkellocatie(
    tenant: Tenant,
    locatie: PickupLocation | None,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Wijs *locatie* aan als de winkel; ``None`` haalt de aanwijzing weg."""
    if locatie is not None and locatie.tenant_id != tenant.pk:
        raise ValidationError("Deze locatie hoort bij een andere bakkerij.")
    PickupLocation.objects.filter(tenant=tenant, is_winkel=True).update(is_winkel=False)
    if locatie is not None:
        PickupLocation.objects.filter(tenant=tenant, pk=locatie.pk).update(is_winkel=True)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Winkellocatie: {locatie.name if locatie else 'geen'}",
        request=request,
    )
