"""Verkooppunten: zaken die ons brood verkopen of serveren (docs/features/winkelpaginas.md).

Los van ``customers/models.py`` (bestandsbudget); daar onderaan geimporteerd zodat Django het
model vindt. Een verkooppunt verschijnt op de winkelpagina's als ``openbaar`` aan staat. Dat de
zaak ons brood verkoopt is openbaar; de bakker zet ze erop en laat het ze weten (4 nov
2026). ``toestemming_op`` blijft voor wie het expliciet bevestigde.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet


class Verkooppunt(models.Model):
    """Een zakelijke klant die ons brood verkoopt of serveert, zoals hij op de site staat."""

    class Soort(models.TextChoices):
        NATUURWINKEL = "natuurwinkel", "Natuurwinkel"
        WINKEL = "winkel", "Winkel"
        HORECA = "horeca", "Horeca"
        BOERDERIJ = "boerderij", "Boerderij"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="verkooppunten"
    )
    customer = models.OneToOneField(
        "customers.Customer", on_delete=models.CASCADE, related_name="verkooppunt"
    )
    naam = models.CharField(max_length=120)
    plaats = models.CharField(max_length=80)
    soort = models.CharField(max_length=20, choices=Soort.choices)
    website = models.URLField(blank=True, default="", max_length=300)
    openbaar = models.BooleanField(default=False, help_text="Tonen op de winkelpagina's.")
    toestemming_op = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["plaats", "naam"]

    def __str__(self) -> str:
        return f"{self.naam} ({self.plaats})"

    def clean(self) -> None:
        if self.customer_id and self.customer.tenant_id != self.tenant_id:
            raise ValidationError("Klant hoort bij een andere bakkerij.")
