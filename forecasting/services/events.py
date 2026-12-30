"""
Gebeurtenissen-kalender voor de vraagvoorspeller (alleen-lezen in Fase 1).

Waarheids-contract: `events_for` is tenant-gescoopt en leest alleen; de baseline
gebruikt de teruggegeven events om een afwijkende dag anders te behandelen of als
anomalie uit het basisgemiddelde te houden (COMMIT_8/9).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from core.models import Tenant
from core.services.activity_log import log_activity
from forecasting.models import Event

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

_ANOMALIE_TARGET = "forecast_event"


def events_for(tenant: Tenant, day: date) -> list[Event]:
    """Gebeurtenissen die deze dag raken (periode omvat de datum). Tenant-gescoopt."""
    return list(
        Event.objects.filter(
            tenant=tenant,
            start_date__lte=day,
            end_date__gte=day,
        )
    )


def anomaly_dates(tenant: Tenant) -> set[date]:
    """Alle dagen die door een als-anomalie gemarkeerd Event gedekt worden.

    De baseline houdt deze dagen uit het leren/fitten (net als dichte dagen), zodat
    een eenmalige uitschieter de weekdag-gemiddeldes niet vervuilt. Tenant-gescoopt.
    """
    dagen: set[date] = set()
    for event in Event.objects.filter(tenant=tenant, is_anomalie=True):
        dag = event.start_date
        while dag <= event.end_date:
            dagen.add(dag)
            dag += timedelta(days=1)
    return dagen


def is_day_anomaly(tenant: Tenant, day: date) -> bool:
    """Of `day` als uitschieter gemarkeerd is (voor de checkbox-beginstand)."""
    return Event.objects.filter(
        tenant=tenant, start_date__lte=day, end_date__gte=day, is_anomalie=True
    ).exists()


def set_day_anomaly(
    *,
    tenant: Tenant,
    day: date,
    is_anomalie: bool,
    actor: AbstractBaseUser | None,
    label: str = "Uitschieter",
) -> None:
    """Markeer `day` als uitschieter (of haal de markering weg). Idempotent per dag.

    Aanzetten maakt (of hergebruikt) een 1-daags anomalie-``Event``; uitzetten verwijdert
    alleen die 1-daagse markering (een meerdaags admin-event blijft ongemoeid). Beide
    kanten loggen via ``log_activity``.
    """
    if is_anomalie:
        event, created = Event.objects.get_or_create(
            tenant=tenant,
            start_date=day,
            end_date=day,
            is_anomalie=True,
            defaults={"label": label, "verwacht_effect": Event.Effect.ONBEKEND},
        )
        if created:
            log_activity(
                tenant=tenant,
                actor=actor,
                action="dag_gemarkeerd_uitschieter",
                target_type=_ANOMALIE_TARGET,
                target_id=event.pk,
                target_label=str(day),
                changes={"is_anomalie": True},
            )
        return

    bestaand = list(
        Event.objects.filter(tenant=tenant, start_date=day, end_date=day, is_anomalie=True)
    )
    if not bestaand:
        return
    Event.objects.filter(tenant=tenant, start_date=day, end_date=day, is_anomalie=True).delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="dag_uitschieter_verwijderd",
        target_type=_ANOMALIE_TARGET,
        target_id=bestaand[0].pk,
        target_label=str(day),
        changes={"is_anomalie": False},
    )
