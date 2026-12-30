"""Feiten bij een leveranciersprofiel (docs/features/winkelpaginas.md, "Herkomst en leverancier").

Elk feit heeft een bron, zodat de pagina herleidbaar is (plan, AI-gereed 4). Los bestand
vanwege het bestandsbudget van ``sourcing/models.py``; daar onderaan geimporteerd.
"""

from __future__ import annotations

from django.db import models


class LeverancierFeit(models.Model):
    """Een feit over een leverancier, met bron: "Biologisch sinds" = "2002"."""

    supplier = models.ForeignKey(
        "sourcing.Supplier", on_delete=models.CASCADE, related_name="feiten"
    )
    sleutel = models.CharField(max_length=80)
    waarde = models.CharField(max_length=300)
    bron_url = models.URLField(blank=True, default="", max_length=300)
    volgorde = models.PositiveSmallIntegerField(default=0)

    class Meta:
        app_label = "sourcing"
        ordering = ["volgorde", "id"]

    def __str__(self) -> str:
        return f"{self.sleutel}: {self.waarde}"
