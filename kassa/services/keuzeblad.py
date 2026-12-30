"""Keuzes voor het keuzeblad van de kassa (PLAN_KEUZELIJSTEN K5, ADR-0025).

De instelling "balie" per toestel; de keuzelijsten zelf zitten in de productlijst die de kassa al
laadt (``products.services.keuzes.keuzelijsten_json`` via de picker), dus geen request per tik. Een balietoestel slaat lijsten met ``niet_aan_balie`` over; de server eist die dan
ook niet (``valideer_keuzes(balie=True)``).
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


def zet_balie(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    apparaat_id: int,
    is_balie: bool,
    request: HttpRequest | None = None,
) -> KassaTrustedDevice:
    """Markeer een toestel als balie of niet; alleen beheer (de view is eigenaar-only)."""
    with transaction.atomic():
        apparaat: KassaTrustedDevice = (
            KassaTrustedDevice.objects.for_tenant(tenant)
            .select_for_update()
            .get(pk=apparaat_id, revoked_at__isnull=True)
        )
        if apparaat.is_balie == is_balie:
            return apparaat
        oud = apparaat.is_balie
        apparaat.is_balie = is_balie
        apparaat.save(update_fields=["is_balie"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="toestel_balie_gewijzigd",
            target_type="kassa_trusted_device",
            target_id=apparaat.pk,
            target_label=apparaat.label or f"#{apparaat.pk}",
            changes=build_changes({"is_balie": oud}, {"is_balie": is_balie}),
            request=request,
        )
    return apparaat
