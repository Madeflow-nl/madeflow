"""Welke printer(s) krijgen een bon (PLAN_BONPRINTERS C2, ADR-0024 Regel 1).

Eén regel dekt de vier opstellingen van een zaak:

- **1 scherm = 1 printer**: het toestel heeft ``alles_naar_printer``; die wint, voor elke soort.
- **Alles naar 1**, **alles naar 2**, **per soort**: printroutes per soort bon.

De klantbon is ``soort=None``. Een lege uitkomst betekent "geen printer voor deze soort"; de
aanroeper toont dat op de kassa (fail-visible), er wordt nooit stil teruggevallen op een andere
printer. Een uitgezette printer telt niet mee; een uitgezette vaste printer van een toestel telt
als geen vaste printer, zodat de routes van de zaak weer gelden.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from kassa.models_bonprinter import BonPrinter, PrintRoute

if TYPE_CHECKING:
    from core.models import Tenant
    from kassa.models import KassaTrustedDevice, ProductieSoort


def printers_voor(
    tenant: Tenant,
    soort: ProductieSoort | None,
    apparaat: KassaTrustedDevice | None = None,
) -> list[BonPrinter]:
    """De actieve printers voor deze soort bon vanaf dit toestel, op naam gesorteerd."""
    if soort is not None and soort.tenant_id != tenant.pk:
        return []
    vast = _vaste_printer(tenant, apparaat)
    if vast is not None:
        return [vast]
    routes = PrintRoute.objects.for_tenant(tenant).filter(
        productie_soort=soort, printer__actief=True, printer__tenant=tenant
    )
    return list(
        BonPrinter.objects.for_tenant(tenant)
        .filter(pk__in=routes.values("printer_id"))
        .order_by("naam")
    )


def _vaste_printer(tenant: Tenant, apparaat: KassaTrustedDevice | None) -> BonPrinter | None:
    if apparaat is None or apparaat.tenant_id != tenant.pk or not apparaat.alles_naar_printer_id:
        return None
    printer: BonPrinter | None = (
        BonPrinter.objects.for_tenant(tenant)
        .filter(pk=apparaat.alles_naar_printer_id, actief=True)
        .first()
    )
    return printer
