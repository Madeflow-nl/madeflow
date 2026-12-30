"""Vertaalde categorie- en optienamen (COMMIT_32, docs/features/meertaligheid.md).

Eigen modellen met een echte FK naar `ProductCategory` en `ProductOption`; geen
tabelnaam-invoer en geen tweede productmodel. Varianttekst blijft via de optie aan het
product verbonden. Een eigennaam mag letterlijk gelijk blijven aan de NL-bron.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.translation_content import CONTENT_FIELDS
from core.translation_models import TranslatedText, translation_constraints

CATEGORY_TEXT_FIELDS = tuple(CONTENT_FIELDS["category"])
OPTION_TEXT_FIELDS = tuple(CONTENT_FIELDS["option"])


class ProductCategoryTranslation(TranslatedText):
    """Eén vertaald tekstveld van één categorie in één taal."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="category_translations"
    )
    category = models.ForeignKey(
        "products.ProductCategory", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in CATEGORY_TEXT_FIELDS])

    class Meta:
        app_label = "products"
        constraints = [
            models.UniqueConstraint(
                fields=["category", "field", "language"], name="uniq_category_translation"
            ),
            *translation_constraints("category_translation", CATEGORY_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.category.tenant_id)

    def __str__(self) -> str:
        return f"{self.category_id} {self.field} [{self.language}]"


class ProductOptionTranslation(TranslatedText):
    """Eén vertaald tekstveld van één productoptie in één taal; tenant via het product."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="option_translations"
    )
    option = models.ForeignKey(
        "products.ProductOption", on_delete=models.CASCADE, related_name="translations"
    )
    field = models.CharField(max_length=32, choices=[(f, f) for f in OPTION_TEXT_FIELDS])

    class Meta:
        app_label = "products"
        constraints = [
            models.UniqueConstraint(
                fields=["option", "field", "language"], name="uniq_option_translation"
            ),
            *translation_constraints("option_translation", OPTION_TEXT_FIELDS),
        ]

    def source_tenant_id(self) -> int:
        return int(self.option.lijst.tenant_id)

    def __str__(self) -> str:
        return f"{self.option_id} {self.field} [{self.language}]"
