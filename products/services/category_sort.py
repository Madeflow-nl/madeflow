"""Service-laag voor het herordenen van de categorie-tabs in de webshop.

De bakker sleept in de backoffice de categorie-rijen én de "Alle producten"-rij
(de Alles-tab) in één lijst. Deze service legt die gecombineerde volgorde vast op
één schaal: elke categorie krijgt zijn positie als ``display_order`` en de positie
van het ``"all"``-token gaat naar ``Tenant.webshop_alles_order``. Zo kan de
webshop de categorie-tabs en de Alles-tab later samen sorteren (COMMIT_4).

Fail-closed (ADR-0002 regel 2): de service her-valideert zelf dat alle IDs bij de
tenant horen en dat er hooguit één all-token is, ook als een caller de
view-buitendeur overslaat (management command, shell, bulk import, toekomstig
code-pad).
"""

from __future__ import annotations

from django.db import transaction

from core.models import Tenant
from products.models import ProductCategory

ALL_TOKEN = "all"


class CategoryReorderError(ValueError):
    """Een categorie-reorder bevat vreemde-tenant IDs of meer dan één all-token."""


def _validate(tenant: Tenant, order: list[int | str]) -> None:
    """Fail-closed: hooguit één all-token en alle int-IDs zijn tenant-eigen categorieën."""
    if sum(1 for item in order if item == ALL_TOKEN) > 1:
        raise CategoryReorderError("Hooguit één 'all'-token toegestaan.")
    cat_ids = [item for item in order if item != ALL_TOKEN]
    owned = set(
        ProductCategory.objects.for_tenant(tenant)
        .filter(pk__in=cat_ids)
        .values_list("pk", flat=True)
    )
    if set(cat_ids) != owned:
        raise CategoryReorderError("Eén of meer categorie-IDs behoren niet tot deze bakkerij.")


def reorder_categories_with_alles(tenant: Tenant, order: list[int | str]) -> None:
    """Leg de gecombineerde tab-volgorde vast op de gedeelde volgorde-schaal.

    Elke categorie krijgt zijn positie in ``order`` als ``display_order``; de
    positie van het ``"all"``-token gaat naar ``tenant.webshop_alles_order``.
    Ontbreekt het all-token, dan blijft ``webshop_alles_order`` ongemoeid (geen
    reset naar 0).
    """
    _validate(tenant, order)

    categories_to_update = []
    alles_position: int | None = None
    for position, item in enumerate(order):
        if item == ALL_TOKEN:
            alles_position = position
        elif isinstance(item, int):
            categories_to_update.append(ProductCategory(pk=item, display_order=position))

    with transaction.atomic():
        if categories_to_update:
            ProductCategory.objects.bulk_update(categories_to_update, ["display_order"])
        if alles_position is not None:
            tenant.webshop_alles_order = alles_position
            tenant.save(update_fields=["webshop_alles_order"])
