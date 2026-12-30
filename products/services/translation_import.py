"""Gecontroleerde product-, categorie- en optievertalingen toepassen (COMMIT_36).

Dunne typed adapters op de gedeelde kern `core/services/translation_import.py`. Schrijft
alleen vertaalrecords; product, prijs, voorraad, categorie en optie blijven ongemoeid.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from core.models import Tenant
from core.services.translation_import import (
    ImportAdapter,
    ImportResult,
    TranslationImportItem,
    apply_translations,
)
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
    ProductTranslation,
)

PRODUCT_ADAPTERS = {
    "product": ImportAdapter(
        "product", lambda tenant: Product.objects.for_tenant(tenant), ProductTranslation, "product"
    ),
    "category": ImportAdapter(
        "category",
        lambda tenant: ProductCategory.objects.for_tenant(tenant),
        ProductCategoryTranslation,
        "category",
    ),
    "option": ImportAdapter(
        "option",
        # Een keuze heeft geen eigen tenant: de tenant loopt via de keuzelijst (ADR-0025).
        lambda tenant: ProductOption.objects.filter(lijst__tenant=tenant),
        ProductOptionTranslation,
        "option",
    ),
}


def import_product_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    dry_run: bool = True,
) -> ImportResult:
    """Pas product-, categorie- en optievertalingen toe; zie `apply_translations`."""
    return apply_translations(
        tenant=tenant, actor=actor, items=items, adapters=PRODUCT_ADAPTERS, dry_run=dry_run
    )
