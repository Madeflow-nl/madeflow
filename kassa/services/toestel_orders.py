"""Orders op dit toestel aan of uit (PLAN_KASSA_HANDHELD COMMIT_11, de productowner 10 dec "2b").

Per toestel, niet per zaak: de eigenaar zet Orders aan op de handheld die het nodig heeft. Standaard
uit. Op tablet en balie is Orders er altijd (de CSS verbergt de tab alleen op een smal scherm).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import build_changes, log_activity
from kassa.models import KassaTrustedDevice

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def zet_orders_tonen(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    apparaat_id: int,
    aan: bool,
    request: HttpRequest | None = None,
) -> KassaTrustedDevice:
    """Zet Orders aan of uit voor één toestel van deze zaak (de view is eigenaar-only).

    Onbekend, van een andere zaak of ingetrokken: ``KassaTrustedDevice.DoesNotExist``, niets gewijzigd.
    """
    with transaction.atomic():
        apparaat: KassaTrustedDevice = (
            KassaTrustedDevice.objects.for_tenant(tenant)
            .select_for_update()
            .get(pk=apparaat_id, revoked_at__isnull=True)
        )
        if apparaat.orders_tonen == aan:
            return apparaat
        oud = apparaat.orders_tonen
        apparaat.orders_tonen = aan
        apparaat.save(update_fields=["orders_tonen"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="toestel_orders_gewijzigd",
            target_type="kassa_trusted_device",
            target_id=apparaat.pk,
            target_label=apparaat.label or f"#{apparaat.pk}",
            changes=build_changes({"orders_tonen": oud}, {"orders_tonen": aan}),
            request=request,
        )
    return apparaat
