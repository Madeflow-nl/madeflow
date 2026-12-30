"""Productkennis in velden (docs/features/winkelpaginas.md, "Productkennis").

Een kenmerk is een sleutel-waardepaar per product ("Type" = "T55"), zodat er geen veld per
productsoort op ``Product`` komt. Welke sleutels een soort krijgt, staat in
``products/kennis_sjablonen.py``. Tenant volgt via het product.
"""

from __future__ import annotations

from django.db import models


class Kenmerk(models.Model):
    """Eén kenmerk van een product, in vaste volgorde op de pagina."""

    product = models.ForeignKey(
        "products.Product", on_delete=models.CASCADE, related_name="kenmerken"
    )
    sleutel = models.CharField(max_length=60)
    waarde = models.CharField(max_length=200)
    volgorde = models.PositiveSmallIntegerField(default=0)

    class Meta:
        app_label = "products"
        ordering = ["volgorde", "id"]
        constraints = [
            models.UniqueConstraint(fields=["product", "sleutel"], name="uniq_kenmerk_per_product")
        ]

    def __str__(self) -> str:
        return f"{self.sleutel}: {self.waarde}"


class ProductVraag(models.Model):
    """Een vraag met antwoord op de productpagina, in vaste volgorde."""

    product = models.ForeignKey("products.Product", on_delete=models.CASCADE, related_name="vragen")
    vraag = models.CharField(max_length=200)
    antwoord = models.TextField(max_length=1500)
    volgorde = models.PositiveSmallIntegerField(default=0)

    class Meta:
        app_label = "products"
        ordering = ["volgorde", "id"]

    def __str__(self) -> str:
        return self.vraag
