"""Oogst- en partijanalyses (docs/features/winkelpaginas.md, "Analyses").

Een analyse hoort bij een leverancier en een oogst of partij, eventueel bij een product
("Tarwe B2" = Lennox). De waarden staan als regels, zodat elk lab zijn eigen set kan hebben.
Los bestand vanwege het bestandsbudget van ``sourcing/models.py``; daar onderaan geimporteerd.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet


class Analyse(models.Model):
    """Een labrapport over een oogst of partij van een leverancier."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="analyses")
    supplier = models.ForeignKey(
        "sourcing.Supplier", on_delete=models.CASCADE, related_name="analyses"
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="analyses",
        help_text="Leeg = de analyse geldt voor de leverancier, niet voor een product.",
    )
    oogstjaar = models.PositiveSmallIntegerField()
    partij = models.CharField(max_length=80, blank=True, default="")
    lab = models.CharField(max_length=120, blank=True, default="")
    rapportdatum = models.DateField()
    bron_url = models.URLField(blank=True, default="", max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "sourcing"
        ordering = ["-rapportdatum", "-id"]
        indexes = [models.Index(fields=["tenant", "product"])]

    def __str__(self) -> str:
        return f"{self.supplier} {self.oogstjaar} {self.partij}".strip()

    def clean(self) -> None:
        super().clean()
        fouten: dict[str, str] = {}
        if self.supplier_id and self.supplier.tenant_id != self.tenant_id:
            fouten["supplier"] = "Deze leverancier hoort niet bij deze bakkerij."
        if self.product is not None and self.product.tenant_id != self.tenant_id:
            fouten["product"] = "Dit product hoort niet bij deze bakkerij."
        if fouten:
            raise ValidationError(fouten)


class AnalyseWaarde(models.Model):
    """Eén gemeten waarde: "Eiwit" = "13,3" "%"."""

    analyse = models.ForeignKey(Analyse, on_delete=models.CASCADE, related_name="waarden")
    sleutel = models.CharField(max_length=60)
    waarde = models.CharField(max_length=40)
    eenheid = models.CharField(max_length=20, blank=True, default="")
    volgorde = models.PositiveSmallIntegerField(default=0)

    class Meta:
        app_label = "sourcing"
        ordering = ["volgorde", "id"]

    def __str__(self) -> str:
        return f"{self.sleutel}: {self.waarde} {self.eenheid}".strip()
