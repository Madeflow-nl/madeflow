"""Voorbereide vertalingen van productteksten (COMMIT_31/32, docs/features/meertaligheid.md).

Het product, de categorie en de optie blijven NL-bron en identiteit; deze records houden per
toegelaten veld en taal de gecontroleerde vertaling plus de bronhash en versie waartegen hij
gemaakt is (`core/translation_content.py`). Prijs, voorraad en SKU staan hier bewust niet in.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints

PRODUCT_TEXT_FIELDS = tuple(CONTENT_FIELDS["product"])


class ProductTranslation(TranslatedText):
    """Eén vertaald tekstveld van één product in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="product_translations"
    )
    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in PRODUCT_TEXT_FIELDS])

    class Meta:
        app_label = "products"
        constraints = [
            models.UniqueConstraint(
                fields=["product", "field", "language"], name="uniq_product_translation"
            ),
            *translation_constraints("product_translation", PRODUCT_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.product.tenant_id)

    def __str__(self) -> str:
        return f"{self.product_id} {self.field} [{self.language}]"
