"""Afgeschermde, transactionele vulling van de zelfstandige fictieve demo."""

from __future__ import annotations

from django.db import transaction

from core.models import Tenant
from core.services._fictieve_demo_business import _seed_business
from core.services._fictieve_demo_catalog import _seed_catalog
from core.services._fictieve_demo_preflight import (
    DATASET,
    _check_environment,
    _check_fresh_tenant,
    _check_tenant,
)
from core.services._fictieve_demo_preflight import (
    FictieveDemoError as FictieveDemoError,
)
from core.services._fictieve_demo_presentation import _seed_presentation
from core.services.activity_log import log_activity


def seed_fictieve_demo(tenant_id: int, *, dry_run: bool = False) -> str:
    """Vul uitsluitend een lege lokale demo; herhaling is zonder writes."""
    _check_environment()
    if type(tenant_id) is not int or not 0 < tenant_id <= 2**31 - 1:
        raise FictieveDemoError("Een positief tenant-id binnen het auditlogbereik is vereist.")
    with transaction.atomic():
        try:
            tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
        except Tenant.DoesNotExist as error:
            raise FictieveDemoError("De opgegeven tenant bestaat niet.") from error
        _check_tenant(tenant)
        if tenant.demo_dataset == DATASET:
            return "Deze demodataset bestaat al; niets gewijzigd."
        _check_fresh_tenant(tenant)
        if dry_run:
            return "Proefmodus: zou fictief-v1 vullen met 3 producten, 3 recepten, 2 klanten, 3 orders, productie, 1 betaalde factuur en eigen beelden."
        catalog = _seed_catalog(tenant)
        _seed_presentation(tenant, catalog)
        _seed_business(tenant, catalog)
        tenant.demo_dataset = DATASET
        tenant.save(update_fields=["demo_dataset"])
        log_activity(
            tenant=tenant,
            actor=None,
            action="demo_seeded",
            target_type="tenant",
            target_id=tenant.pk,
            target_label="Fictieve demodataset",
            changes={"demo_dataset": {"old": "", "new": DATASET}},
        )
    return "Fictieve demodataset aangemaakt. Gebruik uitsluitend als lokale demonstratie."
