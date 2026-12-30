"""Per-bakker conventie-profiel voor de recepten-import (kennisbank).

``BakerRecipeConvention`` legt vast HOE een bakkerij haar recepturen noteert, als
een door de bakker bevestigde zin in mensentaal ("jij rekent alle bloem als 100%,
de desem telt mee"). Geen verborgen mapping: de leesbare ``summary`` is de bron,
de ``data``-JSON is slechts een gestructureerde hint voor de review. Bij her-import
wordt het profiel VOORGESTELD, nooit stil toegepast (Definition-of-a-10 #3).

Bewust een eigen module (niet ``recipes/models.py``, dat staat al rond de 400
regels, ADR-0007); registreert zich via ``app_label`` + een re-export-import boven
in ``recipes/models.py`` - zelfde mechaniek als ``models_import.py``.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet


class BakerRecipeConvention(models.Model):
    """De bevestigde noteer-conventie van een bakkerij (een profiel per tenant)."""

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="recipe_convention",
        help_text="De bakkerij waarvan dit het conventie-profiel is.",
    )
    summary = models.TextField(
        help_text="De conventie in mensentaal, zoals de bakker 'm bevestigde.",
    )
    data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Gestructureerde hint (flour_basis/recipe_type); hint voor de review, niet de waarheid.",
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_recipe_conventions",
        help_text="Wie het profiel bevestigde; blijft leeg bij een verwijderde user.",
    )
    confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer het profiel voor het laatst bevestigd is.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recipes"
        ordering = ["tenant_id"]

    def __str__(self) -> str:
        return f"Conventie tenant {self.tenant_id}: {self.summary[:40]}"


class GoldenConventionCase(models.Model):
    """Platform-brede, GEANONIMISEERDE herkenningskennis (kennisbank-COMMIT_7b).

    Een structuur-signatuur (alleen tellingen, bv. ``flour=2;other=4;voordeeg=1``)
    gekoppeld aan het bevestigde conventie-TYPE. Bewust GEEN tenant-FK en GEEN
    recept-inhoud (geen namen, bedragen of bakker-identiteit): zo wordt de herkenning
    over bakkers heen beter zonder dat er ooit een recept van de ene bakker bij de
    andere lekt (de feature gaat straks in de tenant-backoffice). ``confirm_count`` is
    het vertrouwen - hoe vaker dezelfde signatuur->type bevestigd is, hoe sterker.
    """

    signature = models.CharField(
        max_length=100,
        db_index=True,
        help_text="Geanonimiseerde structuur-vingerafdruk (bv. 'flour=2;other=4;voordeeg=1').",
    )
    flour_basis = models.CharField(
        max_length=20,
        help_text="Bevestigd bloem-basis-type (main_flour/total_flour/unknown).",
    )
    recipe_type = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Bevestigd recept-type (dough/cake/other), leeg indien onbekend.",
    )
    confirm_count = models.PositiveIntegerField(
        default=1,
        help_text="Hoe vaak deze signatuur->type-combinatie bevestigd is (vertrouwen).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "recipes"
        ordering = ["-confirm_count", "signature"]
        constraints = [
            models.UniqueConstraint(
                fields=["signature", "flour_basis", "recipe_type"],
                name="unique_golden_convention_case",
            )
        ]

    def __str__(self) -> str:
        return f"{self.signature} -> {self.flour_basis} (x{self.confirm_count})"
