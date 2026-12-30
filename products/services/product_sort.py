"""Service-laag voor het herordenen van producten binnen een categorie.

De backoffice laat een bakker producten binnen een categorie slepen; de nieuwe
volgorde wordt per-categorie vastgelegd in ``ProductCategoryOrder`` (een rij per
(product, categorie) met een eigen ``order``). Deze service is de single source
of truth voor die schrijfactie.

Sinds COMMIT_3 raakt sorteren binnen een categorie ``Product.webshop_order`` NIET
meer: dat veld blijft de onafhankelijke "Alles"-volgorde aansturen. Elke categorie
krijgt simpelweg een eigen reeks 0, 1, 2, ... (geen slot-herverdeling meer).

Lazy: een product zonder ``ProductCategoryOrder``-rij voor deze categorie krijgt
er een bij de eerste sort (``update_or_create``). Concurrency is last-write-wins
op de upsert; voldoende voor een single-bakker tenant.

De "Alles"-volgorde heeft een eigen service ``reorder_products_global`` die naar
``Product.webshop_order`` schrijft en de per-categorie ``ProductCategoryOrder``
juist NIET raakt. Beide tools zijn zo volledig onafhankelijk.

Fail-closed (ADR-0002 regel 2): de service valideert zelf dat alle IDs bij de
tenant en de categorie horen, ook als een caller de view-buitendeur overslaat
(management command, shell, bulk import, toekomstig code-pad).
"""

from __future__ import annotations

from django.db import transaction

from core.models import Tenant
from products.models import Product, ProductCategory, ProductCategoryOrder


class ProductReorderError(ValueError):
    """Een reorder-verzoek bevat IDs die niet bij de tenant/categorie horen."""


def _validate_ownership(
    tenant: Tenant, category: ProductCategory, ordered_ids: list[int]
) -> dict[int, Product]:
    """Laad de producten en faal als een ID niet bij tenant + categorie hoort.

    Retourneert een mapping van product-id naar Product voor de geldige set.
    Fail-closed: de set opgevraagde IDs moet exact gelijk zijn aan de set
    tenant-eigen, categorie-eigen, top-level producten.
    """
    products = {
        product.pk: product
        for product in Product.objects.for_tenant(tenant).filter(
            pk__in=ordered_ids, categories=category, parent__isnull=True
        )
    }
    if set(ordered_ids) != set(products.keys()):
        raise ProductReorderError(
            "Een of meer product-IDs horen niet bij deze bakkerij of categorie."
        )
    return products


def reorder_products_in_category(
    tenant: Tenant, category: ProductCategory, ordered_ids: list[int]
) -> None:
    """Leg de per-categorie volgorde van ``ordered_ids`` vast in ``ProductCategoryOrder``.

    Elk product krijgt zijn positie (0, 1, 2, ...) als ``order`` voor deze
    categorie. Lazy: ontbrekende rijen worden aangemaakt, bestaande bijgewerkt
    (``update_or_create``). ``Product.webshop_order`` blijft ongemoeid.
    """
    _validate_ownership(tenant, category, ordered_ids)

    with transaction.atomic():
        for index, product_id in enumerate(ordered_ids):
            # tenant-unscoped: ids al fail-closed via _validate_ownership
            ProductCategoryOrder.objects.update_or_create(
                product_id=product_id,
                category=category,
                defaults={"order": index, "tenant": tenant},
            )


def _validate_global_ownership(tenant: Tenant, ordered_ids: list[int]) -> dict[int, Product]:
    """Laad de producten en faal als een ID niet webshop-zichtbaar top-level is.

    Fail-closed: de set opgevraagde IDs moet exact gelijk zijn aan de set
    tenant-eigen, actieve, niet-gearchiveerde, niet-verzendkosten top-level
    producten - dezelfde set die de klant op de Alles-pagina ziet.
    """
    products = {
        product.pk: product
        for product in Product.objects.for_tenant(tenant).filter(
            pk__in=ordered_ids,
            is_active=True,
            is_archived=False,
            parent__isnull=True,
            is_shipping_fee=False,
        )
    }
    if set(ordered_ids) != set(products.keys()):
        raise ProductReorderError(
            "Een of meer product-IDs horen niet bij deze bakkerij of zijn niet webshop-zichtbaar."
        )
    return products


def reorder_products_global(tenant: Tenant, ordered_ids: list[int]) -> None:
    """Leg de "Alles"-volgorde van ``ordered_ids`` vast in ``Product.webshop_order``.

    Elk product krijgt zijn positie (0, 1, 2, ...) als ``webshop_order``. Raakt
    ``ProductCategoryOrder`` (de per-categorie volgorde) NIET. Idempotent: een
    volgorde die al klopt levert geen schrijfactie op.
    """
    products = _validate_global_ownership(tenant, ordered_ids)

    to_update = []
    for index, product_id in enumerate(ordered_ids):
        product = products[product_id]
        if product.webshop_order != index:
            product.webshop_order = index
            to_update.append(product)

    if to_update:
        with transaction.atomic():
            Product.objects.bulk_update(to_update, ["webshop_order"])
