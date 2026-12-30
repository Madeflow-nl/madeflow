"""Categorieën vooraan per toestel (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner 30 nov 2026).

Per toestel kiest de eigenaar welke categorieën de kassa vooraan zet, in volgorde, hooguit vijf.
Niets gekozen: de vijf best verkochte (``top_selling_category_slugs``). Een gekozen categorie die
later verdwijnt of uit staat, valt vanzelf weg.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import log_activity
from kassa.models import KassaTrustedDevice
from kassa.services.top_categories import top_selling_category_slugs
from products.models import ProductCategory

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

MAX_SNEL = 5


def _actieve_slugs(tenant: Tenant, slugs: list[str]) -> set[str]:
    return set(
        ProductCategory.objects.for_tenant(tenant)
        .filter(slug__in=slugs, is_active=True)
        .values_list("slug", flat=True)
    )


def zet_snelle_categorieen(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    apparaat_id: int,
    slugs: list[str],
    request: HttpRequest | None = None,
) -> KassaTrustedDevice:
    """Bewaar de keuze voor dit toestel: bestaande, actieve categorieën, zonder dubbele, max vijf."""
    geldig = _actieve_slugs(tenant, slugs)
    schoon: list[str] = []
    for slug in slugs:
        if slug in geldig and slug not in schoon:
            schoon.append(slug)
    schoon = schoon[:MAX_SNEL]
    with transaction.atomic():
        apparaat: KassaTrustedDevice = (
            KassaTrustedDevice.objects.for_tenant(tenant)
            .select_for_update()
            .get(pk=apparaat_id, revoked_at__isnull=True)
        )
        if list(apparaat.snelle_categorieen or []) == schoon:
            return apparaat
        oud = list(apparaat.snelle_categorieen or [])
        apparaat.snelle_categorieen = schoon
        apparaat.save(update_fields=["snelle_categorieen"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="toestel_categorieen_gewijzigd",
            target_type="kassa_trusted_device",
            target_id=apparaat.pk,
            target_label=apparaat.label,
            changes={"oud": oud, "nieuw": schoon},
            request=request,
        )
    return apparaat


def snelle_categorieen_voor(tenant: Tenant, apparaat: KassaTrustedDevice | None) -> list[str]:
    """De categorieën vooraan voor dit toestel: de eigen keuze, anders de vijf best verkochte.

    Nog geen kassaverkopen (nieuwe zaak, demo): de eerste vijf categorieën in de ingestelde
    volgorde, zodat de rij nooit leeg is (30 nov 2026, demo Zaaikamer).
    """
    eigen = list(apparaat.snelle_categorieen or []) if apparaat else []
    if eigen:
        geldig = _actieve_slugs(tenant, eigen)
        eigen = [s for s in eigen if s in geldig]
    return (
        eigen
        or top_selling_category_slugs(tenant, limit=MAX_SNEL)
        or list(
            ProductCategory.objects.for_tenant(tenant)
            .filter(is_active=True)
            .order_by("display_order", "name")
            .values_list("slug", flat=True)[:MAX_SNEL]
        )
    )
