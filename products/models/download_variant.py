"""Taalvariant van de pdf van een digitaal product (COMMIT_87, docs/features/meertaligheid.md).

Het bestaande `Product.download_bestand` blijft de bron; `Product.download_taal` zegt in welke
taal die is (leeg = onbekend, oude uploads worden niet geraden). Een variant is een eigen,
door de bakker aangeleverde pdf in EN, DE of FR. Er wordt niets vertaald.
"""

from __future__ import annotations

import uuid
from typing import Any

from django.db import models

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.translation_models import TRANSLATION_LANGUAGES
from core.validators import validate_download_pdf


def variant_upload_path(instance: Any, filename: str) -> str:
    """Onraadbare naam, zelfde norm als de hoofd-pdf."""
    return tenant_upload_path("products/downloads/")(
        instance, f"download-{instance.language}-{uuid.uuid4().hex}.pdf"
    )


class ProductDownloadVariant(models.Model):
    """De pdf van één digitaal product in één andere taal dan de hoofd-pdf."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="product_download_variants"
    )
    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="download_variants"
    )
    language = models.CharField(max_length=2, choices=[(c, c) for c in TRANSLATION_LANGUAGES])
    bestand = models.FileField(upload_to=variant_upload_path, validators=[validate_download_pdf])
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        constraints = [
            models.UniqueConstraint(
                fields=["product", "language"], name="uniq_product_download_language"
            ),
            models.CheckConstraint(
                condition=models.Q(language__in=TRANSLATION_LANGUAGES),
                name="product_download_language_supported",
            ),
        ]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fail-closed: de variant hoort bij de tenant van het product."""
        if self.product.tenant_id != self.tenant_id:
            raise ValueError("Downloadvariant hoort bij de tenant van het product.")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.product_id} [{self.language}]"
