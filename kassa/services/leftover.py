"""Derving aan de toonbank ("dagafsluiten"): over-aantallen per product per dag.

Upsert per (dag, product), idempotent: opnieuw invoeren voor dezelfde dag overschrijft
(je corrigeert je telling, niet stapelt). Fail-closed: het product moet van de tenant
zijn. Voedt het gedeelde derving-beeld (``kassa.services.derving``).
"""

from __future__ import annotations

from datetime import date as date_cls
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.models import Tenant
from core.services.activity_log import log_activity
from kassa.models import Leftover
from products.models import Product

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

_TARGET_TYPE = "leftover"


def set_leftover(
    *,
    tenant: Tenant,
    product: Product,
    aantal_over: int,
    actor: AbstractBaseUser | None,
    on_date: date_cls | None = None,
) -> Leftover:
    """Zet het over-aantal voor (dag, product). Idempotent; fail-closed op tenant + aantal."""
    if product.tenant_id != tenant.id:
        raise ValueError(gettext("Product hoort niet bij deze bakkerij."))
    if aantal_over < 0:
        raise ValueError(gettext("Over-aantal kan niet negatief zijn."))
    dag = on_date or timezone.localdate()
    with transaction.atomic():
        rij, _ = Leftover.objects.update_or_create(
            tenant=tenant, date=dag, product=product, defaults={"aantal_over": aantal_over}
        )
        log_activity(
            tenant=tenant,
            actor=actor,
            action="derving_ingevoerd",
            target_type=_TARGET_TYPE,
            target_id=rij.pk,
            target_label=f"{product.name} {dag}",
            changes={"aantal_over": aantal_over},
        )
    return rij


def leftovers_for_day(*, tenant: Tenant, on_date: date_cls | None = None) -> list[Leftover]:
    """De ingevoerde over-aantallen voor een dag (default vandaag). Tenant-gescoopt."""
    # audit: geen gebruikersactie - read-only lijst, schrijft niets.
    dag = on_date or timezone.localdate()
    return list(
        Leftover.objects.filter(tenant=tenant, date=dag)
        .select_related("product")
        .order_by("product__name")
    )
