"""Gecontroleerde FAQ, vaste winkelteksten en openingstijden toepassen (COMMIT_38).

Typed adapters op de gedeelde kern `core/services/translation_import.py`: FAQ-items,
de tenant zelf (voorwaarden, sluiting, bezorgteksten) en ophaallocaties (openingstijden,
2026-11-08 "1a"). Schrijft alleen vertaalrecords; geen generiek beheerproduct.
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
from orders.models import PickupLocation, PickupLocationTranslation
from shop.models import FaqItem, FaqItemTranslation, TenantTextTranslation

SHOP_ADAPTERS = {
    "faq": ImportAdapter(
        "faq", lambda tenant: FaqItem.objects.for_tenant(tenant), FaqItemTranslation, "faq_item"
    ),
    # De bron is de tenant zelf; alleen die ene rij komt in aanmerking.
    "tenant": ImportAdapter(
        "tenant",
        lambda tenant: Tenant.objects.filter(pk=tenant.pk),
        TenantTextTranslation,
        "tenant",
    ),
    "pickup_location": ImportAdapter(
        "pickup_location",
        lambda tenant: PickupLocation.objects.for_tenant(tenant),
        PickupLocationTranslation,
        "location",
    ),
}


def import_shop_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    dry_run: bool = True,
) -> ImportResult:
    """Pas FAQ-, winkeltekst- en openingstijdvertalingen toe; zie `apply_translations`."""
    return apply_translations(
        tenant=tenant, actor=actor, items=items, adapters=SHOP_ADAPTERS, dry_run=dry_run
    )
